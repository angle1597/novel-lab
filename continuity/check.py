#!/usr/bin/env python3
"""两书连贯性审查（2026-12-08）。只读正文，只写 continuity/ 下的文件。在仓库根目录运行：
    python3 continuity/check.py --book datang|wuye|all [--range 1-40] [--minutes 45] [--workers 3]

流程（每本书）：
1. 抽取：对“新章”（正文指纹与 state 里记的不同：新写的、被重写的；--range 可强制指定）逐章调免费模型，抽出
   死亡/伤残/官职/所在地/当下出场说话行动的人物/重大事件（战役、城池易手、征服、一次性事件、规则生效作废、阳寿节点）
   + 抽查 3 段做通顺度打分。抽取结果按章缓存在 continuity/state_<书>.json（指纹不变不重抽），台账由缓存逐章累加生成。
2. 检查（每次对全书缓存重新算，便宜；需要模型确认的候选按 key 缓存，只确认一次）：
   - 已死人物再以活人身份出场说话/行动（回忆、尸体、梦境、鬼魂残影、转述除外，由模型逐条确认并给原文句）
   - 同一人物死两次（如太宗反复驾崩）、同一重大事件/战役/城池攻克在相隔≥3章处再次发生、已攻克之地又写“初次攻打”
   - 与细纲卷目标顺序冲突：大唐按 cfg.ONCE_EVENTS 允许的卷、cfg.LATER_PLACES 后卷战场；wuye 按 facts.md 账本里细纲一次性事件的计划章
   - 通顺度：模型打分并指出病句/前后句不接/指代不清
   规矩：每条问题必须带逐字原文，脚本去掉空白和标点后校验原文确实在该章正文里，校验不过的一律不算（记入 rejected 计数）。
3. 输出 continuity/report_<书>.md（本次结果 + 累计未解决），continuity/state/queue_<书>.json（问题章 → 修稿问题单，
   两书复核流程经 continuity/hook.py 读取：大唐 datang/work/cont.py 写进 work/state/repair，wuye 经 queue_status.cont_pending 进复核）。
失败显性：模型全部不可用时已完成的部分照常保存，脚本以非零码退出。"""
import argparse, collections, concurrent.futures as cf, datetime, glob, hashlib, json, os, re, sys, threading, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "continuity")
sys.path.insert(0, os.path.join(ROOT, "datang", "work"))   # 共用免费模型调用层（只用免费模型，自带熔断）
LOCK = threading.Lock()
GAP = 3            # 相隔≥GAP章才算“又发生一次”（跨章收尾/接续不算）
CONFIRM_MAX = int(os.getenv("CONT_CONFIRM_MAX") or 80)   # 每本书每次最多发多少条确认请求，其余留到下一小时（埋错测召回时放大）
# 2026-12-10 埋错测召回（tools/eval_recall.py）：CONT_CHDIR 换正文目录（埋错副本），CONT_OUT 换输出目录（台账/报告/队列），正书默认不变。
OUT = os.path.join(ROOT, os.getenv("CONT_OUT")) if os.getenv("CONT_OUT") else HERE
# CONT_EXTRA=1：升级版对账规则（时间线倒流、称谓官职倒退、全员兵力单调），只算不重抽；召回达标前只在测评里开。
EXTRA = os.getenv("CONT_EXTRA") == "1"
VERSION = 4        # 2026-12-09 v4：加 forces（麾下兵力）、first_meets（写成初次见面）； 抽取提示词版本，改了提示词就 +1，旧缓存自动重抽

def now():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")

def log(msg):
    line = f"[{now()}] {msg}"
    print(line, flush=True)

# ---------------- 书目配置 ----------------
def book_cfg(book):
    if book == "datang":
        import cfg as C
        vols = C.VOLS; last = C.LAST; title = C.BOOK
    else:
        bj = json.load(open(os.path.join(ROOT, "wuye", "book.json"), encoding="utf-8"))
        vols = [tuple(x) for x in bj["vols"]]; last = bj["last"]; title = bj["title"]
    d = os.path.join(ROOT, book)
    chdir = os.path.join(ROOT, os.getenv("CONT_CHDIR")) if os.getenv("CONT_CHDIR") else os.path.join(d, "novel", "chapters")
    return {"book": book, "vols": vols, "last": last, "title": title, "dir": d, "chdir": chdir}

def vol_of(B, n):
    for k, (a, b) in enumerate(B["vols"], 1):
        if a <= n <= b: return k
    return len(B["vols"])

def ch_path(B, n): return os.path.join(B["chdir"], f"第{n:03d}章.md")

def chapters(B):
    out = []
    for p in glob.glob(os.path.join(B["chdir"], "第*章.md")):
        m = re.search(r"第(\d+)章\.md$", p)
        if m: out.append(int(m.group(1)))
    return sorted(out)

def read(p):
    return open(p, encoding="utf-8").read()

def body(t):
    return t.split("\n", 1)[1] if t.startswith("#") and "\n" in t else t

def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]

# ---------------- 原文校验 ----------------
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")
def norm(s): return PUNCT.sub("", s or "")

def verify(quote, text, min_len=6):
    q = norm(quote)
    return len(q) >= min_len and q in norm(body(text))

def para_around(text, quote, extra=1):
    """返回包含 quote 的段落及前后 extra 段（给确认请求做上下文）。"""
    ps = [p for p in body(text).split("\n") if p.strip()]
    q = norm(quote)[:20]
    for i, p in enumerate(ps):
        if q and q in norm(p):
            return "\n".join(ps[max(0, i - extra): i + extra + 1])
    return ""

# ---------------- 模型 ----------------
class Fake:
    """CONT_FAKE=1 时的离线桩（只用于本地测通流程，不产出任何结论）。"""
    @staticmethod
    def generate(prompt, role="track", json_mode=True, deadline=None, tag=""):
        if "【判定】" in prompt: return {"text": '{"real": false, "quote": "", "reason": "fake"}', "model": "fake", "finish": "STOP"}
        return {"text": '{"deaths":[],"injuries":[],"posts":[],"locations":[],"actors":[],"events":[],"rules":[],"lifespan":[],"fluency":{"score":8,"issues":[]}}', "model": "fake", "finish": "STOP"}

def llm():
    if os.getenv("CONT_FAKE") == "1": return Fake
    import llm as L
    return L

def parse_json(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict): return o
            except Exception:
                continue
    return None

def ask_json(prompt, tag, deadline, tries=2):
    L = llm()
    for i in range(tries):
        r = L.generate(prompt + ("" if i == 0 else "\n再次强调：只输出一个合法 JSON 对象，第一个字符必须是 {。"), role="track", json_mode=True, deadline=deadline, tag=tag)
        if r.get("finish") == "MAX_TOKENS": log(f"{tag} 输出被截断（MAX_TOKENS），重试"); continue
        o = parse_json(r["text"])
        if o is not None: o["_model"] = r.get("model"); return o
        log(f"{tag} JSON 解析失败（第{i+1}次）：{r['text'][:120]!r}")
    return None

