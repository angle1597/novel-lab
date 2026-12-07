#!/usr/bin/env python3
"""串行细纲（2026-12-07 重做）。在 datang/ 下运行：python3 work/plan.py --minutes 300 [--stop-after-one]
顺序：
 1. bible：免费模型按 prompts/fixes.md 出 01-设定集 v2 和 02-总纲 v3（逐卷首尾相接的起止月份），脚本校验，不合格最多重生 2 次。
 2. seed：用第1–40章真实正文与摘要写卷一结尾状态卡 outline/vol1.end.md，初始化事实账本 facts.json。
 3. 卷2→卷8 一卷一卷：骨架（每章一行，含时间/地点/出场人物/一次性事件标签）→ 校验 → 分批细纲 → 校验 → 卷末状态卡 + 账本更新。
    每卷输入：上一卷结尾状态卡 + 截至上一卷的事实账本。校验：一次性事件不重复、已死人物不再登场、时间不倒流、不提前写后卷地点/事件。
产物：novel/outline/volK.skeleton.md、volK.md、volK.start.md（=上一卷 end）、volK.end.md、volK.done；novel/facts.json/.md。
本脚本只写 novel/outline/、novel/facts.*、01/02 与 work/logs/plan.log。"""
import argparse, os, re, sys, time, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, facts as F
from core import rd, wr, log, N

FIX = lambda: rd("work/prompts/fixes.md")
CN_VOL = "一二三四五六七八"
PATHS = ["novel/outline", "novel/facts.json", "novel/facts.md", "novel/01-设定集.md", "novel/02-总纲.md", "work/logs/plan.log"]

def vol1_summaries():
    import ops
    return "\n".join(f"第{n}章 {core.title_of(n)}：{ops.ch_state(n).get('summary','')}" for n in range(1, 41))

def save(msg):
    core.commit(msg, PATHS)

NEG = re.compile(r"禁|不得|没有|不能|删除|不再|严禁|不用|不写|不许|避免|杜绝|不可|勿|替代|代替|改为|改用|换成|→|而非|不是|❌|×|不出现|不准|红线|取代"+r"|留到|属于后|后卷|下一卷|下卷|之后才")

def modern_lines(text):
    out = []
    for line in text.splitlines():
        if NEG.search(line): continue
        out += [w for w in cfg.BANNED_TEXT if w in line and w != "全书完"]
    return sorted(set(out))


# ---------------- 放宽规则（2026-12-07 晚）----------------
# 每次生成最多 4 次（1 次 + 重试 3 次）。仍不合格时，只要没有“硬错误”（结构缺失/章号/起止/截断），
# 就取问题最少的一稿放宽收下，剩余问题记入 novel/outline/review_queue.md 待复核，不再卡死整条流水线。
HARD = re.compile(r"^(缺少卷|卷\d章号|卷\d起止|输出被截断|缺“## 贯穿型对手|缺章|缺第\d+章|第\d+章缺字段)")
TRIES = 4

def hard_errs(errs): return [e for e in errs if HARD.search(e)]

def queue_review(what, errs):
    p = "novel/outline/review_queue.md"
    old = rd(p) or "# 待复核队列（校验放宽收下的稿，复核时逐条处理）\n"
    wr(p, old.rstrip() + f"\n\n## {time.strftime('%m-%d %H:%M')} {what}\n" + "\n".join(f"- {e}" for e in errs) + "\n")
    log(f"{what}：放宽收下，{len(errs)} 条问题进待复核队列")
    core.summary(f"- {what}：校验 {TRIES} 次未全过，放宽收下，{len(errs)} 条进待复核队列")

FORBID_HEAD = re.compile(r"不能写|不得写|禁写|不可写|留给后|属于后卷|本卷禁")
def strip_forbid(text):
    """去掉每卷“本卷不能写的事”小节（模型按提示列出的后卷事件，例如“太宗驾崩（卷八）”），其余照常校验。"""
    out, skip = [], False
    for l in text.splitlines():
        st = l.strip()
        if FORBID_HEAD.search(st): skip = True; continue
        if skip and (st.startswith("#") or re.match(r"^(\*\*|【|[0-9一二三四五六七八九十]+[、.．])", st) or re.match(r"^[-*]\s*\*\*", st)):
            skip = False
        if not skip: out.append(l)
    return "\n".join(out)

# ---------------- 1. 设定集 v2 + 总纲 v3 ----------------
def vol_sections(g):
    secs = {}
    ms = list(re.finditer(r"^###\s*卷([一二三四五六七八1-8])《([^》]+)》｜第(\d+)[–\-—~～至](\d+)章｜(.+?)\s*(?:至|—|–|-|~)\s*(.+?)\s*$", g, re.M))
    for i, m in enumerate(ms):
        k = CN_VOL.index(m[1]) + 1 if m[1] in CN_VOL else int(m[1])
        end = ms[i + 1].start() if i + 1 < len(ms) else len(g)
        secs[k] = {"name": m[2], "lo": int(m[3]), "hi": int(m[4]), "start": m[5].strip(), "end": m[6].strip(), "text": g[m.start():end]}
    return secs

