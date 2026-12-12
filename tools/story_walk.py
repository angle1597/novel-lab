#!/usr/bin/env python3
"""故事走查 / 状态账对账（2026-12-10，通用：参数 --book 书目录，大唐先用，诡异以后直接套）。
思路：像人通读一样从第 1 章顺序走到最后一章，维护一本“当前状态账”（时间、人物存亡/官职、主将兵力、城池归属等一次性事件、伏笔原句），
每章的状态变更由免费模型抽成 JSON，脚本只信能在正文里核到原句的条目（tools/quote_match.py 模糊核对），再按账本找矛盾：
  死人出场 / 重复死亡、官职倒退（无贬职交代）、时间倒流（故事日历单调）、事件重演（已拿下的城又被攻下）、兵力骤变（全军骤减无战损/分兵交代）。
矛盾交另一个模型族裁决真假（谁错、改哪章、怎么改），真冲突写报告并送修稿队列。

三步（工作流 story-walk.yml 按卷 matrix 并行抽取，再单 job 顺序对账）：
  extract  --shard i --shards K   抽本分片的章；结果按正文指纹缓存 <book>/continuity/walk/cache/<fp>.json（断点续跑、改过的章才重抽）
  ledger                          顺序 1→N 记账找冲突 → 裁决（缓存 verdicts.json）→ 报告 <book>/continuity/walk_report.md；--enqueue 送修
  score                           （--eval）埋错副本对正书：新冒出的冲突对答案算召回 → <book>/eval/走查召回报告.md
  --eval：正文换成 <book>/eval/seeded/chapters（tools/seed_errors.py 生成），抽取时连正书同章一起抽（基线用）。
配置 <book>/continuity/walk.json：书名、主角、章节目录、细纲 glob、分卷、年号、官阶档位、人名别名、修稿队列样式。
模型：抽取 draft 链（Gemini flash-lite 为主，gemini 非 lite 的 flash 不用，留给裁决），裁决换族（抽取用了谷歌就用 Groq/Z.ai，反之亦然）；
  裁决“存疑”的再交 gemini flash（每天最多 FLASH_DAILY 次）。限流与熔断由 datang/work/llm.py 处理（各家轮换、429 退避）。
失败显性：抽取有章没抽成 → 退出码 2（已抽的照存）；裁决模型不可用 → 未裁决的记“待裁决”，退出码 2。不吞错。
用法（仓库根目录）：
  python3 tools/story_walk.py extract --book datang --shard 0 --shards 8 [--eval] [--minutes 150]
  python3 tools/story_walk.py ledger  --book datang [--eval] [--enqueue] [--adjudicate-max 250]
  python3 tools/story_walk.py score   --book datang"""
import argparse, collections, datetime, glob, hashlib, json, os, re, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "datang", "work"))   # 免费模型调用层（通用，按 env 里的 key 走）
import quote_match as QM
import heartbeat as HB   # 2026-12-10 每章心跳，监工按心跳判卡死

V_EXTRACT, V_JUDGE = 1, 2
# V_JUDGE 2（12-10 06:45）：只改了“官职倒退”的裁决口径；其他类型沿用 v1 裁决缓存，免得正书 180 多条疑点全部重裁。
JUDGE_REUSE_V1 = lambda typ: typ != "官职倒退"
FLASH_DAILY = 15
TYPES = ["死人出场", "重复死亡", "官职倒退", "时间倒流", "事件重演", "兵力骤变"]
CN = {"〇": 0, "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "正": 1, "元": 1, "冬": 11, "腊": 12}

def bj(): return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
def now(): return bj().strftime("%Y-%m-%d %H:%M")
def today(): return bj().strftime("%Y-%m-%d")
def log(m): print(f"[{now()}] {m}", flush=True)
def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]
def jload(p, d=None):
    try: return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError): return d