# ---------------- 种子（现有账本） ----------------
def seed(B):
    """从现有账本读出：已知人物名单、账本记载的已死人物、细纲层一次性事件（带计划章/允许卷）。"""
    s = {"names": [], "dead": [], "once": [], "source": []}
    if B["book"] == "datang":
        import cfg as C
        fj = os.path.join(ROOT, "datang", "novel", "facts.json")
        d = json.load(open(fj, encoding="utf-8")) if os.path.exists(fj) else {}
        s["source"].append("datang/novel/facts.json")
        for v in (d.get("status") or {}).values():
            for x in v:
                nm = re.split(r"[：:]", x, 1)[0].strip()
                if 1 < len(nm) <= 6 and nm not in s["names"]: s["names"].append(nm)
        for x in d.get("dead", []):
            nm = re.split(r"[（(]", x.get("name", ""), 1)[0].strip()
            if re.search(r"失踪|未死|幸存|名义|重伤|待定", x.get("name", "") + x.get("how", "")): continue
            s["dead"].append({"name": nm, "chapter": int(x.get("chapter") or 0), "how": x.get("how", ""), "hist": bool(x.get("hist"))})
        # 史实已死：死期落在第 k 卷时间窗内 → 从第 k+1 卷起不得以活人登场（保守，避免卷内先后误判）
        wins = list(C.WINDOWS.items())
        import facts as F
        for nm, when, how in C.HIST_DEAD:
            t = F.parse_time(when); start = None
            for k, (a, b) in wins:
                ta = F.parse_time(a)
                if t and ta and ta > t: start = C.VOLS[k - 1][0]; break
            if start:
                s["dead"] = [x for x in s["dead"] if x["name"] != nm]
                s["dead"].append({"name": nm, "chapter": start - 1, "how": how + "（史实，按卷时间窗换算）", "hist": True})
        for lab, vols in C.ONCE_EVENTS.items():
            s["once"].append({"event": lab, "vols": vols, "chapter": None})
        # 现有活账本的人物状态表（人物名单补全）
        lp = os.path.join(ROOT, "datang", "novel", "tracking", "ledger.md")
        if os.path.exists(lp):
            s["source"].append("datang/novel/tracking/ledger.md")
            sec = read(lp).split("## 人物状态", 1)[-1].split("\n## ", 1)[0]
            for m in re.finditer(r"^\|\s*([^|\s]{2,6})\s*\|", sec, re.M):
                if m.group(1) not in ("人物", "---") and m.group(1) not in s["names"] and not GENERIC.fullmatch(m.group(1)): s["names"].append(m.group(1))
        s["later_places"] = {str(k): v for k, v in C.LATER_PLACES.items()}
    else:
        fm = os.path.join(ROOT, "wuye", "novel", "facts.md")
        txt = read(fm) if os.path.exists(fm) else ""
        m = re.search(r"<!-- LEDGER_JSON\s*(\{.*\})\s*-->", txt, re.S)
        if m:
            s["source"].append("wuye/novel/facts.md（细纲层账本）")
            try: led = json.loads(m.group(1))
            except Exception as e: raise SystemExit(f"wuye/novel/facts.md 里的 LEDGER_JSON 解析失败：{e}")
            for k, c in sorted(led.get("chapters", {}).items(), key=lambda kv: int(kv[0])):
                n = int(k)
                for g in c.get("gone", []) or []:
                    nm = g if isinstance(g, str) else (g.get("name") or "")
                    nm = re.split(r"[（(]", nm, 1)[0].strip()
                    if nm: s["dead"].append({"name": nm, "chapter": n, "how": "细纲账本记为已死/退场", "hist": False, "ledger_only": True})
                for e in c.get("once", []) or []:
                    s["once"].append({"event": e if isinstance(e, str) else json.dumps(e, ensure_ascii=False), "vols": None, "chapter": n})
        bj = json.load(open(os.path.join(ROOT, "wuye", "book.json"), encoding="utf-8"))
        s["names"] = list(bj.get("names_scan", []))
        s["later_places"] = {}
    return s

# ---------------- 抽取 ----------------
SCHEMA = """{"deaths":[{"name":"人物正式姓名","how":"怎么死的(≤15字)","quote":"本章写他死亡的原句"}],
"injuries":[{"name":"","what":"伤残情况(≤15字)","quote":""}],
"posts":[{"name":"","title":"本章新授/新任的官职或身份","quote":""}],
"locations":[{"name":"","where":"本章结束时所在地"}],
"actors":[{"name":"本章当下场景里亲自说话或行动的人物","quote":"他说话或行动的一句原文"}],
"events":[{"key":"标准化事件名(≤12字，如“攻克白岩城”“白江口大战”“太宗驾崩”)","type":"战役|攻城|城池易手|征服|一次性事件|驾崩|即位|婚约|规则生效|规则作废|阳寿|其他","target":"地点/国家/规则编号/人物","stage":"首次|进行中|完成|再次","quote":"原句"}],
"rules":[{"id":"规则编号或简称","status":"生效|作废|引用","quote":""}],
"lifespan":[{"what":"阳寿变化或余额(≤20字)","quote":""}],
"forces":[{"name":"统兵的人","count":"本章当下他麾下/统领的人数，阿拉伯数字","unit":"人|骑|船","quote":"写出这个人数的原句"}],
"first_meets":[{"a":"人物甲","b":"人物乙","quote":"本章把两人写成第一次见面/初次相识的原句"}],
"fluency":{"score":1到10,"issues":[{"kind":"病句|前后句不接|指代不清|重复啰嗦","quote":"有问题的原句，逐字照抄","why":"问题(≤30字)","fix":"改法(≤30字)"}]}}"""