def check_master(g):
    errs = []
    secs = vol_sections(g)
    for k in range(1, 9):
        s = secs.get(k)
        if not s: errs.append(f"缺少卷{CN_VOL[k-1]}的标题行（格式：### 卷{CN_VOL[k-1]}《卷名》｜第a–b章｜起 至 止）"); continue
        lo, hi = cfg.VOLS[k - 1]
        if (s["lo"], s["hi"]) != (lo, hi): errs.append(f"卷{k}章号应为第{lo}–{hi}章")
        if F.parse_time(s["start"]) != F.parse_time(cfg.WINDOWS[k][0]) or F.parse_time(s["end"]) != F.parse_time(cfg.WINDOWS[k][1]):
            errs.append(f"卷{k}起止必须是“{cfg.WINDOWS[k][0]} 至 {cfg.WINDOWS[k][1]}”")
    if errs: return errs
    t = lambda k: secs[k]["text"]
    if "刘仁轨" not in t(6): errs.append("卷六水军统帅必须是刘仁轨")
    for k in range(3, 9):
        for line in t(k).splitlines():
            if "张亮" in line and not re.search(r"诛|死|伏法|谋反|旧事", line): errs.append(f"卷{k}张亮以活人出现（他已于贞观二十年三月被诛）")
    if not ("孝德" in t(7) and "中大兄" in t(7)): errs.append("卷七必须写孝德天皇在难波、中大兄为皇太子")
    if "李勣" not in t(7): errs.append("卷七难波受降由李勣持节代行")
    for line in t(7).splitlines():
        if "入鹿" in line and not re.search(r"余党|旧部|已死|身死|乙巳|死于", line): errs.append("卷七不得让苏我入鹿活着登场")
        if "皇极" in line and "出降" in line: errs.append("卷七删去皇极出降")
    if "长安" not in t(4): errs.append("卷四末太宗回长安")
    for k in (5, 6, 7):
        for line in t(k).splitlines():
            if not NEG.search(line) and re.search(r"(李世民|太宗|陛下).{0,8}(亲征|亲临|御驾|督战|登船|临阵)", line): errs.append(f"卷{k}太宗不得再上前线：{line[:40]}")
    for k in (5, 6, 7, 8):
        if not re.search(r"新罗|金春秋|金庾信", t(k)): errs.append(f"卷{k}必须有新罗线")
    if "生母" not in t(2): errs.append("卷二收生母线")
    if not re.search(r"高延寿|高惠真", t(3) + t(4)): errs.append("卷三、卷四要用上降将高延寿/高惠真")
    m = re.search(r"^##\s*贯穿型对手[：:]\s*(\S+?)[｜|]", g, re.M)
    if not m: errs.append("缺“## 贯穿型对手：姓名｜身份”一行")
    else:
        foe = m.group(1)
        miss = [k for k in (5, 6, 7, 8) if foe not in t(k)]
        if miss: errs.append(f"贯穿型对手{foe}在卷{miss}未出现")
    for k in range(1, 8):
        for w in ("驾崩", "全书完", "大结局"):
            if any(w in l and not NEG.search(l) and not re.search(r"卷八|卷8|二十三年|第320章|全书", l.replace(w, "")) for l in strip_forbid(t(k)).splitlines()):
                errs.append(f"卷{k}不得出现“{w}”（只有卷八可以写）")
    errs += [f"出现禁用物件/词：{w}" for w in modern_lines(g)]
    return errs

def check_bible(b):
    errs = []
    if not b.lstrip().startswith("#"): errs.append("第一行必须是“# ……设定集 v2”标题")
    for w, why in [("团", "团制写成“三百人为团”"), ("子安", "表字子安"), ("李勣", "李勣赐字"), ("刘仁轨", "刘仁轨接水军"),
                   ("孝德", "倭国645后局面"), ("中大兄", "中大兄为皇太子"), ("靛蓝", "账本是自己订的、靛蓝布封皮"), ("炭条", "写字用炭条"),
                   ("九郎", "崔砚行九，熟人叫九郎"), ("薛礼", "薛仁贵名礼")]:
        if w == "团":
            if not re.search(r"三百人为一?团", b): errs.append(f"缺：{why}")
        elif w not in b: errs.append(f"缺：{why}")
    errs += [f"出现禁用物件/词：{w}" for w in modern_lines(b)]
    if len(b) < 5000: errs.append("设定集太短（应完整重写，不少于 5000 字）")
    return errs