def jsave(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"; json.dump(o, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, p)

def cn_num(s):
    """中文/阿拉伯数字 → int（年、月用；“二十三”“廿三”“十九”“3”）。"""
    s = (s or "").strip().replace("廿", "二十")
    if not s: return None
    if s.isdigit(): return int(s)
    if s in CN: return CN[s]
    if "十" in s:
        a, b = s.split("十", 1)
        return (CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0)
    return None

class Book:
    def __init__(self, name, eval_mode=False):
        self.dir = os.path.join(ROOT, name); self.name = name
        self.cfg = jload(os.path.join(self.dir, "continuity", "walk.json"))
        if not self.cfg: sys.exit(f"缺配置 {name}/continuity/walk.json")
        self.eval = eval_mode
        self.real_dir = os.path.join(self.dir, self.cfg.get("chapters_dir", "novel/chapters"))
        self.ch_dir = os.path.join(self.dir, "eval", "seeded", "chapters") if eval_mode else self.real_dir
        self.walk = os.path.join(self.dir, "continuity", "walk")
        self.cache = os.path.join(self.walk, "cache")
        self.out = os.path.join(self.dir, "eval", "walk") if eval_mode else self.walk
        pat = re.compile(self.cfg.get("pattern", r"第(\d{3})章\.md"))
        self.chapters = sorted(int(m.group(1)) for f in os.listdir(self.ch_dir) if (m := pat.fullmatch(f))) if os.path.isdir(self.ch_dir) else []
        self.alias = self.cfg.get("alias", {})
        self._outline = None

    def path(self, n, real=False): return os.path.join(self.real_dir if real else self.ch_dir, self.cfg.get("file", "第{n:03d}章.md").format(n=n))
    def text(self, n, real=False):
        p = self.path(n, real)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else None

    def outline(self, n):
        if self._outline is None:
            self._outline = {}
            hd = re.compile(r"^#{2,4}\s*第\s*(\d+)\s*章")
            for f in sorted(glob.glob(os.path.join(self.dir, self.cfg.get("outline_glob", "novel/outline/vol*.md")))):
                if re.search(r"skeleton|start|end|review_queue", f): continue
                cur = None
                for line in open(f, encoding="utf-8"):
                    m = hd.match(line)
                    if m: cur = int(m.group(1)); self._outline.setdefault(cur, ""); continue
                    if cur is not None: self._outline[cur] += line
        return self._outline.get(n, "")[:900]

    def shards(self, k):
        vols = self.cfg.get("vols")
        if vols and len(vols) == k:
            return [[n for n in self.chapters if a <= n <= b] for a, b in vols]
        size = -(-len(self.chapters) // k)
        return [self.chapters[i * size:(i + 1) * size] for i in range(k)]

    def canon(self, name):
        name = re.sub(r"\s+", "", str(name or ""))
        return self.alias.get(name, name)

# ---------------- 抽取 ----------------
def extract_prompt(bk, n, text):
    c = bk.cfg
    return f"""你是长篇小说的连贯性记录员。读《{c.get('title', '')}》第{n}章，只记录“本章当下”发生的状态变化，供后面逐章对账用。主角：{c.get('hero', '')}。
只输出一个 JSON 对象，第一个字符必须是 {{，格式：
{{"time":[{{"quote":"正文里写明当前年月的原句","reign":"年号","year":年数字,"month":月数字或0,"now":true}}],
"people":[{{"name":"人名","present":true,"status":"活|死|重伤|被俘|失踪","title":"正文对他现任官职的正式称呼，没有就空","title_change":"无|升|贬|新授","quote":"原句"}}],
"troops":[{{"commander":"统兵人","count":整数,"scope":"全军|分队","reason":"无|战损|分兵|调走|补充|收编","quote":"原句"}}],
"events":[{{"kind":"攻占|失守|受降|其他","target":"城池或对象名","now":true,"quote":"原句"}}],
"foreshadow":[{{"quote":"埋下伏笔的原句","note":"埋了什么(≤15字)"}}]}}
规矩：
- 每条都必须带 quote：从正文逐字照抄 10–40 字，一字不改，不要概括；正文里没有依据的条目不要写。
- time：只记叙述里点明“现在”是何年何月的句子；人物回忆、对话里提到的往年，now 填 false。年数字用阿拉伯数字（贞观十九年 → reign 贞观、year 19）。
- people：只记本章亲自出场、说话或动手的人（present=true），以及本章死去的人（status=死，quote 用写他死的那句）；只被别人提起、回忆、梦见的人不记。
  title 只填正式官名（如 果毅都尉、行军副总管），“将军”“大人”这类泛称不填；本章被授官填 新授，被降职/贬官填 贬。
- troops：只记正文写明具体数字的兵力。某人麾下/手里的全部兵马 scope=全军；某人带出去执行任务的一支队伍、先锋、亲兵 scope=分队。
  “数万”按 20000、“上千”按 1000 记。本章兵力减少有原因（战死、分兵、调走）就填 reason。
- events：只记本章当下真的发生的一次性大事：攻下/拿下城池、敌方开城出降（攻占或受降），我方丢城撤出（失守）。计划、传闻、回忆 now 填 false。
- foreshadow：最多 3 条。没有的类别给空数组。
【第{n}章正文】
{QM.body(text)}"""

def parse_obj(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict) and any(k in o for k in ("people", "time", "troops", "events")): return o
            except ValueError: continue
    return None

def verify(o, text):
    """只留引文核得上的条目；返回 (清洗后的 dict, 丢弃数, 总数)。"""
    nb = QM.norm(QM.body(text)); out = {}; drop = tot = 0
    for k in ("time", "people", "troops", "events", "foreshadow"):
        keep = []
        for x in o.get(k) or []:
            if not isinstance(x, dict): continue
            tot += 1
            ok, p, _ = QM.locate(str(x.get("quote", "")), text, nb)
            if not ok: drop += 1; continue
            x["pos"] = round(p, 3); keep.append(x)
        out[k] = keep
    return out, drop, tot

def family_of(model):
    import llm as L
    return L.family(str(model or "").split("/", 1)[0].split("#", 1)[0])

def no_big_flash(prov, m):   # 抽取不碰 gemini 非 lite 的 flash（每天 20 次，留给裁决）
    return not (prov == "gemini" and "flash" in m and "lite" not in m)

def extract_one(bk, n, text, deadline):
    import llm as L
    cp = os.path.join(bk.cache, f"{fp(text)}.json")
    old = jload(cp)
    if old and old.get("v") == V_EXTRACT: return old, False
    tried_fam = set(); last = ""
    for i in range(3):
        keep = (lambda p, m: no_big_flash(p, m) and L.family(p, m) not in tried_fam)
        try:
            r = L.generate(extract_prompt(bk, n, text) + ("" if i == 0 else "\n再次强调：只输出一个合法 JSON 对象，quote 必须逐字照抄正文。"),
                           role="draft", json_mode=True, deadline=deadline, tag=f"walk_{n}", keep=keep)
        except Exception as e:
            if type(e).__name__ != "LLMUnavailable": raise
            raise RuntimeError(f"第{n}章抽取：模型不可用（{e}）")
        o = parse_obj(r["text"])
        if o:
            clean, drop, tot = verify(o, text)
            if tot == 0 or drop / tot <= 0.5 or i == 2:
                rec = {"v": V_EXTRACT, "n": n, "fp": fp(text), "at": now(), "model": r["model"], "dropped": drop, "total": tot, **clean}
                jsave(cp, rec); return rec, True
            last = f"引文核不上 {drop}/{tot}"
        else: last = f"JSON 解析失败：{r['text'][:80]!r}"
        tried_fam.add(family_of(r["model"]))   # 换模型族重抽
        log(f"第{n}章 抽取不合格（{last}），换模型族重抽")
    raise RuntimeError(f"第{n}章抽取三次不合格：{last}")

def cmd_extract(a):
    bk = Book(a.book, a.eval)
    if not bk.chapters: sys.exit(f"{bk.ch_dir} 没有章节（--eval 先跑 tools/seed_errors.py）")
    todo = bk.shards(a.shards)[a.shard]
    deadline = time.time() + a.minutes * 60
    os.environ["DATANG_DEADLINE"] = str(int(deadline))
    fails, done, new = [], 0, 0
    for n in todo:
        texts = [bk.text(n)]
        if bk.eval:
            rt = bk.text(n, real=True)
            if rt and rt != texts[0]: texts.append(rt)   # 埋错章：正书同章也抽，作基线
        for t in texts:
            if time.time() > deadline - 90: fails.append(n); break
            try:
                rec, fresh = extract_one(bk, n, t, deadline); done += 1; new += fresh
                if fresh: log(f"第{n}章 抽取 ok｜{rec['model']}｜人{len(rec['people'])} 时{len(rec['time'])} 兵{len(rec['troops'])} 事{len(rec['events'])}｜丢弃 {rec['dropped']}/{rec['total']}")
            except RuntimeError as e:
                log(str(e)); fails.append(n); break
        HB.beat("story-walk", n, part=f"extract{a.shard}")
    log(f"分片 {a.shard}：{len(todo)} 章，抽取完成 {done} 份（新抽 {new}），失败 {len(fails)}：{fails}")
    if fails: sys.exit(2)

# ---------------- 记账对账 ----------------
def rank_tier(bk, title):
    t = re.sub(r"\s+", "", str(title or ""))
    if "府" in t[:-1]: t = t.rsplit("府", 1)[1]   # “镇东大都护府长史”是长史不是大都护；“折冲府校尉”是校尉（12-10 06:45）
    if not t or t in bk.cfg.get("rank_skip", []): return None
    best = None
    for i, tier in enumerate(bk.cfg.get("ranks", [])):
        if any(k in t for k in tier): best = i
    return best

def parse_time(bk, x):
    q = str(x.get("quote", ""))
    eras = bk.cfg.get("eras", {})
    if eras:
        m = re.search(r"(" + "|".join(map(re.escape, eras)) + r")([元一二三四五六七八九十廿两\d]+)年(?:([正一二三四五六七八九十冬腊\d]+)月)?", q)
        if m:
            y = cn_num(m.group(2)); mo = cn_num(m.group(3)) if m.group(3) else 0
            if y: return (eras[m.group(1)] + y) * 13 + (mo or 0), bool(mo)
    # 12-11 19:10：原句没写出“年号+年”就不记账。只写“八月”“正月初”的句子，模型常把年份猜回上一年，造成成批假“时间倒流”。
    return None

def tstr(t): return f"{t // 13}年{t % 13}月" if t % 13 else f"{t // 13}年"

def short(q, k=40): return str(q or "").replace("\n", " ")[:k]

def walk(bk, recs):
    """顺序记账，返回 (冲突列表, 终态账)。recs: {n: 抽取记录}。"""
    dead, rank, troops, towns = {}, {}, {}, {}
    last_t = None; streak = []; conf = []
    full_names = set()
    def C(typ, n, q, rn, rq, desc):
        conf.append({"type": typ, "n": n, "quote": short(q, 60), "ref_n": rn, "ref_quote": short(rq, 60), "desc": desc})
    def name_of(raw):
        nm = bk.canon(raw)
        if nm in full_names or len(nm) < 2: return nm
        hits = [f for f in full_names if len(f) > len(nm) and f.endswith(nm)]
        return hits[0] if len(hits) == 1 else nm
    for n in sorted(recs):
        r = recs[n]
        for p in r.get("people", []):
            nm = bk.canon(p.get("name"))
            if len(nm) >= 3: full_names.add(nm)
        # 人物：存亡
        for p in r.get("people", []):
            nm = name_of(p.get("name")); st = str(p.get("status", ""))
            if not nm: continue
            if nm in dead and dead[nm][0] < n:
                d = dead[nm]
                if st == "死": C("重复死亡", n, p.get("quote"), d[0], d[1], f"{nm}第{d[0]}章已死，第{n}章又死一次")
                elif p.get("present") in (True, "true", "是"): C("死人出场", n, p.get("quote"), d[0], d[1], f"{nm}第{d[0]}章已死，第{n}章又出场")
                continue
            if st == "死" and nm not in dead: dead[nm] = (n, p.get("quote", ""))
        # 官职
        for p in r.get("people", []):
            nm = name_of(p.get("name")); tier = rank_tier(bk, p.get("title"))
            if not nm or tier is None: continue
            chg = str(p.get("title_change", ""))
            if chg == "贬": rank[nm] = (tier, n, p.get("quote", ""), p.get("title")); continue
            tt = re.sub(r"\s+", "", str(p.get("title") or "")); tt = tt.rsplit("府", 1)[1] if "府" in tt[:-1] else tt
            if nm in rank and tier <= rank[nm][0] - 2 and tt and tt not in re.sub(r"\s+", "", str(p.get("quote") or "")):
                continue   # 12-11 19:10：原句里根本没有这个官名（模型张冠李戴），不算倒退，也不记账
            if nm in rank and tier <= rank[nm][0] - 2:
                o = rank[nm]; C("官职倒退", n, p.get("quote"), o[1], o[2], f"{nm}第{o[1]}章已是{o[3]}，第{n}章称作/授{p.get('title')}，无贬职交代")
                continue
            if nm not in rank or tier > rank[nm][0]:
                if nm in rank and tt and tt not in re.sub(r"\s+", "", str(p.get("quote") or "")):
                    continue   # 12-12 20:50：升职也要原句写出官名才记账（249章“行军大总管有令”是别人，被挂到陆兴汉头上，后面整卷“副总管”全报倒退）
                rank[nm] = (tier, n, p.get("quote", ""), p.get("title"))
        # 时间（故事日历单调，只认叙述“当前”）
        ts = [(parse_time(bk, x), x) for x in r.get("time", []) if x.get("now") not in (False, "false", "否")]
        ts = [(t, x) for t, x in ts if t]
        if ts:
            t, x = min(ts, key=lambda y: y[0][0])
            tv, has_m = t
            if last_t and (tv < last_t[0] if (has_m and last_t[3]) else tv // 13 < last_t[0] // 13):
                streak.append((n, x, tv))
                if len(streak) >= 3 and all(s[2] >= streak[i - 1][2] for i, s in enumerate(streak) if i):
                    # 连着三章都“倒流”且彼此顺序正常 → 是前面那一章写超前了：改报那一章，账本按现在的走
                    for s in streak: conf[:] = [c for c in conf if not (c["type"] == "时间倒流" and c["n"] == s[0])]
                    C("时间倒流", last_t[1], last_t[2], streak[0][0], streak[0][1].get("quote"), f"第{last_t[1]}章写到{tstr(last_t[0])}，但第{streak[0][0]}–{streak[-1][0]}章仍在{tstr(streak[0][2])}前后，疑第{last_t[1]}章时间写超前")
                    last_t = (tv, n, x.get("quote", ""), has_m); streak = []
                else:
                    C("时间倒流", n, x.get("quote"), last_t[1], last_t[2], f"第{last_t[1]}章已是{tstr(last_t[0])}，第{n}章写成{tstr(tv)}")
            else:
                last_t = (tv, n, x.get("quote", ""), has_m); streak = []
        # 一次性事件：城池归属
        for e in r.get("events", []):
            if e.get("now") in (False, "false", "否"): continue
            tg = re.sub(r"(城|港|宫)$", "", bk.canon(e.get("target")).strip())
            if e.get("scan"):   # 脚本扫出来的只用来对已拿下的城，不新开账
                hit = [k for k in towns if len(k) >= 2 and tg.endswith(k)]
                if not hit: continue
                tg = max(hit, key=len)
            if len(tg) < 2: continue
            k = str(e.get("kind", ""))
            if k in ("攻占", "受降"):
                if tg in towns and towns[tg][0] == "我" and towns[tg][1] < n - 1:
                    o = towns[tg]; C("事件重演", n, e.get("quote"), o[1], o[2], f"{tg}第{o[1]}章已{o[3]}，第{n}章又{k}一次")
                elif tg not in towns or towns[tg][0] != "我": towns[tg] = ("我", n, e.get("quote", ""), k)
            elif k == "失守": towns[tg] = ("敌", n, e.get("quote", ""), k)
        # 兵力：全军骤减无交代
        # 交代要“够分量”：带走 20 人的小分队解释不了 6000→300（12-10 06:45 埋错 F1 漏抓的原因）
        expl = collections.defaultdict(int)
        for m in (n - 2, n - 1, n):
            for t in recs.get(m, {}).get("troops", []):
                if t.get("reason") in ("战损", "分兵", "调走"):
                    try: k = int(t.get("count") or 0)
                    except (TypeError, ValueError): k = 0
                    expl[name_of(t.get("commander"))] = max(expl[name_of(t.get("commander"))], 10 ** 9 if t.get("scope") == "全军" or k == 0 else k)
        for t in r.get("troops", []):
            nm = name_of(t.get("commander"))
            try: c = int(t.get("count") or 0)
            except (TypeError, ValueError): continue
            if not nm or c <= 0 or t.get("scope") != "全军": continue
            if not TROOP_UNIT.search(str(t.get("quote", ""))): continue   # “三万石米粮”“十二艘楼船”不是兵力
            if not troop_num_in_quote(c, str(t.get("quote", ""))): continue   # 12-12：原句里带兵种单位的数字对不上 count（“箭矢三万两千支…战损八百零六人”被记成三万两千人）
            if re.search(r"中军|大军|全军|唐军|我军|各路|诸军", str(t.get("quote", ""))): continue   # 整支大军的规模不是某人麾下（12-11 第9章误报）
            if nm in troops and c < 0.4 * troops[nm][0] and expl.get(nm, 0) < 0.3 * (troops[nm][0] - c):
                o = troops[nm]; C("兵力骤变", n, t.get("quote"), o[1], o[2], f"{nm}第{o[1]}章麾下{o[0]}人，第{n}章只剩{c}人，前后无战损/分兵交代")
                continue
            troops[nm] = (c, n, t.get("quote", ""))
    state = {"dead": {k: v[0] for k, v in dead.items()}, "rank": {k: [v[3], v[1]] for k, v in rank.items()},
             "troops": {k: [v[0], v[1]] for k, v in troops.items()}, "towns": {k: [v[0], v[1], v[3]] for k, v in towns.items()},
             "time": [tstr(last_t[0]), last_t[1]] if last_t else None}
    return conf, state

def cn_big(s):
    """“三万两千”“十万”“两百”“3000” → int；认不出返回 None。"""
    s = (s or "").strip()
    if not s: return None
    if s.isdigit(): return int(s)
    total, sec, num = 0, 0, 0
    units = {"十": 10, "百": 100, "千": 1000}
    for ch in s:
        if ch in CN and ch not in "正元冬腊": num = CN[ch]
        elif ch in units: sec += (num or 1) * units[ch]; num = 0
        elif ch == "万": total += (sec + num) * 10000; sec = num = 0
        elif ch in "余几数": pass
        else: return None
    return total + sec + num

def troop_num_in_quote(c, q):
    for m in TROOP_UNIT.finditer(q):
        num = re.match(r"[\d一二三四五六七八九十百千万两几数余]+", m.group(0)).group(0)
        v = cn_big(num.rstrip("余几数"))
        if v and abs(v - c) <= max(1, c * 0.05): return True
    return False

# ---- 正文直扫（零模型，12-10 06:45 加）：抽取漏记时兜底。只看叙述（去掉“”里的对白），跳过回忆/假设句 ----
TROOP_UNIT = re.compile(r"[\d一二三四五六七八九十百千万两几数余]+(?:名|个)?(?:人|兵|卒|骑|军|将士|兵马|水手|甲士|士卒|精锐|弟兄|府兵|步骑|唐军|大军|水卒|水师)")
TOWN_FALL = [re.compile(r"([\u4e00-\u9fa5]{2,6})城(?:今日|终于|已经|总算|当即)?(?:被[^，。；]{0,6}?)?(?:攻破|攻下|破了|陷落|易手|开城出降|开城投降)"),
             re.compile(r"(?:攻破|攻下|拿下|夺下|打下)了?([\u4e00-\u9fa5]{2,6})城")]
NOT_NOW = re.compile(r"回忆|想起|当年|那年|那时|那天|那日|曾经|曾|若是|如果|要是|假如|倘若|只要|除非|一旦|等到|梦")

def narr_sents(text):
    body = re.sub(r"“[^”]*”", "", QM.body(text))
    return [x.strip() for x in re.split(r"[。！？\n]", body) if x.strip()]

def scan_text(bk, recs, texts):
    names = {bk.canon(p.get("name")) for r in recs.values() for p in r.get("people", [])}
    names = sorted((x for x in names if len(x) >= 2), key=len, reverse=True)
    ranks = sorted({k for tier in bk.cfg.get("ranks", []) for k in tier if k not in bk.cfg.get("rank_skip", [])}, key=len, reverse=True)
    rank_rx = re.compile("(" + "|".join(map(re.escape, ranks)) + ")(" + "|".join(map(re.escape, names)) + ")") if ranks and names else None
    rank_rx2 = re.compile("(" + "|".join(map(re.escape, names)) + ")[^，。]{0,6}?不过是[个一名]?(" + "|".join(map(re.escape, ranks)) + ")") if ranks and names else None
    for n, t in texts.items():
        if n not in recs or not t: continue
        r = recs[n] = dict(recs[n]); r["people"] = list(r.get("people", [])); r["events"] = list(r.get("events", []))
        for sent in narr_sents(t):
            if NOT_NOW.search(sent): continue
            for rx in TOWN_FALL:
                for m in rx.finditer(sent):
                    r["events"].append({"kind": "攻占", "target": m.group(1), "now": True, "quote": sent[:60], "scan": True})
            if rank_rx:
                for m in rank_rx.finditer(sent):
                    r["people"].append({"name": m.group(2), "present": True, "status": "活", "title": m.group(1), "title_change": "无", "quote": sent[:60], "scan": True})
                for m in rank_rx2.finditer(sent):
                    r["people"].append({"name": m.group(1), "present": True, "status": "活", "title": m.group(2), "title_change": "无", "quote": sent[:60], "scan": True})
    return recs

def load_recs(bk, real=False):
    recs, missing, texts = {}, [], {}
    for n in bk.chapters:
        t = bk.text(n, real); texts[n] = t
        rec = jload(os.path.join(bk.cache, f"{fp(t)}.json")) if t else None
        if rec and rec.get("v") == V_EXTRACT: recs[n] = rec
        else: missing.append(n)
    return scan_text(bk, recs, texts), missing

def ckey(c, bk, real=False):
    f1 = fp(bk.text(c["n"], real) or ""); f2 = fp(bk.text(c["ref_n"], real) or "")
    return f"{c['type']}|{c['n']}|{c['ref_n']}|{QM.norm(c['quote'])[:20]}|{f1}|{f2}"

# ---------------- 裁决 ----------------
def judge_prompt(bk, c, real=False):
    a, b = (c["ref_n"], c["ref_quote"]), (c["n"], c["quote"])
    ta, tb = bk.text(a[0], real) or "", bk.text(b[0], real) or ""
    return f"""你是《{bk.cfg.get('title', '')}》的连贯性总校对。脚本逐章记账时发现一处疑似前后矛盾，请判断真假，并给出改法。
疑点类型：{c['type']}
脚本说明：{c['desc']}
【第{a[0]}章 相关原句】“{a[1]}”
【第{a[0]}章 原句附近】{QM.context(a[1], ta, 220) or '（未定位）'}
【第{a[0]}章 细纲】{bk.outline(a[0]) or '（无）'}
【第{b[0]}章 相关原句】“{b[1]}”
【第{b[0]}章 原句附近】{QM.context(b[1], tb, 220) or '（未定位）'}
【第{b[0]}章 细纲】{bk.outline(b[0]) or '（无）'}
判断口径：
- 真：读者通读会发现的硬伤（死了的人又出场说话、已攻下的城又被攻一次、官职无故倒退、时间往回走、兵力凭空少了大半）。
- 假：其实说得通（是回忆/梦/转述/同名不同人/另一支部队/带出去的分队/正式贬职/攻下后又失守再夺回/只是提到年份而非当前时间等）。
- 存疑：给的上下文不够判断。
- 旧部习惯称呼：安市城下的老兄弟（牛黑子、崔砚、老秦头等）口头仍叫他“队正”是改不了口的旧称（第31章已交代），判假；外人、上级或公文用低官名才算倒退。
- 兵力的口径：原句里的数字若是整支大军/中军/全营的规模（如“咱这几万人的中军大帐”），不是此人麾下兵马，判假，不许把大军人数改小。
- 官职倒退的口径：只比两处原句里写出的官名本身。后文用明显更低的官名称呼他（如镇东大都护→果毅都尉、行军副总管→队正、游击将军→校尉），本处上下文又没写贬官/降职/削职，就判真；不要拿你自己推测的升迁经过、别的官名（长史、都护等）去替它解释。
真冲突时说清改哪一章（以细纲为准：哪章违背细纲就改哪章；都不违背就改后出现的那章），改法要具体到把哪句改成什么。
只输出一个 JSON 对象：{{"verdict":"真|假|存疑","why":"≤40字","fix_chapter":章号,"fix":"改法≤80字"}}"""

def parse_verdict(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    try: o = json.loads(s[s.find("{"): s.rfind("}") + 1])
    except ValueError: return None
    if not isinstance(o, dict): return None
    v = str(o.get("verdict", "")).strip()
    v = "真" if v.startswith("真") else "假" if v.startswith("假") else "存疑" if "疑" in v else None
    if not v: return None
    fc = int(re.sub(r"\D", "", str(o.get("fix_chapter") or ""))[:4] or 0)
    return {"verdict": v, "why": str(o.get("why", ""))[:80], "fix_chapter": fc, "fix": str(o.get("fix", ""))[:160]}

def flash_budget(bk):
    p = os.path.join(bk.walk, "flash_budget.json"); d = jload(p, {}) or {}
    if d.get("date") != today(): d = {"date": today(), "used": 0}
    return p, d

def editor_verdict(bk, c):
    """总编人工裁决（<book>/continuity/editor_verdicts.json）：按 类型+章号(+前文章号) 命中，压过模型裁决。
    只用来挡住模型反复误判的条目；正文改了、冲突换了说法也照样命中，所以每条要写清 why。"""
    rules = jload(os.path.join(bk.dir, "continuity", "editor_verdicts.json"), []) or []
    for r in rules:
        if r.get("type") != c["type"]: continue
        if r.get("n") not in (None, c["n"]) : continue
        if r.get("prev") not in (None, c.get("ref_n")): continue
        if r.get("who") and r["who"] not in str(c.get("desc", "")): continue
        return r
    return None

def adjudicate(bk, conf, recs, verdicts, cap, deadline):
    import llm as L
    left, unavailable = 0, None
    for c in conf:
        k = ckey(c, bk); c["key"] = k
        ed = editor_verdict(bk, c)
        if ed:
            c.update(verdict=ed["verdict"], why="总编裁：" + ed.get("why", ""), fix_chapter=ed.get("fix_chapter") or c["n"], fix=ed.get("fix", ""), judge="Hark总编"); continue
        v = verdicts.get(k)
        if v and (v.get("v") == V_JUDGE or (v.get("v") == 1 and JUDGE_REUSE_V1(c["type"]))) and v.get("verdict") != "待裁决":
            c.update(verdict=v["verdict"], why=v.get("why", ""), fix_chapter=v.get("fix_chapter"), fix=v.get("fix", ""), judge=v.get("model")); continue
        if unavailable or cap <= 0 or time.time() > deadline - 60:
            c["verdict"] = "待裁决"; left += 1; continue
        fa = family_of(recs.get(c["n"], {}).get("model")); fams = {fa, family_of(recs.get(c["ref_n"], {}).get("model"))}
        res = None
        for keep in ((lambda p, m: L.family(p, m) not in fams and no_big_flash(p, m)),
                     (lambda p, m: L.family(p, m) != fa and no_big_flash(p, m))):
            try:
                r = L.generate(judge_prompt(bk, c), role="track", json_mode=True, deadline=deadline, tag=f"walkj_{c['n']}", keep=keep)
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                if "过滤后为空" in str(e): continue
                unavailable = str(e); break
            o = parse_verdict(r["text"])
            if o: res = (o, r["model"]); break
        if not res:
            HB.beat("story-walk", c["n"], part="ledger", note="裁决未出（限流）")   # 12-10 16:00 限流时也跳心跳：一次模型尝试结束=活着，免得被监工按卡死误杀
            c["verdict"] = "待裁决"; left += 1; continue
        cap -= 1
        o, model = res
        if o["verdict"] == "存疑":
            bp, bd = flash_budget(bk)
            if bd["used"] < FLASH_DAILY:
                try:
                    r = L.generate(judge_prompt(bk, c), role="plan", json_mode=True, deadline=deadline, tag=f"walkf_{c['n']}",
                                   keep=lambda p, m: p == "gemini" and "flash" in m and "lite" not in m)
                    bd["used"] += 1; jsave(bp, bd)
                    o2 = parse_verdict(r["text"])
                    if o2 and o2["verdict"] != "存疑": o, model = o2, r["model"] + "（存疑复裁）"
                except Exception as e:
                    if type(e).__name__ != "LLMUnavailable": raise
                    log(f"存疑复裁不可用：{e}")
        c.update(verdict=o["verdict"], why=o["why"], fix_chapter=o["fix_chapter"] or c["n"], fix=o["fix"], judge=model)
        HB.beat("story-walk", c["n"], part="ledger", note="裁决")
        verdicts[k] = {"v": V_JUDGE, "verdict": c["verdict"], "why": c["why"], "fix_chapter": c["fix_chapter"], "fix": c["fix"], "model": model, "at": now()}
        log(f"裁决 第{c['n']}章 {c['type']} → {c['verdict']}｜{model}｜{c['why']}")
    return left, unavailable

# ---------------- 送修 ----------------
PREFIX = "连贯对账："

def enqueue(bk, c):
    """真冲突送修。大唐式队列：<book>/work/state/repair/NNN.json；其他书写 <book>/continuity/walk/queue.json 由各书修稿车道消化。"""
    n = int(c.get("fix_chapter") or c["n"])
    if n not in bk.chapters: n = c["n"]
    note = f"{PREFIX}{c['type']}：第{c['ref_n']}章“{c['ref_quote']}”与第{c['n']}章“{c['quote']}”矛盾（{c['desc']}）；改法：{c.get('fix', '')}"
    rd = os.path.join(bk.dir, "work", "state", "repair")
    if bk.cfg.get("repair", "") == "datang" and os.path.isdir(rd):
        p = os.path.join(rd, f"{n:03d}.json")
        d = jload(p, None) or {"n": n, "reason": ""}
        old = str(d.get("reason", ""))
        if note[:60] in old: return False
        d.update(n=n, reason=(note + (f"｜{old}" if old else ""))[:3000], at=now(), rq=0)
        open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False) + "\n")
    else:
        p = os.path.join(bk.walk, "queue.json"); q = jload(p, []) or []
        if any(x.get("note") == note for x in q): return False
        q.append({"n": n, "note": note, "at": now()}); jsave(p, q)
    return True

def rebuild_queue_txt(bk):
    if bk.cfg.get("repair") != "datang": return
    import subprocess
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'work'); import aggregate; aggregate.write_queue()"], cwd=bk.dir)
    if r.returncode: raise SystemExit("重新生成 待重修.txt 失败")

# ---------------- 报告 ----------------
def report(bk, conf, state, missing, left, extra, path):
    real = [c for c in conf if c.get("verdict") == "真"]; dub = [c for c in conf if c.get("verdict") == "存疑"]
    pend = [c for c in conf if c.get("verdict") == "待裁决"]; fake = [c for c in conf if c.get("verdict") == "假"]
    L = [f"# 故事走查对账报告 · {bk.cfg.get('title', bk.name)}（{now()} 北京时间，tools/story_walk.py）", "",
         f"- 正文：{'埋错副本' if bk.eval else '正书'} {len(bk.chapters)} 章；已抽状态 {len(bk.chapters) - len(missing)} 章" + (f"，**缺 {len(missing)} 章**：{missing[:40]}" if missing else ""),
         f"- 脚本对账疑点 {len(conf)} 条 → 裁决：真 {len(real)}，存疑 {len(dub)}，假 {len(fake)}，待裁决 {len(pend)}",
         "- 按类型（真+存疑）：" + "，".join(f"{t} {sum(1 for c in real + dub if c['type'] == t)}" for t in TYPES)] + extra + [""]
    for lab, xs in (("真冲突（送修）", real), ("存疑（一并送修，修稿时核对）", dub), ("待裁决（模型不可用/超时，下次续裁）", pend)):
        L += [f"## {lab}：{len(xs)}", ""]
        for c in sorted(xs, key=lambda y: (y["n"], y["type"])):
            L.append(f"- 第{c['n']}章 {c['type']}：{c['desc']}")
            L.append(f"  - 前文第{c['ref_n']}章：“{c['ref_quote']}”；本处第{c['n']}章：“{c['quote']}”")
            if c.get("fix"): L.append(f"  - 改第{c.get('fix_chapter')}章：{c['fix']}（{c.get('why', '')}；裁决 {c.get('judge', '')}）")
        L.append("")
    L += [f"## 判假（不送修）：{len(fake)}", ""] + [f"- 第{c['n']}章 {c['type']}：{c['desc'][:50]}｜{c.get('why', '')}" for c in fake[:80]] + [""]
    L += ["## 终态账（走到最后一章）", "", f"- 故事时间：{state.get('time')}", f"- 已死：{len(state['dead'])} 人",
          "- 主要人物最高官职：" + "；".join(f"{k} {v[0]}(第{v[1]}章)" for k, v in list(state["rank"].items())[:20]),
          "- 城池归属：" + "；".join(f"{k}{v[2]}于第{v[1]}章" for k, v in list(state["towns"].items())[:30])]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")

def cmd_ledger(a):
    bk = Book(a.book, a.eval)
    deadline = time.time() + a.minutes * 60; os.environ["DATANG_DEADLINE"] = str(int(deadline))
    recs, missing = load_recs(bk)
    conf, state = walk(bk, recs)
    vp = os.path.join(bk.walk, "verdicts.json"); verdicts = jload(vp, {}) or {}
    extra = []
    if bk.eval:
        brecs, _ = load_recs(bk, real=True)
        base_conf, _ = walk(bk, brecs)
        bkeys = {(c["type"], c["n"], QM.norm(c["quote"])[:20]) for c in base_conf}
        conf = [c for c in conf if (c["type"], c["n"], QM.norm(c["quote"])[:20]) not in bkeys]
        extra.append(f"- 埋错副本比正书新冒出的疑点 {len(conf)} 条（只裁决这些；正书本身的疑点 {len(base_conf)} 条留给正书走查）")
    left, unavailable = adjudicate(bk, conf, recs, verdicts, a.adjudicate_max, deadline)
    jsave(vp, verdicts)
    jsave(os.path.join(bk.out, "conflicts.json"), {"at": now(), "eval": bk.eval, "missing": missing, "conflicts": conf})
    jsave(os.path.join(bk.out, "state.json"), state)
    rp = os.path.join(bk.dir, "eval", "走查报告.md") if bk.eval else os.path.join(bk.dir, "continuity", "walk_report.md")
    real = [c for c in conf if c.get("verdict") in ("真", "存疑")]
    if not bk.eval:
        hp = os.path.join(bk.walk, "passes.json"); hist = jload(hp, []) or []
        hist.append({"at": now(), "chapters": len(bk.chapters), "missing": len(missing), "suspects": len(conf), "real": len(real), "pending": left})
        jsave(hp, hist[-30:])
        clean = [h for h in hist if h["missing"] == 0 and h["pending"] == 0]
        two = len(clean) >= 2 and clean[-1]["real"] == 0 and clean[-2]["real"] == 0 and hist[-1] is clean[-1]
        extra.append(f"- 第 {len(hist)} 遍走查；" + ("**最近两遍完整走查都零冲突：已理顺**" if two else "未理顺（要求连续两遍完整走查零冲突）"))
        dp = os.path.join(bk.walk, "DONE")
        if two: open(dp, "w").write(now() + "\n")
        elif os.path.exists(dp): os.remove(dp)
        if a.enqueue:
            got = 0
            for c in real:
                if not verdicts.get(c["key"], {}).get("enqueued") and enqueue(bk, c):
                    got += 1; verdicts[c["key"]]["enqueued"] = now()
            jsave(vp, verdicts); rebuild_queue_txt(bk)
            extra.append(f"- 本遍新送修 {got} 条（{PREFIX}…）")
            open(os.path.join(bk.walk, "enqueued.txt"), "w").write(str(got) + "\n")
    report(bk, conf, state, missing, left, extra, rp)
    log(f"对账：疑点 {len(conf)}，真/存疑 {len(real)}，待裁决 {left}，缺抽取 {len(missing)}；报告 {os.path.relpath(rp, ROOT)}")
    if missing or unavailable or left:
        log(f"未完成：缺抽取 {len(missing)} 章；待裁决 {left} 条" + (f"；模型不可用：{unavailable}" if unavailable else "")); sys.exit(2)

# ---------------- 埋错召回 ----------------
MAP = {"人死又活": ["死人出场", "重复死亡"], "官职倒退": ["官职倒退"], "时间倒流": ["时间倒流"], "事件重演": ["事件重演"], "兵力对不上": ["兵力骤变"]}

def cmd_score(a):
    bk = Book(a.book, True)
    ans = jload(os.path.join(bk.dir, "eval", "answers.json"))
    d = jload(os.path.join(bk.out, "conflicts.json"))
    if not ans or not d: sys.exit("缺 answers.json 或 eval 对账结果，先跑 extract/ledger --eval")
    conf = d["conflicts"]; seeds = ans["seeds"]
    def caught(s, ok_verdicts):
        accept = {s["chapter"]} | {x["n"] for x in s["accept"]}
        return [c for c in conf if c["type"] in MAP[s["type"]] and (c["n"] in accept or c["ref_n"] == s["chapter"]) and c.get("verdict") in ok_verdicts]
    raw = {s["id"]: caught(s, ("真", "存疑", "假", "待裁决")) for s in seeds}
    fin = {s["id"]: caught(s, ("真", "存疑")) for s in seeds}
    used = {id(c) for v in raw.values() for c in v}
    fpos = [c for c in conf if id(c) not in used and c.get("verdict") in ("真", "存疑")]
    nr, nf = sum(1 for v in raw.values() if v), sum(1 for v in fin.values() if v)
    by = collections.Counter(s["type"] for s in seeds if fin[s["id"]])
    L = [f"# 故事走查 · 埋错召回报告（{now()} 北京时间，tools/story_walk.py score）", "",
         f"- 埋错 {len(seeds)} 个（tools/seed_errors.py）；只看埋错副本比正书新冒出的疑点。",
         f"- 脚本对账抓到（裁决前）：{nr}/{len(seeds)} = {nr * 100 // len(seeds)}%",
         f"- **裁决后（真/存疑）召回：{nf}/{len(seeds)} = {nf * 100 // len(seeds)}%**　达标线 80%　{'达标' if nf >= 0.8 * len(seeds) else '未达标'}",
         f"- 误报（裁决为真/存疑但对不上埋点）：{len(fpos)} 条；缺抽取 {len(d.get('missing', []))} 章", "",
         "| 类型 | 抓到 |", "|---|---|"] + [f"| {t} | {by.get(t, 0)}/{sum(1 for s in seeds if s['type'] == t)} |" for t in MAP] + ["", "漏抓："]
    for s in seeds:
        if not fin[s["id"]]:
            why = "脚本没对出" if not raw[s["id"]] else "裁决判假/待裁决：" + "；".join(f"{c.get('verdict')} {c.get('why', '')}" for c in raw[s["id"]])[:80]
            L.append(f"- {s['id']} 第{s['chapter']}章 {s['type']}（{s['why']}）→ {why}")
    L += ["", "误报："] + [f"- 第{c['n']}章 {c['type']}：{c['desc'][:60]}｜{c.get('why', '')}" for c in fpos[:30]]
    open(os.path.join(bk.dir, "eval", "走查召回报告.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    jsave(os.path.join(bk.out, "recall.json"), {"at": now(), "raw": nr / len(seeds), "recall": nf / len(seeds), "false_pos": len(fpos)})
    os.makedirs(bk.out, exist_ok=True)
    open(os.path.join(bk.out, "recall.txt"), "w").write(f"{nf * 100 // len(seeds)}\n")
    print("\n".join(L[:12]))

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["extract", "ledger", "score"])
    ap.add_argument("--book", default="datang"); ap.add_argument("--eval", action="store_true")
    ap.add_argument("--shard", type=int, default=0); ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--minutes", type=int, default=150); ap.add_argument("--enqueue", action="store_true")
    ap.add_argument("--adjudicate-max", type=int, default=250)
    a = ap.parse_args()
    {"extract": cmd_extract, "ledger": cmd_ledger, "score": cmd_score}[a.cmd](a)

if __name__ == "__main__":
    main()