def sample_ranges(t, k=3, size=650):
    """抽查段：按章指纹在前/中/后三处各取约 size 字的连续段落，互不重叠（同一稿每次抽到的位置相同）。返回 [(起段, 止段)]。"""
    ps = [p for p in body(t).split("\n") if p.strip()]
    n = len(ps); out = []
    if not n: return out
    h = int(fp(t), 16)
    for j in range(k):
        lo = int(j * n / k); hi = int((j + 1) * n / k)
        i = min(lo + (h >> (j * 5)) % max(1, (hi - lo) // 2), max(lo, hi - 1)); e = i
        while e < hi and sum(len(x) for x in ps[i:e]) < size: e += 1
        if e > i: out.append((i, e))
    return out

def marked_body(t):
    """正文里给抽查段加首尾标记（不重复贴正文，省 token）。"""
    ps = [p for p in body(t).split("\n") if p.strip()]
    rs = sample_ranges(t); out = []
    for i, p in enumerate(ps):
        for j, (a, b) in enumerate(rs):
            if i == a: out.append(f"〔抽查段{chr(65+j)}开始〕")
        out.append(p)
        for j, (a, b) in enumerate(rs):
            if i == b - 1: out.append(f"〔抽查段{chr(65+j)}结束〕")
    return "\n".join(out)

def extract_prompt(B, S, n, text):
    names = "、".join(S["names"][:60]) or "（无）"
    extra = ""
    if B["book"] == "datang":
        extra = "【一次性事件标准名（events.key 尽量用这些名字）】" + "、".join(x["event"] for x in S["once"])
    else:
        extra = "【本书设定】规则怪谈：物业通知生效即成规则；沈一用阳寿付代价。规则编号形如 R001。鬼魂、残影、执念体说话不算“死人复活”，但要在 actors 的 name 里注明（如“吴伯残影”）。"
    return f"""你是长篇小说{B['title']}的连贯性审读。读第{n}章正文，只抽取本章正文里“当下发生”的事实，回忆、转述、梦境、计划、传闻不算发生。
只输出一个 JSON，格式：
{SCHEMA}
要求：
- 每条都要带 quote：从正文逐字照抄 8–40 字的一句，不得改字、不得概括；照抄不了就不要写这一条。
- 人名用正式姓名（全书已知人物：{names}）；称呼“陛下”“太宗”“二郎”等要换成本名。
- actors 只列在本章当下场景里亲口说话或亲自动作的人（最多 15 人），尸体、牌位、被提起、回忆里的人不列。
- forces 只列正文明写了人数的（“麾下三百人”“领五千骑”），估算、敌军总数、全军总数不列；first_meets 只列正文明确写成两人第一次见面/初次相识的，久别重逢不列。
- deaths 只列本章当下真的死去的人；“传来死讯”“假死”“生死不明”不列。
- events 只列重大事件（战役、攻城、城池易手、征服一国一地、帝王驾崩即位、婚约、规则生效作废、阳寿关键扣除），日常琐事不列；stage 写这是该事件第一次发生还是已经发生过又来一次。
- fluency：只看正文里〔抽查段X开始〕到〔抽查段X结束〕之间的文字（标记是审读用的，不是正文），给通顺度 1–10 分；issues 最多 5 条，只指出确实读不通的句子（病句、前后句接不上、代词指代不清），quote 必须逐字照抄抽查段里的原句，不要带标记。没有问题就给空数组。
{extra}
【第{n}章正文】
{marked_body(text)}"""

def clean_ext(o, text):
    """只留下原文校验通过的条目；统计被拒条数。"""
    out = {"rejected": 0}
    for k in ("deaths", "injuries", "posts", "actors", "events", "rules", "lifespan", "forces", "first_meets"):
        keep = []
        for x in o.get(k) or []:
            if not isinstance(x, dict): continue
            if verify(x.get("quote", ""), text): keep.append({kk: str(vv)[:80] for kk, vv in x.items()})
            else: out["rejected"] += 1
        out[k] = keep
    out["locations"] = [{kk: str(vv)[:40] for kk, vv in x.items()} for x in (o.get("locations") or []) if isinstance(x, dict)]
    fl = o.get("fluency") or {}
    try: sc = int(float(fl.get("score")))
    except Exception: sc = None
    iss = []
    for x in fl.get("issues") or []:
        if isinstance(x, dict) and verify(x.get("quote", ""), text, 6): iss.append({kk: str(vv)[:120] for kk, vv in x.items()})
        elif isinstance(x, dict): out["rejected"] += 1
    out["fluency"] = {"score": sc, "issues": iss}
    out["model"] = o.get("_model")
    return out

# ---------------- 确认 ----------------
def confirm(B, cache, key, prompt, text, deadline, budget):
    """模型确认候选问题。返回 dict(real, quote, reason) 或 None（预算用完/失败，下次再确认）。"""
    if key in cache: return cache[key]
    with LOCK:
        if budget[0] <= 0: return None
        budget[0] -= 1
    try:
        o = ask_json(prompt, f"cont_cf_{B['book']}", deadline)
    except Exception as e:
        if type(e).__name__ != "LLMUnavailable": raise
        log(f"确认请求：模型不可用（{e}），剩余候选留到下次"); budget[0] = 0; return None
    if o is None: return None
    real = o.get("real") in (True, "true", "是", 1)
    q = str(o.get("quote", ""))
    res = {"real": bool(real and verify(q, text)), "quote": q[:120], "reason": str(o.get("reason", ""))[:120], "at": now()}
    if real and not res["real"]: res["reason"] = "模型判是但原文校验不过，不算：" + res["reason"]
    with LOCK: cache[key] = res
    return res

def cf_prompt(B, n, ctx, question):
    return f"""你是长篇小说{B['title']}的连贯性审读，判断一条疑似矛盾是不是真的。只输出一个 JSON：{{"real": true或false, "quote": "第{n}章里能证明的原句，逐字照抄8–60字", "reason": "一句话理由"}}
【判定】{question}
回忆、转述、梦境、幻觉、尸体、牌位、鬼魂/残影、书信里提到、别人口中的旧事都不算（real=false）；只有正文“当下”确实发生才 real=true。
【第{n}章相关原文】
{ctx}"""

# ---------------- 检查 ----------------
import functools
@functools.lru_cache(maxsize=None)
def bigrams(s):
    s = norm(s); return frozenset({s[i:i + 2] for i in range(len(s) - 1)} or {s})

def sim(a, b):
    A, Bb = bigrams(a), bigrams(b)
    return len(A & Bb) / max(1, len(A | Bb))

GENERIC = re.compile(r"(?:一名|一个|那名|那个|两名|几名|众)?.{0,3}(?:斥候|士兵|亲兵|传令兵|兵卒|小兵|探子|哨兵|守卫|护卫|侍卫|亲卫|军士|士卒|将士|太监|宦官|内侍|宫女|使者|信使|百姓|村民|路人|刺客|死士|细作|黑衣人|保安|住户|业主|邻居|快递员|老者|妇人|男子|女子|少年|众人|敌将|敌兵|倭兵|俘虏)")
def generic(name, S):
    """无名龙套（“斥候”“一名倭兵”）不进生死台账：同一称呼是不同的人，死了一个不代表后面的都是死人。"""
    return bool(GENERIC.fullmatch(name or ""))

def tgt(x):
    return norm(re.split(r"[（(]", x or "", 1)[0])

OUTLINE_SKIP = re.compile(r"回忆|遗物|遗照|墓|悼|生前|死去的|已故|亡魂|鬼魂|残影|残魂|灵柩|祭")
class _OL:
    def __init__(self, texts): self.t = texts
    def get(self, nm, default=()): return [n for n, t in self.t.items() if nm in t] or default
def outline_mentions(B):
    """细纲每章正文（去掉回忆/祭奠类句子），按名字查它在哪些章出场。"""
    texts = {}; hd = re.compile(r"^###\s*第\s*(\d+)\s*章")
    for f in sorted(glob.glob(os.path.join(B["dir"], "novel", "outline", "vol*.md"))):
        if "skeleton" in f or "review_queue" in f: continue
        cur = None
        for line in open(f, encoding="utf-8"):
            m = hd.match(line)
            if m: cur = int(m.group(1)); texts.setdefault(cur, ""); continue
            if cur and not OUTLINE_SKIP.search(line): texts[cur] += line
    return _OL(texts)

def analyze(B, S, st, deadline, budget, texts):
    """对全书缓存做检查。返回问题列表（每条已确认、带原文）。"""
    ex = {int(k): v["ext"] for k, v in st["chapters"].items() if v.get("ext") and int(k) in texts}
    cache = st.setdefault("confirm", {})
    issues = []; pending = 0
    def add(n, kind, sev, desc, quote, how):
        issues.append({"n": n, "kind": kind, "sev": sev, "desc": desc, "quote": quote, "how": how})
    # 1) 死亡台账：正文抽出的死亡（原文校验过）+ 账本/史实
    deaths = collections.defaultdict(list)
    for n in sorted(ex):
        for d in ex[n]["deaths"]:
            if not generic(d["name"], S): deaths[d["name"]].append((n, d))
    dead_at = {nm: L[0][0] for nm, L in deaths.items()}
    for x in S["dead"]:
        if x.get("ledger_only") or x["chapter"] <= 0: continue
        if x["name"] not in dead_at or x["chapter"] < dead_at[x["name"]]: dead_at.setdefault(x["name"], x["chapter"])
    # 1a) 同一人死两次
    for nm, L in deaths.items():
        for (a, da), (b, db) in zip(L, L[1:]):
            if b - a < GAP: continue
            key = f"death2|{nm}|{a}|{b}|{fp(db['quote'])}"
            ctx = para_around(texts[b], db["quote"])
            r = confirm(B, cache, key, cf_prompt(B, b, ctx, f"{nm}已在第{a}章死去（原文：“{da['quote']}”）。第{b}章是不是又写了{nm}当下死去一次（重复死亡）？"), texts[b], deadline, budget)
            if r is None: pending += 1; continue
            if r["real"]: add(b, "重复死亡", 3, f"{nm}在第{a}章已死（“{da['quote'][:40]}”），第{b}章又死一次", r["quote"], f"删去第{b}章的死亡情节，或改成回忆/祭奠；以第{a}章为准")
    # 1b) 已死人物再以活人出场
    for n in sorted(ex):
        for a in ex[n]["actors"]:
            nm = a.get("name", "")
            base = re.split(r"[（(]", nm, 1)[0]
            if re.search(r"残影|鬼|魂|尸|执念|幻", nm): continue
            d = dead_at.get(base)
            if d is None or n <= d: continue
            key = f"dead_alive|{base}|{n}|{fp(a['quote'])}"
            ctx = para_around(texts[n], a["quote"], 2)
            r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"{base}已在第{d}章死去。这段里{base}是不是以活人身份当下亲口说话或亲自行动？"), texts[n], deadline, budget)
            if r is None: pending += 1; continue
            if r["real"]: add(n, "死人复活", 3, f"{base}已在第{d}章死去，第{n}章又以活人身份说话/行动", r["quote"], f"把{base}的戏份换给在世人物，或改成回忆/转述；{base}死于第{d}章")
    # 1c) 写死后又在≥3章以活人出场：多半是“死”的那一章写错了（误杀），只把死亡那章进队改成重伤/失踪/被救，后面各章不动
    first_death = {nm: L[0] for nm, L in deaths.items()}
    by = collections.defaultdict(list)
    for x in issues:
        if x["kind"] == "死人复活": by[x["desc"].split("已在第", 1)[0]].append(x)
    for nm, L in by.items():
        if len(L) < 3 or nm not in first_death: continue
        d, dq = first_death[nm]
        if int(re.search(r"已在第(\d+)章", L[0]["desc"]).group(1)) != d: continue   # 死期来自账本/史实的，不按误杀处理
        for x in L: issues.remove(x)
        add(d, "误杀", 3, f"{nm}在第{d}章写死了，但后文第{'、'.join(str(x['n']) for x in L[:12])}章仍以活人身份出场（如第{L[0]['n']}章“{L[0]['quote'][:40]}”），以后文为准", dq["quote"], f"把第{d}章{nm}的死亡改成重伤/昏迷/失踪/被救，不写死；若剧情必须死，改为后文那些章的问题（另行处理）")
    # 1d) 提前写死（2026-12-09，参照 dsh-novel-forge 细纲闸门）：正文写死的具名人物，在之后章节的细纲里仍出场 → 以细纲为准，死亡那章进队改成重伤/被擒/逃走
    ol = outline_mentions(B)
    flagged = {x["n"] for x in issues if x["kind"] == "误杀"}
    for nm, (d, dq) in first_death.items():
        later = sorted(c for c in ol.get(nm, ()) if c > d)
        if not later: continue
        # 以细纲为准：后文“死人复活”不改后文，只改死亡章
        for x in [x for x in issues if x["kind"] == "死人复活" and x["desc"].startswith(f"{nm}已在第{d}章")]: issues.remove(x)
        if d in flagged: continue
        add(d, "提前写死", 3, f"{nm}在第{d}章写死，但细纲第{'、'.join(map(str, later[:10]))}章仍要他出场，以细纲为准", dq["quote"], f"把第{d}章{nm}的死亡改成重伤/昏迷/被擒/逃走，保留本章冲突与代价；细纲安排的退场章才能写死")
    # 2) 重大事件重复/倒退
    evs = []
    for n in sorted(ex):
        for e in ex[n]["events"]: evs.append((n, e))
    fall = {}
    for n, e in evs:
        if e.get("type") in ("攻城", "城池易手", "征服") and e.get("stage") in ("完成", "首次") and re.search(r"破|克|陷|降|占|收复|夺|平定|灭", e.get("key", "") + e.get("quote", "")):
            fall.setdefault(tgt(e.get("target")), (n, e))
    seen = []
    for n, e in evs:
        typ = e.get("type", "")
        if typ in ("其他", "阳寿", "规则生效", "规则作废") or e.get("stage") == "进行中": continue
        for m, f in seen:
            if n - m < GAP: continue
            same = (tgt(e.get("target")) and tgt(e.get("target")) == tgt(f.get("target")) and typ == f.get("type") and sim(e["key"], f["key"]) >= 0.5) or sim(e["key"], f["key"]) >= 0.75
            if not same: continue
            key = f"dup|{m}|{n}|{fp(f['quote'])}|{fp(e['quote'])}"
            ctx = para_around(texts[n], e["quote"], 2)
            r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"第{m}章已经写过“{f['key']}”（原文：“{f['quote']}”）。第{n}章是不是把同一件事（{e['key']}）又当作新发生的事写了一遍（重复事件/同一战役写两遍）？同一地点后来发生的另一场不同的仗、或接着上回的后续不算。"), texts[n], deadline, budget)
            if r is None: pending += 1; break
            if r["real"]: add(n, "重复事件", 3, f"“{e['key']}”已在第{m}章发生（“{f['quote'][:40]}”），第{n}章又写了一遍", r["quote"], f"第{n}章改成承接第{m}章结果的后续，不得重演")
            break
        # 已攻克之地又写“初次攻打”
        t = tgt(e.get("target"))
        if t and t in fall and fall[t][0] + GAP <= n and typ in ("战役", "攻城") and e.get("stage") == "首次":
            m, f = fall[t]
            key = f"regress|{t}|{m}|{n}|{fp(e['quote'])}"
            ctx = para_around(texts[n], e["quote"], 2)
            r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"{e.get('target')}已在第{m}章被攻克/归附（原文：“{f['quote']}”）。第{n}章是不是又把它写成还没打下、第一次去攻打（进度倒退）？叛乱后再平定若正文交代了叛乱则不算。"), texts[n], deadline, budget)
            if r is None: pending += 1
            elif r["real"]: add(n, "进度倒退", 3, f"{e.get('target')}已在第{m}章攻克，第{n}章又写成初次攻打", r["quote"], f"改成已占领状态下的后续（驻防、平叛等），与第{m}章一致")
        seen.append((n, e))
    # 2b) 规则作废后又写成新生效（wuye）
    void = {}
    for n in sorted(ex):
        for r0 in ex[n]["rules"]:
            rid = norm(r0.get("id"))
            if not rid: continue
            if r0.get("status") == "作废": void.setdefault(rid, (n, r0))
            elif r0.get("status") == "生效" and rid in void and void[rid][0] + GAP <= n:
                m, f = void[rid]
                key = f"rule|{rid}|{m}|{n}|{fp(r0['quote'])}"
                ctx = para_around(texts[n], r0["quote"], 2)
                r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"规则{r0.get('id')}已在第{m}章作废（原文：“{f['quote']}”）。第{n}章是不是在没有交代重新颁布的情况下又把它当成生效中的规则？"), texts[n], deadline, budget)
                if r is None: pending += 1
                elif r["real"]: add(n, "规则倒退", 2, f"规则{r0.get('id')}第{m}章已作废，第{n}章又当作生效", r["quote"], "补一句重新颁布的交代，或改成引用别的生效规则")
    # 3) 与细纲卷目标顺序冲突
    if B["book"] == "datang":
        allow = {x["event"]: x["vols"] for x in S["once"]}
        for n, e in evs:
            k = vol_of(B, n)
            lab = next((l for l in allow if norm(l) == norm(e["key"]) or (sim(l, e["key"]) >= 0.6)), None)
            if lab and k not in allow[lab] and e.get("stage") != "再次":
                key = f"order|{lab}|{n}|{fp(e['quote'])}"
                ctx = para_around(texts[n], e["quote"], 2)
                r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"按细纲，“{lab}”只应发生在第{allow[lab]}卷，本章在第{k}卷。这段是不是写了“{lab}”当下真的发生？"), texts[n], deadline, budget)
                if r is None: pending += 1
                elif r["real"]: add(n, "顺序冲突", 3, f"“{lab}”按细纲在第{allow[lab]}卷，第{n}章（卷{k}）提前/延后发生", r["quote"], f"按细纲顺序改：本卷只写到铺垫，不让“{lab}”在此发生")
            for kv, places in S.get("later_places", {}).items():
                if k >= int(kv): continue
                if e.get("type") in ("战役", "攻城", "城池易手", "征服"):
                    hit = next((p for p in places if p in (e.get("target", "") + e.get("key", ""))), None)
                    if hit:
                        key = f"later|{hit}|{n}|{fp(e['quote'])}"
                        ctx = para_around(texts[n], e["quote"], 2)
                        r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"按细纲，{hit}一带的战事在第{kv}卷才开打，本章在第{k}卷。这段是不是写了在{hit}当下开战/攻城/登陆？"), texts[n], deadline, budget)
                        if r is None: pending += 1
                        elif r["real"]: add(n, "顺序冲突", 3, f"{hit}的战事按细纲在第{kv}卷，第{n}章（卷{k}）就打了（如没打完高句丽先打倭国）", r["quote"], f"本卷只能谋划，不能在{hit}开战")
    else:
        plan = [x for x in S["once"] if x["chapter"]]
        for n, e in evs:
            k = vol_of(B, n)
            best = max(plan, key=lambda x: sim(x["event"], e["key"] + e.get("target", "")), default=None)
            if not best or sim(best["event"], e["key"] + e.get("target", "")) < 0.45: continue
            kp = vol_of(B, best["chapter"])
            if kp <= k: continue
            key = f"order|{best['chapter']}|{n}|{fp(e['quote'])}"
            ctx = para_around(texts[n], e["quote"], 2)
            r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"按细纲，“{best['event']}”计划在第{best['chapter']}章（第{kp}卷）发生，本章是第{n}章（第{k}卷）。这段是不是已经把这件事当下写了出来（提前发生）？"), texts[n], deadline, budget)
            if r is None: pending += 1
            elif r["real"]: add(n, "顺序冲突", 2, f"细纲第{best['chapter']}章的“{best['event'][:30]}”在第{n}章提前发生", r["quote"], "改成铺垫/伏笔，留到细纲规定章节再发生")
    # 3c) 官职/兵力单调（2026-12-09，借 long-novel-writer progression）：降必须有事件（贬、罚、战损、分兵、调走）
    import cards as CDS
    hero = CDS.HERO.get(B["book"])
    best = {}; troop = {}
    for n in sorted(ex):
        for x in ex[n].get("posts", []):
            nm, r = x.get("name", ""), CDS.rank_of(x.get("title"))
            if not nm or not r: continue
            if nm in best and r < best[nm][0] and n - best[nm][1] >= 1:
                key = f"rankdown|{nm}|{n}|{fp(x.get('quote',''))}"
                ctx = para_around(texts[n], x.get("quote", ""), 2)
                rr = confirm(B, cache, key, cf_prompt(B, n, ctx, f"{nm}在第{best[nm][1]}章已是“{best[nm][2]}”，本章写成“{x.get('title')}”（更低）。本章是不是在没写贬职、降罪、受罚、罢官等事件的情况下，把{nm}的现任官职写低了？（兼任、旧称、别人口误、回忆不算）"), texts[n], deadline, budget)
                if rr is None: pending += 1
                elif rr["real"]: add(n, "官职倒退", 2, f"{nm}第{best[nm][1]}章已是{best[nm][2]}，第{n}章无故写成{x.get('title')}", rr["quote"], f"按台账写{best[nm][2]}；若剧情要降职，本章必须写出贬职事件")
            if nm not in best or r >= best[nm][0]: best[nm] = (r, n, x.get("title"))
        if B["book"] != "datang": continue
        for x in ex[n].get("forces", []):
            nm = x.get("name", ""); c = str(x.get("count", ""))
            if nm != hero or not c.isdigit(): continue
            c = int(c)
            if nm in troop and c < troop[nm][0] * 0.6 and n - troop[nm][1] >= GAP:
                key = f"troopdown|{nm}|{n}|{fp(x.get('quote',''))}"
                ctx = para_around(texts[n], x.get("quote", ""), 2)
                rr = confirm(B, cache, key, cf_prompt(B, n, ctx, f"{nm}在第{troop[nm][1]}章麾下已有{troop[nm][0]}人，本章写他麾下只有{c}人。本章或这段前后是不是没交代战损、分兵、调走、裁撤等原因，就把他的兵力写少了？（只带一支分队执行任务并写明了的不算）"), texts[n], deadline, budget)
                if rr is None: pending += 1
                elif rr["real"]: add(n, "兵力倒退", 2, f"{nm}第{troop[nm][1]}章麾下{troop[nm][0]}人，第{n}章无故只剩{c}人", rr["quote"], f"写清其余兵马去向（分兵/留守/战损），或按{troop[nm][0]}人写")
            if nm not in troop or c >= troop[nm][0]: troop[nm] = (c, n)
    # 3d) 重复初见：已同场过的两人又被写成第一次见面
    together = collections.defaultdict(list)
    for n in sorted(ex):
        acts = {a.get("name") for a in ex[n]["actors"]}
        for m in ex[n].get("first_meets", []):
            a_, b_ = m.get("a", ""), m.get("b", "")
            prev = [k for k in together.get(frozenset((a_, b_)), []) if k < n - 1]
            if a_ and b_ and prev:
                key = f"meet2|{a_}|{b_}|{n}|{fp(m.get('quote',''))}"
                ctx = para_around(texts[n], m.get("quote", ""), 2)
                rr = confirm(B, cache, key, cf_prompt(B, n, ctx, f"{a_}和{b_}在第{prev[0]}章就已同场说话（共{len(prev)}章）。本章是不是把他俩写成了第一次见面、互不相识？"), texts[n], deadline, budget)
                if rr is None: pending += 1
                elif rr["real"]: add(n, "重复初见", 2, f"{a_}与{b_}第{prev[0]}章已见过，第{n}章又写成初见", rr["quote"], f"改成再见/重逢的写法，可提一句第{prev[0]}章那次")
        names = sorted(x for x in acts if x)
        for i in range(len(names)):
            for j in range(i + 1, len(names)): together[frozenset((names[i], names[j]))].append(n)
    # 3e) 升级版对账规则（2026-12-10，借 novel-harness 单调账/时间线思路，只借思路自写）：CONT_EXTRA=1 才开
    if EXTRA: pending += extra_checks(B, S, ex, texts, cache, deadline, budget, add, dead_at)
    # 4) 通顺度
    for n in sorted(ex):
        fl = ex[n]["fluency"]; sc = fl.get("score")
        for x in fl.get("issues", []):
            add(n, "通顺", 1 if (sc or 10) >= 6 else 2, f"{x.get('kind','')}：{x.get('why','')}（本章通顺分{sc}）", x["quote"], x.get("fix", ""))
    return issues, pending