def bible():
    if os.path.exists(N("novel/outline/bible.done")): return
    v1 = vol1_summaries()[-9000:]
    base = f"""你是番茄男频历史网文{cfg.BOOK}的总编。外部审计后，设定和总纲要按下面的《修正清单》统一重写。
【修正清单（必须全部落实）】\n{FIX()}
【定位】\n{rd('novel/00-定位.md')}
【旧设定集 v1】\n{rd('novel/01-设定集.md')}
【旧总纲 v2】\n{rd('novel/02-总纲.md')}
【卷一（第1–40章）已写正文的逐章摘要（已发生，不可推翻；其中老秦头第22章重伤未死）】\n{v1}
"""
    # 设定集 v2 = 模型写的《v2 修订》一节（优先）+ v1 原文。免费模型一次写不出 6000 字完整设定，改成只写修订节。
    if not os.path.exists(N("novel/outline/bible.setting.done")):
        v1 = rd("novel/01-设定集.md")
        p = base + """任务：写《设定集 v2 修订》一节，它会放在 v1 设定集的最前面，与 v1 冲突处以它为准。markdown，第一行“# 设定集 v2 修订（2026-12-07，优先于下文 v1）”。
逐小节写（每小节 150–400 字，合计 2000–4000 字）：
## 唐制：原文照抄“十人为火（火长）、五十人为队（队正）、百人为旅（旅帅）、三百人为团（校尉）”，折冲府八百至一千二百人
## 表字：子安，由李勣所赐（何时、为何）
## 张亮与水军：张亮贞观十九年领水军攻卑沙城，贞观二十年三月以谋反罪被诛；卷三起刘仁轨经陆兴汉举荐转任水军，白江口主帅是他
## 倭国：645年乙巳之变后，孝德天皇在难波，中大兄皇子为皇太子掌权，中臣镰足辅政；苏我入鹿、虾夷已死；卷七反派是虚构的苏我余党与西国豪族
## 太宗：卷四末因风疾回长安，此后不上前线；卷七难波受降由李勣持节代行；贞观二十三年五月驾崩
## 新罗线：金春秋、金庾信卷五到卷八既是盟友也是对手
## 贯穿型对手：新增一个虚构的长安朝中人物（姓名、官职、出身、动机、与陆兴汉的冲突点、卷五到卷八怎么斗、卷八怎么收）
## 生母线：卷二收尾，陆兴汉用军功和钱把生母从洛阳老宅接出安置，嫡兄陆承业的态度
## 降将线：高延寿、高惠真卷三卷四做向导、劝降、内应
## 物件与称呼：账本是陆兴汉自己用麻纸订的册子，靛蓝粗布封皮（蓝皮账本），写字用炭条，后用毛笔；崔砚行九，熟人当面叫九郎；薛仁贵名礼字仁贵；裴蘅，其父裴济叫她阿蘅
不要点名列举任何现代物件或禁用词。不要输出任何解释，只输出这一节。"""
        fb = ""
        for i in range(4):
            out = core.ask(p + fb, "plan", f"bible_setting_{i}")
            txt = out["text"].strip()
            txt = txt[txt.find("#"):] if "#" in txt else txt
            full = txt + "\n\n---\n\n" + v1.replace("# ", "# （v1）", 1)
            errs = check_bible(full) + (["输出被截断"] if out["finish"] == "MAX_TOKENS" else [])
            errs = [e for e in errs if "太短" not in e] + (["修订节太短（应 2000 字以上）"] if len(txt) < 1800 else [])
            errs += [f"修订节出现禁用物件/词：{w}" for w in modern_lines(txt)]
            if not re.search(r"三百人为一?团", txt): errs.append("修订节缺唐制原文“三百人为团”")
            if "贯穿型对手" not in txt: errs.append("修订节缺“## 贯穿型对手”小节")
            errs = sorted(set(errs))
            if not errs:
                wr("novel/01-设定集.md", full + "\n"); open(N("novel/outline/bible.setting.done"), "w").write("ok\n")
                save("datang 设定集 v2（修订节 + v1）"); log("设定集 v2 通过"); break
            log(f"设定集 v2 第{i+1}次不合格：{errs}")
            fb = "\n\n【上一稿不合格，必须改正下列问题；在上一稿基础上修改补全，输出完整的修订节】\n" + "\n".join(f"- {e}" for e in errs) + "\n【上一稿】\n" + txt[:8000]
        else:
            raise SystemExit("设定集 v2 四次不合格，停止")
    # 总纲 v3
    win = "\n".join(f"### 卷{CN_VOL[k-1]}《卷名》｜第{a}–{b}章｜{cfg.WINDOWS[k][0]} 至 {cfg.WINDOWS[k][1]}" for k, (a, b) in enumerate(cfg.VOLS, 1))
    p = base + f"""【新设定集 v2】\n{rd('novel/01-设定集.md')}
任务：输出《总纲 v3》markdown。第一行“# 总纲 v3：全书 320 章，每章 3000–3800 字”。
必须包含：
1. 一行“## 贯穿型对手：姓名｜身份”（与设定集 v2 的新增虚构对手一致）。
2. 八卷，每卷一个标题行，严格照下面格式与起止时间（卷名可沿用旧总纲）：
{win}
   每卷标题下写：本卷时间推进（按月）、本卷主线节拍（500–800字，按时间顺序）、本卷一次性事件、卷末状态（人在哪、什么官、谁死了、谁成了敌人）、本卷不能写的事（属于后卷的）。
3. 主线与暗线、节奏规则、续作尾巴（第320章）。
卷一按已写正文摘要概括。各卷首尾相接：后一卷的开头紧接前一卷卷末状态。不要输出任何解释。"""
    fb = ""; best = None
    for i in range(TRIES):
        out = core.ask(p + fb, "plan", f"bible_master_{i}")
        txt = out["text"].strip(); txt = txt[txt.find("#"):] if "#" in txt else txt
        errs = check_master(txt) + (["输出被截断"] if out["finish"] == "MAX_TOKENS" else [])
        if not errs:
            wr("novel/02-总纲.md", txt + "\n"); open(N("novel/outline/bible.done"), "w").write("ok\n")
            save("datang 总纲 v3（逐卷首尾相接）"); log("总纲 v3 通过"); return
        log(f"总纲 v3 第{i+1}次不合格：{errs}")
        if not hard_errs(errs) and (best is None or len(errs) < len(best[1])): best = (txt, errs)
        fb = "\n\n【上一稿不合格，必须改正下列问题；在上一稿基础上修改，输出完整总纲】\n" + "\n".join(f"- {e}" for e in errs[:20]) + "\n【上一稿】\n" + txt[:16000]
    if best:
        wr("novel/02-总纲.md", best[0] + "\n"); open(N("novel/outline/bible.done"), "w").write("ok\n")
        queue_review("总纲 v3", best[1]); save("datang 总纲 v3（放宽收下，问题进待复核）"); return
    raise SystemExit(f"总纲 v3 {TRIES} 次都有结构性错误，停止：{hard_errs(errs)[:5]}")