# ---------------- 升级版对账规则（CONT_EXTRA=1） ----------------
ERAS = {"贞观": 627, "永徽": 650, "显庆": 656, "龙朔": 661, "麟德": 664, "乾封": 666, "总章": 668, "咸亨": 670}
CNUM = {"元": 1, "正": 1, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "冬": 11, "腊": 12}
def cn2i(t):
    if t.isdigit(): return int(t)
    if t in ("冬",): return 11
    if t in ("腊",): return 12
    if "十" in t:
        a, _, b = t.partition("十"); return (CNUM.get(a, 1) if a else 1) * 10 + (CNUM.get(b, 0) if b else 0)
    return CNUM.get(t, 0)
DATE = re.compile(r"(贞观|永徽|显庆|龙朔|麟德|乾封|总章|咸亨)([元一二三四五六七八九十\d]{1,4})年(?:(闰)?([正腊冬元一二三四五六七八九十\d]{1,3})月)?")
NOT_NOW = re.compile(r"当年|那年|那一年|回想|想起|想到|记得|回忆|曾经|曾|昔|从前|往年|去年|前年|旧事|以前|之前|早在|明年|来年|后年|将要|将在|届时|待到|等到|之后|以后|预计|计划|最迟|限期|史书|史载|历史|记载|前世|上辈子|原本|本该|本应|生于|出生|梦")
SPEAK = r"(?:道|说|笑道|喝道|吼道|问道|答道|抱拳|拱手|点头|摇头|起身|上前|拔刀|下令|沉声|开口|大笑|冷笑|应道|领命)"
def sents(t):
    return [x for x in re.split(r"(?<=[。！？!?])|\n", body(t)) if x and x.strip()]