# ---------------- 2/3. 卷末状态卡 + 账本 ----------------
CARD_NEED = ["①", "②", "③", "④", "⑤", "⑥", "⑦"]

def norm_card(c):
    """模型有时把 end_card 写成对象/数组（按栏分键），这里统一展开成按 ①–⑦ 排列的文本；
    已带圈号的键/项原样保留，不带的按顺序补圈号。字符串原样返回。"""
    if isinstance(c, str): return c
    if isinstance(c, dict): items = list(c.items())
    elif isinstance(c, list): items = [(None, v) for v in c]
    else: return json.dumps(c, ensure_ascii=False) if c is not None else ""
    out = []
    for i, (key, v) in enumerate(items):
        body = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1)
        head = f"{key}：" if key else ""
        line = head + body
        if not any(line.lstrip().startswith(x) for x in CARD_NEED) and i < len(CARD_NEED): line = CARD_NEED[i] + line
        out.append(line)
    return "\n\n".join(out)

def end_card_and_facts(k, material):
    d = F.load()
    lo, hi = cfg.VOLS[k - 1]
    p = f"""你是{cfg.BOOK}的连续性编辑。卷{k}（第{lo}–{hi}章）{'已写完' if k == 1 else '的细纲已定稿'}。根据下面材料，写卷{k}结尾状态卡并更新事实账本。只输出一个 JSON 对象：
{{"end_card":"卷{k}结尾状态卡，1500–4000字，7栏，各栏以①②③④⑤⑥⑦开头：①第{hi}章结束时的时间（贞观X年X月）与位置 ②核心人物状态（官职、伤病、关系、谁在身边） ③兵力物资与数字账 ④活跃伏笔（≤10条） ⑤本卷结局摘要 ⑥更早各卷一句话 ⑦下一卷开局承诺与连贯风险",
 "dead":[{{"name":"本卷死去的有名有姓人物","chapter":章号,"when":"贞观X年X月","how":"怎么死的"}}],
 "cities":[{{"name":"本卷攻下或归附的城","chapter":章号,"when":"贞观X年X月"}}],
 "marriages":[{{"desc":"本卷的定亲/成婚，谁和谁","chapter":章号}}],
 "status":["截至卷{k}末，每条一句：主要人物的官职、所在、关系、敌我（15–30条）"]}}
没有的项给空数组。
【设定集】\n{rd('novel/01-设定集.md')[:9000]}
【截至卷{k-1}末的事实账本】\n{F.render(d, lo)}
【材料】\n{material}"""
    best = None; got = 0
    for i in range(TRIES):
        o = core.ask_json(p, "plan", f"endcard_v{k}_{i}", need=["end_card"], tries=1)
        if not o: log(f"卷{k}结尾卡第{i+1}次：JSON 解析失败"); continue
        got += 1
        card = norm_card(o.get("end_card"))
        miss = [c for c in CARD_NEED if c not in card]
        probs = ([f"只有{len(card)}字（要求1500字）"] if len(card) < 1500 else []) + ([f"缺栏{miss}"] if miss else [])
        if not probs: best = None; break
        log(f"卷{k}结尾卡第{i+1}次不合格：{len(card)}字，缺栏{miss}")
        # 最优稿：缺栏少者优先，其次字多者
        if best is None or (len(miss), -len(card)) < (len(best[3]), -len(best[1])): best = (o, card, probs, miss)
        p += f"\n（上一次结尾卡只有{len(card)}字或缺栏{miss}。end_card 必须是一个字符串，1500 字以上，七栏各以①②③④⑤⑥⑦开头，不要写成嵌套对象。）"
    else:
        # 4 次都没全过：收最优稿 + 记待复核队列，不卡死；一次合法 JSON 都没拿到才显性失败
        if not best: raise SystemExit(f"卷{k}结尾状态卡 {TRIES} 次都没拿到可解析的 JSON（{got} 次可解析），停止")
        o, card, probs, miss = best
        queue_review(f"卷{k}结尾状态卡", probs)
        core.commit(f"datang 卷{k}结尾状态卡放宽收下（问题进待复核）", ["novel/outline/review_queue.md"])
    wr(f"novel/outline/vol{k}.end.md", f"# 卷{k}结尾状态卡（第{hi}章末）\n\n" + card.strip() + "\n")
    names = {x["name"] for x in d["dead"]}
    for x in o.get("dead") or []:
        if isinstance(x, dict) and x.get("name") and x["name"] not in names and x["name"] != "陆兴汉":
            d["dead"].append({**x, "vol": k}); names.add(x["name"])
    for key in ("cities", "marriages"):
        d[key] = [x for x in d[key] if x.get("vol") != k] + [{**x, "vol": k} for x in (o.get(key) or []) if isinstance(x, dict)]
    d["status"][str(k)] = [s if isinstance(s, str) else json.dumps(s, ensure_ascii=False) for s in (o.get("status") or [])]
    F.save(d)

def seed():
    if os.path.exists(N("novel/outline/vol1.end.md")): return
    tail = "\n\n".join(rd(core.ch_path(n))[-2500:] for n in range(37, 41))
    mat = f"【卷一逐章摘要】\n{vol1_summaries()[-12000:]}\n【第37–40章正文结尾片段】\n{tail}"
    d = F.load()
    d["once"] = [x for x in d["once"] if x.get("vol") != 1] + [{"event": "安市城降", "vol": 1, "chapter": 30}]
    d["ranges"] = [x for x in d["ranges"] if x["vol"] != 1] + [{"vol": 1, "lo": 1, "hi": 40, "start": cfg.WINDOWS[1][0], "end": cfg.WINDOWS[1][1]}]
    F.save(d)
    end_card_and_facts(1, mat)
    save("datang 卷一结尾状态卡 + 事实账本初始化"); log("卷一结尾卡与账本就绪")

# ---------------- 骨架 ----------------
ROW = re.compile(r"^\s*第\s*(\d+)\s*章\s*[｜|](.*)$", re.M)

def parse_rows(out):
    rows = {}
    for m in ROW.finditer(out):
        f = [x.strip() for x in re.split(r"[｜|]", m.group(2))]
        if len(f) >= 6:
            rows[int(m.group(1))] = {"title": f[0], "time": f[1], "place": f[2], "who": f[3], "tag": f[4], "event": "｜".join(f[5:])}
    return rows

def prev_end_time(k):
    d = F.load()
    for x in d["ranges"]:
        if x["vol"] == k - 1: return F.parse_time(x["end"])
    return F.parse_time(cfg.WINDOWS[k - 1][1])