def extra_checks(B, S, ex, texts, cache, deadline, budget, add, dead_at):
    import cards as CDS
    pend = 0
    # E1 时间线：按故事内年月记“当下时间”，后文当下时间早于前文 ≥3 个月 → 时间倒流（回忆/计划/旧事句不算）
    T = None
    for n in sorted(texts):
        cand = None; upd = []
        for x in sents(texts[n]):
            if NOT_NOW.search(x): continue
            for m in DATE.finditer(x):
                y = ERAS[m[1]] + cn2i(m[2]) - 1; mo = cn2i(m[4]) if m[4] else 0
                hi = y * 12 + (mo or 12); lo = y * 12 + (mo or 1)
                if T and hi < T[0] - 2 and n > T[1] and cand is None: cand = (x.strip(), m.group(0))
                else: upd.append((lo, m.group(0)))
        if cand:
            key = f"time|{n}|{fp(cand[0])}"
            ctx = para_around(texts[n], cand[0], 2) or cand[0]
            r = confirm(B, cache, key, cf_prompt(B, n, ctx, f"前文第{T[1]}章故事当下时间已到“{T[2]}”。本章这句“{cand[0][:60]}”是不是把故事当下的时间写成了更早的“{cand[1]}”（时间倒流）？回忆、追述、引用旧事、书信落款旧日期不算。"), texts[n], deadline, budget)
            if r is None: pend += 1
            elif r["real"]: add(n, "时间倒流", 2, f"第{T[1]}章已是{T[2]}，第{n}章当下又写成{cand[1]}", r["quote"], f"按时间线改成{T[2]}之后的时间，或删去年月")
        for v, lab in upd:
            if T is None or v > T[0]: T = (v, n, lab)
    # E2 称谓里的官职：“校尉陆兴汉”“陆兴汉校尉”这类当下称呼低于台账最高官职 → 官职倒退（补抽取只记新授官职的漏）
    rw = "|".join(p for _, p in CDS.RANKS)
    best = {}
    for n in sorted(texts):
        for x in (ex.get(n) or {}).get("posts", []):
            nm, r0 = x.get("name", ""), CDS.rank_of(x.get("title"))
            if nm and r0 and (nm not in best or r0 > best[nm][0]): best[nm] = (r0, n, x.get("title"))
        hit = None
        for nm, (r0, m0, t0) in list(best.items()):
            if m0 >= n or len(nm) < 2: continue
            for x in sents(texts[n]):
                if NOT_NOW.search(x) or re.search(CDS.SKIP, x): continue
                for m in re.finditer(rf"(?:{rw}){re.escape(nm)}|{re.escape(nm)}(?:{rw})", x):
                    w = m.group(0).replace(nm, "")
                    rr = CDS.rank_of(w)
                    if rr and rr < r0: hit = (nm, x.strip(), w, r0, m0, t0); break
                if hit: break
            if hit: break
        if hit:
            nm, x, w, r0, m0, t0 = hit
            key = f"rankname|{nm}|{n}|{fp(x)}"
            r = confirm(B, cache, key, cf_prompt(B, n, para_around(texts[n], x, 2) or x, f"{nm}在第{m0}章已是“{t0}”。本章这句“{x[:60]}”是不是把{nm}的现任官职写成了更低的“{w}”（官职倒退）？兼任、旧称、回忆、别人口误不算。"), texts[n], deadline, budget)
            if r is None: pend += 1
            elif r["real"]: add(n, "官职倒退", 2, f"{nm}第{m0}章已是{t0}，第{n}章称作{w}", r["quote"], f"按台账写{t0}；若要降职，本章写出贬职事件")
    # E3 兵力单调扩到全部具名统兵人（原规则只看主角）
    hero = CDS.HERO.get(B["book"]); troop = {}
    for n in sorted(ex):
        for x in ex[n].get("forces", []):
            nm = x.get("name", ""); c = str(x.get("count", ""))
            if not nm or nm == hero or generic(nm, S) or not c.isdigit(): continue
            c = int(c)
            if nm in troop and c < troop[nm][0] * 0.6 and n - troop[nm][1] >= GAP:
                key = f"troopdown|{nm}|{n}|{fp(x.get('quote',''))}"
                rr = confirm(B, cache, key, cf_prompt(B, n, para_around(texts[n], x.get("quote", ""), 2), f"{nm}在第{troop[nm][1]}章麾下已有{troop[nm][0]}人，本章写他麾下只有{c}人。是不是没交代战损、分兵、调走、裁撤等原因就把兵力写少了？（只带分队执行任务并写明的不算）"), texts[n], deadline, budget)
                if rr is None: pend += 1
                elif rr["real"]: add(n, "兵力倒退", 2, f"{nm}第{troop[nm][1]}章麾下{troop[nm][0]}人，第{n}章无故只剩{c}人", rr["quote"], f"写清其余兵马去向，或按{troop[nm][0]}人写")
            if nm not in troop or c >= troop[nm][0]: troop[nm] = (c, n)
    # E4 已攻克之地又写“攻破/拿下”（原规则只看 stage=首次）
    fall = {}
    for n in sorted(ex):
        for e in ex[n]["events"]:
            t = tgt(e.get("target")); typ = e.get("type", "")
            if not t or typ not in ("攻城", "城池易手", "征服", "战役"): continue
            if t in fall and n - fall[t][0] >= GAP and e.get("stage") in ("完成", "首次") and re.search(r"破|克|陷|降|占|夺|拿下|攻下", e.get("key", "") + e.get("quote", "")):
                m, f = fall[t]
                key = f"refall|{t}|{m}|{n}|{fp(e['quote'])}"
                r = confirm(B, cache, key, cf_prompt(B, n, para_around(texts[n], e["quote"], 2), f"{e.get('target')}已在第{m}章被攻克（原文：“{f['quote']}”）。第{n}章是不是在没交代失守/叛乱的情况下，又把它当作新攻下的写了一遍（事件重演）？"), texts[n], deadline, budget)
                if r is None: pend += 1
                elif r["real"]: add(n, "重复事件", 3, f"{e.get('target')}第{m}章已攻克，第{n}章又攻克一次", r["quote"], f"改成已占领后的后续，与第{m}章一致")
            elif typ in ("攻城", "城池易手", "征服") and e.get("stage") in ("完成", "首次") and re.search(r"破|克|陷|降|占|夺|拿下|攻下|平定|灭", e.get("key", "") + e.get("quote", "")):
                fall.setdefault(t, (n, e))
    # E5 死人开口：已死具名人物名字后紧跟说话/动作（补 actors 抽取的漏）
    for nm, d in dead_at.items():
        if len(nm) < 2 or generic(nm, S): continue
        tried = 0
        for n in sorted(texts):
            if n <= d or tried >= 4: continue
            for x in sents(texts[n]):
                if NOT_NOW.search(x) or re.search(r"残影|鬼|魂|尸|灵|牌位|遗|墓|祭", x): continue
                if re.search(re.escape(nm) + r"[^。！？“”]{0,8}" + SPEAK, x):
                    tried += 1
                    key = f"deadspeak|{nm}|{n}|{fp(x)}"
                    r = confirm(B, cache, key, cf_prompt(B, n, para_around(texts[n], x, 2) or x, f"{nm}已在第{d}章死去。这段里{nm}是不是以活人身份当下亲口说话或亲自行动？"), texts[n], deadline, budget)
                    if r is None: pend += 1
                    elif r["real"]: add(n, "死人复活", 3, f"{nm}已在第{d}章死去，第{n}章又以活人身份说话/行动", r["quote"], f"把{nm}的戏份换给在世人物，或改成回忆；{nm}死于第{d}章")
                    break
    return pend