def check_skeleton(k, rows):
    lo, hi = cfg.VOLS[k - 1]; errs = []
    miss = [n for n in range(lo, hi + 1) if n not in rows]
    if miss: return [f"缺章：{miss[:15]}（必须第{lo}到第{hi}章每章一行，7栏用｜分隔）"]
    d = F.load()
    w0, w1 = F.parse_time(cfg.WINDOWS[k][0]), F.parse_time(cfg.WINDOWS[k][1])
    last = max(prev_end_time(k) or w0, w0)
    used_once = {x["event"] for x in d["once"] if x.get("vol", 0) < k}
    allowed = {e for e, vs in cfg.ONCE_EVENTS.items() if k in vs}
    seen = {}
    later = [p for kk in range(k + 1, 9) for p in cfg.LATER_PLACES.get(kk, [])]
    for n in range(lo, hi + 1):
        r = rows[n]; t = F.parse_time(r["time"])
        if not t: errs.append(f"第{n}章时间写法不对（应如“贞观二十年三月”）：{r['time']}"); continue
        if t < last: errs.append(f"第{n}章时间倒流：{r['time']} 早于前面的时间")
        if t < w0 or t > w1: errs.append(f"第{n}章时间{r['time']}超出本卷范围 {cfg.WINDOWS[k][0]}–{cfg.WINDOWS[k][1]}")
        last = max(last, t)
        for p in later:
            if p in r["place"]: errs.append(f"第{n}章地点“{r['place']}”属于后面的卷，本卷不能去")
        dead = F.dead_before(d, n, t)
        for who in re.split(r"[、，,/ ]", r["who"]):
            who = who.strip()
            if who and any(who == x or (len(x) >= 2 and x in who) for x in dead): errs.append(f"第{n}章出场人物{who}已死（见事实账本）")
        for tag in re.split(r"[、，,/ ]", r["tag"]):
            tag = tag.strip()
            if not tag or tag == "无": continue
            if tag not in cfg.ONCE_EVENTS: errs.append(f"第{n}章一次性事件标签“{tag}”不在清单里（不是一次性事件就写“无”）"); continue
            if tag in used_once: errs.append(f"第{n}章“{tag}”前面的卷已经发生过，不能再发生")
            elif tag not in allowed: errs.append(f"第{n}章“{tag}”只能在卷{cfg.ONCE_EVENTS[tag]}发生")
            elif tag in seen: errs.append(f"“{tag}”在第{seen[tag]}章和第{n}章重复发生")
            elif tag == "全书完" and n != cfg.LAST: errs.append("“全书完”只能在第320章")
            seen.setdefault(tag, n)
        txt = r["title"] + r["event"]
        if k != 8 and re.search(r"驾崩|崩于|成婚|大婚|拜堂|全书完|大结局", txt): errs.append(f"第{n}章出现只属于卷八的事：{txt[:30]}")
        if k != 4 and re.search(r"平壤.{0,4}(城破|陷落|攻破)|渊盖苏文.{0,4}(死|身亡|伏诛)", txt): errs.append(f"第{n}章：平壤城破/渊盖苏文之死只在卷四")
        if k != 6 and re.search(r"白江口?.{0,6}(大战|焚|烧)", txt): errs.append(f"第{n}章：白江口大战只在卷六")
        bad = [w for w in cfg.BANNED_TEXT if w in txt and w != "全书完"]
        if bad: errs.append(f"第{n}章出现禁用词{bad}")
    must = [e for e, vs in cfg.ONCE_EVENTS.items() if vs == [k] and e not in ("全书完",)]
    if k == 8: must.append("全书完")
    if k == 4 and "兄弟和解" not in used_once: must.append("兄弟和解")
    for e in must:
        if e not in seen: errs.append(f"本卷必须发生“{e}”，请在合适的章标上")
    return errs

def skeleton(k):
    p0 = rd(f"novel/outline/vol{k}.skeleton.md").strip()
    if p0 and not hard_errs(check_skeleton(k, parse_rows(p0))): return parse_rows(p0)
    lo, hi = cfg.VOLS[k - 1]
    allowed = [e for e, vs in cfg.ONCE_EVENTS.items() if k in vs]
    later = [f"卷{kk}：{'、'.join(cfg.LATER_PLACES[kk])}" for kk in range(k + 1, 9) if cfg.LATER_PLACES.get(kk)]
    p = f"""你是番茄男频历史网文{cfg.BOOK}的总编。请为卷{k}（第{lo}–{hi}章，共{hi-lo+1}章）写章节骨架。
【修正清单（必须遵守）】\n{FIX()}
【设定集 v2】\n{rd('novel/01-设定集.md')}
【总纲 v3】\n{rd('novel/02-总纲.md')}
【上一卷结尾状态卡（本卷第{lo}章紧接这里）】\n{rd(f'novel/outline/vol{k-1}.end.md')}
【事实账本（截至上一卷末）】\n{F.render(F.load(), lo)}
输出格式：每章一行，7栏，用全角竖线分隔，严格是：
第N章｜章名｜时间（如 贞观二十年三月）｜地点｜出场人物（顿号分隔，只写有名有姓的）｜一次性事件（从下面清单里选，没有就写“无”）｜本章发生的一件具体事（30–60字）
从第{lo}章到第{hi}章一章不缺，不要别的文字。
规则：
- 时间只能在 {cfg.WINDOWS[k][0]} 到 {cfg.WINDOWS[k][1]} 之间，逐章不倒流，起点不早于上一卷结尾。
- 本卷可用的一次性事件标签：{'、'.join(allowed)}。每个标签全卷只用一次；事实账本里“已发生”的事件绝不再写。
- 后面各卷的地方本卷不能去（只能听说）：{'；'.join(later) or '无'}。
- 已死人物不得出场。
- 卷首3章承接上一卷结尾；卷中两个小高潮；最后5章是卷末大战、升迁和新麻烦（钩向下一卷，但不提前写下一卷的事）。
- 每3章至少一个适合拍短剧的名场面；同一种爽法本卷最多用三次；不重复“被弹劾→算账打脸”。"""
    fb = ""; best = None
    def keep(rows):
        txt = "\n".join(f"第{n}章｜{r['title']}｜{r['time']}｜{r['place']}｜{r['who']}｜{r['tag']}｜{r['event']}" for n, r in sorted(rows.items()) if lo <= n <= hi)
        wr(f"novel/outline/vol{k}.skeleton.md", txt + "\n")
        return {n: r for n, r in rows.items() if lo <= n <= hi}
    for i in range(TRIES):
        out = core.ask(p + fb, "plan", f"skel_v{k}_{i}")
        rows = parse_rows(out["text"])
        errs = check_skeleton(k, rows) + (["输出被截断，请精简每行"] if out["finish"] == "MAX_TOKENS" else [])
        if not errs:
            r = keep(rows); save(f"datang 卷{k}骨架"); log(f"卷{k}骨架通过（第{i+1}次）"); return r
        log(f"卷{k}骨架第{i+1}次不合格（{len(errs)}条）：{errs[:8]}")
        if not hard_errs(errs) and (best is None or len(errs) < len(best[1])): best = (rows, errs)
        fb = "\n\n【上一次不合格，必须逐条改正】\n" + "\n".join(f"- {e}" for e in errs[:25])
    if best:
        r = keep(best[0]); queue_review(f"卷{k}骨架", best[1]); save(f"datang 卷{k}骨架（放宽收下）"); return r
    raise SystemExit(f"卷{k}骨架 {TRIES} 次都缺章/截断，停止：{hard_errs(errs)[:5]}")