def ledger(B, S, st):
    """逐章累加出当前台账（给人看、给后续检查用）。"""
    people = {}; events = []; rules = {}; life = []
    for k in sorted(st["chapters"], key=int):
        n = int(k); e = st["chapters"][k].get("ext")
        if not e: continue
        for a in e["actors"]:
            p = people.setdefault(a["name"], {}); p["last_seen"] = n
        for d in e["deaths"]:
            p = people.setdefault(d["name"], {}); p.setdefault("died", n); p.setdefault("how", d.get("how", ""))
        for x in e["injuries"]: people.setdefault(x["name"], {}).setdefault("injuries", []).append(f"第{n}章 {x.get('what','')}")
        for x in e["posts"]: people.setdefault(x["name"], {})["post"] = f"{x.get('title','')}（第{n}章）"
        for x in e["locations"]:
            if x.get("name"): people.setdefault(x["name"], {})["where"] = f"{x.get('where','')}（第{n}章）"
        for x in e["events"]: events.append({"n": n, "key": x.get("key"), "type": x.get("type"), "target": x.get("target"), "stage": x.get("stage")})
        for x in e["rules"]:
            r = rules.setdefault(x.get("id", ""), {})
            if x.get("status") == "生效": r.setdefault("start", n)
            if x.get("status") == "作废": r.setdefault("void", n)
        for x in e["lifespan"]: life.append({"n": n, "what": x.get("what")})
        for x in e.get("forces", []):
            if x.get("name"): people.setdefault(x["name"], {})["forces"] = f"{x.get('count','')}{x.get('unit','') or '人'}（第{n}章）"
    for x in S["dead"]:
        p = people.setdefault(x["name"], {}); p.setdefault("ledger_dead", f"第{x['chapter']}章前：{x['how']}" if x["chapter"] else x["how"])
    return {"people": people, "events": events, "rules": rules, "lifespan": life}