# ---------------- 细纲 ----------------
FIELDS = ["时间", "地点", "出场人物", "史料锚点", "核心事件", "章尾钩子"]

def check_details(k, out, s, e, rows):
    errs = []; d = F.load()
    later = [p for kk in range(k + 1, 9) for p in cfg.LATER_PLACES.get(kk, [])]
    for n in range(s, e + 1):
        m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", out, re.S | re.M)
        if not m: errs.append(f"缺第{n}章（每章以“### 第 {n} 章：章名”开头）"); continue
        blk = m.group(0)
        miss = [f for f in FIELDS if not re.search(rf"^\s*[-*]?\s*{f}[：:]", blk, re.M)]
        if miss: errs.append(f"第{n}章缺字段{miss}")
        tm = re.search(r"^\s*[-*]?\s*时间[：:]\s*(.+)$", blk, re.M)
        if tm and F.parse_time(tm.group(1)) != F.parse_time(rows[n]["time"]): errs.append(f"第{n}章时间必须与骨架一致：{rows[n]['time']}")
        wm = re.search(r"^\s*[-*]?\s*出场人物[：:]\s*(.+)$", blk, re.M)
        dead = F.dead_before(d, n, F.parse_time(rows[n]["time"]))
        if wm:
            for x in dead:
                if x in wm.group(1): errs.append(f"第{n}章出场人物里有已死的{x}")
        pm = re.search(r"^\s*[-*]?\s*地点[：:]\s*(.+)$", blk, re.M)
        if pm:
            for p in later:
                if p in pm.group(1): errs.append(f"第{n}章地点{p}属于后卷")
        bad = [w for w in cfg.BANNED_TEXT if w in blk and w != "全书完"] + [w for w in ("驾崩", "成婚", "大婚", "全书完", "大结局") if k != 8 and w in blk]
        if bad: errs.append(f"第{n}章出现禁用内容{bad}")
    return errs