# ---------------- 主流程 ----------------
def run_book(book, rng, minutes, workers, full):
    B = book_cfg(book); S = seed(B)
    sp = os.path.join(OUT, f"state_{book}.json")
    st = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    st.setdefault("chapters", {}); st.setdefault("confirm", {}); st.setdefault("runs", [])
    t0 = time.time(); deadline = t0 + minutes * 60 * 0.75; cdeadline = t0 + minutes * 60   # 留四分之一时间给确认请求
    os.environ["DATANG_DEADLINE"] = str(int(cdeadline))
    have = chapters(B); texts = {n: read(ch_path(B, n)) for n in have}
    if rng:
        a, b = rng; todo = [n for n in have if a <= n <= b]
    else:
        todo = [n for n in have if full or st["chapters"].get(str(n), {}).get("fp") != fp(texts[n]) or st["chapters"].get(str(n), {}).get("v") != VERSION]
    todo.sort(key=lambda n: (n % 5, n))   # 交错顺序：时间不够时也先让全书各段都有台账，跨章矛盾（前死后活、前打后又打）能尽早配上对
    log(f"{book}：正文 {len(have)} 章，本次待抽取 {len(todo)} 章")
    done, failed, unavailable = [], [], [None]
    def one(n):
        if time.time() > deadline - 120: return n, "timeout"
        try:
            o = ask_json(extract_prompt(B, S, n, texts[n]), f"cont_ex_{book}_{n}", deadline)
            if o is None and time.time() > deadline - 30: return n, "timeout"
        except Exception as e:
            if type(e).__name__ == "LLMUnavailable":
                if "deadline" in str(e) or time.time() > deadline - 30: return n, "timeout"   # 本次时间用完，留到下一小时，不算故障
                unavailable[0] = str(e); return n, "unavailable"
            log(f"第{n}章 抽取异常：{type(e).__name__} {e}"); traceback.print_exc(); return n, "error"
        if o is None: return n, "json"
        ext = clean_ext(o, texts[n])
        with LOCK:
            st["chapters"][str(n)] = {"fp": fp(texts[n]), "v": VERSION, "ext": ext, "at": now()}
        return n, "ok"
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for n, r in pool.map(one, todo):
            (done if r == "ok" else failed).append((n, r))
            if r == "ok" and len(done) % 10 == 0:
                json.dump(st, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=0); log(f"{book} 已抽取 {len(done)} 章")
    # 被删掉的章（重置重写）不再参与检查
    for k in list(st["chapters"]):
        if int(k) not in texts: del st["chapters"][k]
    budget = [CONFIRM_MAX]
    issues, pending = analyze(B, S, st, cdeadline, budget, texts) if (unavailable[0] is None) else ([], 0)
    if unavailable[0] is not None:
        old = json.load(open(os.path.join(OUT, "state", f"queue_{book}.json"), encoding="utf-8")) if os.path.exists(os.path.join(OUT, "state", f"queue_{book}.json")) else {}
        issues = old.get("issues", []); pending = old.get("pending", 0)
    ok_now = [n for n, _ in done]
    st["ledger"] = ledger(B, S, st); st["seed"] = {"source": S["source"], "dead": S["dead"], "names": S["names"]}
    st["last_check"] = {"at": now(), "checked": ok_now, "failed": [f"{n}:{r}" for n, r in failed], "upto": max(have) if have else 0}
    st["runs"] = (st["runs"] + [{"at": now(), "extracted": len(ok_now), "failed": len(failed), "issues": len(issues), "pending_confirm": pending, "unavailable": unavailable[0]}])[-48:]
    json.dump(st, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    write_queue(B, issues, pending)
    write_report(B, st, issues, ok_now, failed, pending, unavailable[0])
    log(f"{book}：抽取成功 {len(ok_now)}，失败 {len(failed)}，问题 {len(issues)}，待确认 {pending}")
    bad = [n for n, r in failed if r == "error"]; js = [n for n, r in failed if r == "json"]
    if bad: log(f"{book}：抽取异常 {bad}")
    if len(js) >= 3: log(f"{book}：JSON 连续失败 {len(js)} 章 {js}")
    return unavailable[0] is None and not bad and len(js) < 3

QUEUE_SEV = 2   # 严重度≥2 的问题，或同章通顺问题≥2 条 / 通顺分≤5 → 进修稿队列

def write_queue(B, issues, pending):
    by = collections.defaultdict(list)
    for x in issues: by[x["n"]].append(x)
    q = {}
    for n, L in sorted(by.items()):
        flu = [x for x in L if x["kind"] == "通顺"]
        if any(x["sev"] >= QUEUE_SEV for x in L) or len(flu) >= 2:
            q[str(n)] = {"issues": [{"type": "连贯性·" + x["kind"], "desc": x["desc"], "quote": x["quote"], "how": x["how"]} for x in sorted(L, key=lambda y: -y["sev"])][:10]}
    os.makedirs(os.path.join(OUT, "state"), exist_ok=True)
    json.dump({"at": now(), "chapters": q, "issues": issues, "pending": pending}, open(os.path.join(OUT, "state", f"queue_{B['book']}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def write_report(B, st, issues, ok_now, failed, pending, unavail):
    L = [f"# 连贯性审查 · {B['title']}（{now()} 北京时间，脚本生成）", ""]
    to = [n for n, r in failed if r == "timeout"]; bad = [f"{n}:{r}" for n, r in failed if r != "timeout"]
    L.append(f"- 本次抽取：{len(ok_now)} 章" + (f"（{min(ok_now)}–{max(ok_now)}）" if ok_now else "") + (f"；时间用完未轮到 {len(to)} 章（下一小时继续）" if to else "") + (f"；**抽取失败 {len(bad)} 章：{' '.join(bad[:30])}**" if bad else ""))
    if unavail: L.append(f"- **模型不可用：{unavail}**（本次未做检查，下表沿用上次结果）")
    L.append(f"- 已建台账章数：{len(st['chapters'])}；累计未解决问题：{len(issues)} 条（严重 {sum(x['sev']==3 for x in issues)}，中 {sum(x['sev']==2 for x in issues)}，通顺 {sum(x['kind']=='通顺' for x in issues)}）；候选待模型确认：{pending} 条（下次继续）")
    rej = sum(int(v.get("ext", {}).get("rejected", 0)) for v in st["chapters"].values())
    L.append(f"- 原文校验拒掉的模型条目（引文不在正文里）：累计 {rej} 条，不计入问题")
    nq = len(json.load(open(os.path.join(OUT, "state", f"queue_{B['book']}.json"), encoding="utf-8"))["chapters"])
    L.append(f"- 台账：continuity/state_{B['book']}.json；修稿队列：continuity/state/queue_{B['book']}.json（进队 {nq} 章，由两书复核流程修）")
    L += ["", "## 本次新查章节里的问题", ""]
    new = [x for x in issues if x["n"] in set(ok_now)]
    L += [fmt(x) for x in sorted(new, key=lambda y: (-y["sev"], y["n"]))] or ["（无）"]
    L += ["", "## 累计未解决（按严重度）", ""]
    L += [fmt(x) for x in sorted(issues, key=lambda y: (-y["sev"], y["n"]))] or ["（无）"]
    dead = {k: v for k, v in st.get("ledger", {}).get("people", {}).items() if v.get("died")}
    L += ["", "## 台账摘要：正文里已死人物", ""] + [f"- {k}：第{v['died']}章（{v.get('how','')}）" for k, v in sorted(dead.items(), key=lambda kv: kv[1]["died"])][:120]
    open(os.path.join(OUT, f"report_{B['book']}.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

SEVN = {3: "严重", 2: "中", 1: "轻"}
def fmt(x):
    return f"- [{SEVN[x['sev']]}] 第{x['n']}章 {x['kind']}：{x['desc']}｜原文：“{x['quote'][:80]}”｜改法：{x['how'][:60]}"

def parse_range(s):
    if not s: return None
    a, _, b = s.partition("-"); return int(a), int(b or a)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="all"); ap.add_argument("--range", default="")
    ap.add_argument("--minutes", type=int, default=45); ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--full", action="store_true", help="全部章节重抽（忽略缓存）")
    a = ap.parse_args()
    books = ["datang", "wuye"] if a.book == "all" else [a.book]
    ok = True
    for b in books:
        ok = run_book(b, parse_range(a.range), a.minutes, a.workers, a.full) and ok
    if not ok: log("有章节抽取失败或模型不可用（见上），以非零码退出"); sys.exit(2)

if __name__ == "__main__":
    main()