def details(k, rows):
    lo, hi = cfg.VOLS[k - 1]
    have = rd(f"novel/outline/vol{k}.md")
    skel = rd(f"novel/outline/vol{k}.skeleton.md")
    ex = core.outline_of(21) or ""
    for s in range(lo, hi + 1, 10):
        e = min(s + 9, hi)
        if all(re.search(rf"^### 第 ?{n} ?章[：:]", have, re.M) for n in range(s, e + 1)): continue
        prev = have[-6000:] or rd(f"novel/outline/vol{k-1}.end.md")
        p = f"""你是番茄男频历史网文{cfg.BOOK}的主笔，按已定稿的卷{k}骨架，为第{s}–{e}章写细纲。
【修正清单（必须遵守）】\n{FIX()}
【设定集 v2】\n{rd('novel/01-设定集.md')}
【事实账本（截至上一卷末）】\n{F.render(F.load(), lo)}
【上一卷结尾状态卡】\n{rd(f'novel/outline/vol{k-1}.end.md')[:5000]}
【卷{k}骨架（已定稿，时间、地点、人物、事件严格照它）】\n{skel}
【紧接其前的细纲】\n{prev}
【格式示例】\n{ex}
每章以“### 第 N 章：章名”开头，下面逐行写（每行“- 字段：内容”）：时间（与骨架一致）、地点、出场人物、史料锚点（人名或地名关键词，顿号分隔）、核心事件、目标情绪、主角目标/关键选择、章首钩子、爽点及其打断点（延迟/不给/代价三选一）、转折、生活细节（一个真实的唐代生活小细节，不灵异）、配角自主议题、分场（2–4场）、章尾钩子。
陆兴汉有私心和小算计、会算错，不是最优解机器。已死人物不得出场；不得写骨架以外、属于后面卷的事。
只输出第{s}–{e}章的细纲，不要其他说明。"""
        fb = ""; best = None
        for i in range(TRIES):
            out = core.ask(p + fb, "plan", f"detail_v{k}_{s}_{i}")
            errs = check_details(k, out["text"], s, e, rows) + (["输出被截断"] if out["finish"] == "MAX_TOKENS" else [])
            if not errs: break
            log(f"卷{k}第{s}–{e}章细纲第{i+1}次不合格：{errs[:8]}")
            # 只有缺整章才不能收（缺章没法写正文）；缺字段/截断/个别违规可放宽收下，进待复核
            if not [x for x in errs if x.startswith("缺第")] and (best is None or len(errs) < len(best[1])): best = (out, errs)
            fb = "\n\n【上一次不合格，必须改正】\n" + "\n".join(f"- {x}" for x in errs[:20])
        else:
            if not best: raise SystemExit(f"卷{k}第{s}–{e}章细纲 {TRIES} 次都缺章/缺字段，停止：{hard_errs(errs)[:5]}")
            out = best[0]; queue_review(f"卷{k}第{s}–{e}章细纲", best[1])
        t = out["text"]; t = t[re.search(rf"^### 第 ?{s} ?章", t, re.M).start():].strip()
        t = re.split(rf"^### 第 ?{e + 1} ?章", t, flags=re.M)[0].strip()
        have = (have.rstrip() + "\n\n" + t + "\n").lstrip()
        wr(f"novel/outline/vol{k}.md", have); save(f"datang 卷{k}细纲 第{s}–{e}章")

def plan_vol(k):
    lo, hi = cfg.VOLS[k - 1]
    log(f"===== 卷{k} 细纲开始")
    rows = skeleton(k)
    details(k, rows)
    d = F.load()
    d["once"] = [x for x in d["once"] if x.get("vol") != k]
    for n, r in sorted(rows.items()):
        for tag in re.split(r"[、，,/ ]", r["tag"]):
            if tag.strip() in cfg.ONCE_EVENTS: d["once"].append({"event": tag.strip(), "vol": k, "chapter": n})
    d["ranges"] = [x for x in d["ranges"] if x["vol"] != k] + [{"vol": k, "lo": lo, "hi": hi, "start": rows[lo]["time"], "end": rows[hi]["time"]}]
    F.save(d)
    wr(f"novel/outline/vol{k}.start.md", rd(f"novel/outline/vol{k-1}.end.md"))
    mat = f"【卷{k}骨架】\n{rd(f'novel/outline/vol{k}.skeleton.md')}\n【卷{k}最后10章细纲】\n" + "\n\n".join(filter(None, (core.outline_of(n) for n in range(hi - 9, hi + 1))))
    end_card_and_facts(k, mat)
    open(N(f"novel/outline/vol{k}.done"), "w").write("ok\n")
    save(f"datang 卷{k}细纲定稿"); log(f"===== 卷{k} 细纲定稿")
    core.summary(f"- 卷{k} 细纲定稿（第{lo}–{hi}章）")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=int, default=300); ap.add_argument("--only", type=int, default=0)
    a = ap.parse_args()
    core.LOG[0] = N("work/logs/plan.log")
    os.environ["DATANG_DEADLINE"] = str(time.time() + a.minutes * 60)
    t0 = time.time()
    if core.stopped(): log("STOP，退出"); return
    if not os.path.exists(N(f"{cfg.STATE}/fix1.done")): log("第1–40章清理未完成，先不做细纲"); return
    bible(); seed()
    for k in range(2, 9):
        if a.only and k != a.only: continue
        if core.outline_done(k): continue
        if core.stopped(): log("STOP"); return
        if time.time() - t0 > a.minutes * 60 * 0.85: log("时间快到，交给下一轮"); return
        plan_vol(k)
    log("细纲全部就绪")

if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            log(f"细纲停止：{e.code}"); core.summary(f"- 细纲停止：{e.code}")
            wr(f"{cfg.STATE}/plan.failed", f"{time.time()}\n{e.code}\n")
            try: core.commit("datang 细纲本轮失败标记", [f"{cfg.STATE}/plan.failed", "work/logs/plan.log"])
            except Exception: pass
        raise
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用，交给下一轮：{e}")
        core.summary(f"- 细纲：模型不可用，本轮停在这里（{e}）")
        sys.exit(3)
