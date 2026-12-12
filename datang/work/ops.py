#!/usr/bin/env python3
"""《大唐》写作/修稿共用操作：上下文拼装、续写缺失场景、压缩、整章修改、追踪摘要、叙述替换。在 datang/ 下运行。
所有模型输出都过 core.gate（输出门）；字数一律取 cfg.TARGET / cfg.HARD。"""
import os, re, sys, json, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, facts as F
from core import rd, wr, log, N
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "originality")); import prompt_hook as OH

def opening_rules(n):
    """第1–3章黄金三章规则（work/prompts/opening_rules.md，2026-12-08）；其余章返回空串。"""
    return rd("work/prompts/opening_rules.md").strip() if n <= 3 else ""

def orig_rules(n):
    """2026-12-08 原创性审查：修稿/补写提示词都带上禁区；第 n 章若在原创性待修队列，再带上必须换写法的句子。"""
    return (OH.block("datang") + "\n" + OH.chapter_note("datang", n)).strip()

def now():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")

def rules():
    return rd("novel/05-反AI味手册.md")

def fixes():
    return rd("work/prompts/fixes.md")

HARD_RULES = f"""硬性要求（违反任何一条整章作废）：
- 第一行写章头，之后直接正文。不要任何说明、小标题、分割线、列表符号、星号、英文、写作思路或自检文字。
- 正文{cfg.TARGET[0]}–{cfg.TARGET[1]}字。对话用全角引号“”，人物说出口的每句话（包括开篇第一句喊话）都要用“”括起，一人一句台词单独成段；旁白不用破折号。
- 分段按番茄长篇手机排版（research/番茄排版规范.md）：基本一句一段，叙事段一般不超过50字、最长不超过100字，几个很短的句子可以两三句并一段，段长错落；台词单独成段，换人换段，“某某说”和他的台词同段；爽点、反转、悬念句单独成段；只在句号/问号/叹号处分段，不在逗号处断行；不要为了分段把句子写成三五字的碎句，句子本身照常长短交错。不用markdown，不写元信息。
- 不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、不是A而是B、才刚刚开始。
- 陆兴汉是魂穿，没带任何现代物件。他的账本是自己用麻纸订的册子，封皮包一块靛蓝粗布（兵们叫“蓝皮账本”），写字用自己削的炭条，后来用毛笔。唐人算账用算筹，不用算盘。
- 禁止出现：{'、'.join(w for w in cfg.BANNED_TEXT if w != '全书完')}；不写灵异、发光、变字、怪虫、析出油脂的木牌之类。怪异细节每3–5章最多一个，只能是真实可信的唐代生活小细节，一句带过。
- 称呼：叙述里写“崔砚”“薛仁贵”，熟人当面叫崔砚“九郎”；长官对白可叫“薛礼”。只用古称，不用任何现代蔑称。敌人是权臣、军阀、豪族，不是民族。
- 单一主角第三人称限知，视角跟着陆兴汉；非主角视角全章最多一场，且绝不用它收尾；不写年份数字。
- 章末落在具体事件或冲突的未完成动作、或一条刚到的新信息上；禁用套路收尾：“他不知道的是”“殊不知”“一场风暴正在酝酿”“山雨欲来”“暗流涌动”“然而……”式悬念、“这只是开始”式总结升华。
- 同一句话不许在章内重复出现（尤其章末几段）。"""

# 2026-12-08 总编指导（两书通用 + 大唐）写作硬要求，只放进初稿提示词
GUIDE_RULES = """【总编硬要求】
- 每章至少一个小兑现（算对一笔账、建议被采纳、当众打脸、升一级），每3–5章一个中高潮。
- 写清本章时间锚点（贞观X年X月、哪一天的什么时辰）；账本里已死或已离场的人不得以在场身份出现。
- 解释设定每次不超过3句，一律用冲突和对话带出。本章约束卡里“不得提前”的事件一律不写。
- 每章至少一个具体数字（粮、里程、人数、日期）推动陆兴汉的决策，这就是他本事的可见形式；数字与【数字账】一致。
- 写到技术，写明唐代材料怎么做、限制在哪、代价是什么，不出现超时代成品。
- 对手（郑景隆、渊盖苏文等）出手动机合理，每个回合至少拿到一次小胜，不降智。
- 涉外写的是政权和权臣间的战争：不屠城、不辱族、不影射现代国家；真实历史人物不丑化、不歪曲。
- 每章至少两场带交锋的对话，避免整章独白和流水账。"""

def constraint_card(n, ending):
    """写前约束卡：必须发生 / 不得提前 / 时间锚点 / 停笔点 / 钩子类型。写后由 track 逐条核对。"""
    ol = core.outline_of(n) or ""
    g = lambda f: (re.search(rf"^\s*[-*]?\s*{f}[：:]\s*(.+)$", ol, re.M) or [None, ""])[1].strip()
    nxt = core.outline_of(n + 1) or ""
    nxt_ev = (re.search(r"核心事件[：:]\s*(.+)", nxt) or [None, ""])[1].strip()
    k = core.vol_of(n)
    later = "、".join(p for kk in range(k + 1, 9) for p in cfg.LATER_PLACES.get(kk, []))
    return (f"- 必须发生：{g('核心事件') or '按细纲'}\n- 不得提前：下一章的事（{nxt_ev[:60] or '见下一章细纲'}）；后面各卷的地点（{later or '无'}）只能听说\n"
            f"- 时间锚点：{g('时间') or '按细纲'}\n- 停笔点（细纲章尾钩子，内容照它）：{g('章尾钩子') or '按细纲'}\n- 结尾方式（写法照它；与前两章不同型）：{ending}")

def pick_ending(n):
    import shape, ledger
    used = [e.split("：")[0] for e in ledger.recent_endings(n, 2)]
    opts = [e for e in shape.ENDINGS if e.split("：")[0] not in used]
    return opts[n % len(opts)]

def shiliao(ol):
    m = re.search(r"史料锚点[：:]\s*([^\n]+)", ol or "")
    if not m: return ""
    pri = lambda f: (0 if "资治通鉴" in f else 1 if "唐书" in f else 2, f)
    files = sorted(glob.glob(N("史料/text/*.txt")), key=pri)
    keys = [k.strip() for k in re.split(r"[、，, ]", m.group(1)) if k.strip()][:5]
    out, seen = [], set()
    for k in keys:
        got = 0
        for f in files:
            t = open(f, encoding="utf-8").read()
            for mm in re.finditer(re.escape(k), t):
                a = max(0, mm.start() - 120) // 200
                if (f, a) in seen: continue
                seen.add((f, a))
                out.append(f"〔{os.path.basename(f)[:-4]}·{k}〕" + t[max(0, mm.start() - 120): mm.end() + 260].replace("\n", ""))
                got += 1
                if got >= 2: break
            if got >= 2: break
    return "\n".join(out)[:3000]

# ---------------- 每章状态（每章一个文件，只有写这一章的 job 会碰它） ----------------
def ch_state_path(n): return f"{cfg.STATE}/ch/{n:03d}.json"

def ch_state(n):
    try: return json.loads(rd(ch_state_path(n)) or "{}")
    except Exception: return {}

def save_ch_state(n, d):
    wr(ch_state_path(n), json.dumps(d, ensure_ascii=False, indent=1) + "\n")

def recent_summaries(n, k=5):
    out = []
    for m in range(max(1, n - k), n):
        s = ch_state(m).get("summary")
        if s: out.append(f"第{m}章：{s}")
        elif core.outline_of(m): out.append(f"第{m}章（未写出，按细纲）：{core.outline_of(m)[:300]}")
    return "\n".join(out) or "（无）"

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "continuity")); import cards as CD   # 2026-12-09 交接卡/人物状态卡/官职兵力账

def cards(n, ol=None):
    """【上一章交接】+【出场人物状态】+【官职兵力账】（continuity/cards.py，只读台账，失败返回空串）。"""
    return CD.block("datang", n, core.outline_of(n) if ol is None else ol)

def prev_tail(n, size=1500):
    t = rd(core.ch_path(n - 1))
    if t: return core.body_of(t)[-size:]
    ol = core.outline_of(n - 1)
    return ("（上一章尚未写出，这是上一章细纲，按它衔接）\n" + ol) if ol else "（无）"

# ---------------- 叙述/对白拆分 ----------------
QUOTE = re.compile(r"“[^”\n]*”")

def narration_sub(text, pairs):
    """只在引号外（叙述）替换。pairs: [(旧, 新)]，按顺序。"""
    out, pos = [], 0
    for m in QUOTE.finditer(text):
        seg = text[pos:m.start()]
        for a, b in pairs: seg = seg.replace(a, b)
        out.append(seg); out.append(m.group(0)); pos = m.end()
    seg = text[pos:]
    for a, b in pairs: seg = seg.replace(a, b)
    out.append(seg)
    return "".join(out)

def narration_first_person(text):
    return QUOTE.sub("", core.body_of(text)).replace("苏我", "").count("我")

# ---------------- 模型操作 ----------------
def clean_piece(raw):
    """补写段落的门：不许章头、元文字、英文、禁用词。返回干净文本或 None。"""
    s = re.sub(r"```.*?```", "", (raw or "").replace("\r", ""), flags=re.S).strip()
    s = re.sub(r"^#.*\n", "", s).strip()
    if not s or re.search(r"^#\s*第", s, re.M): return None
    if core.META.search(s) or core.ENGLISH.search(s): return None
    if any(w in s for w in cfg.BANNED_TEXT): return None
    return s.replace('"', "")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")); import beat_extend as BX   # 2026-12-09 短章 beat 扩写

def extend(n, text, title, ol, tag, rounds=2):
    """字数不足：先走 beat 扩写（列 4–6 个节拍，只补薄/缺的拍，插在锚点段后，不整章重写）；
    节拍表失败或仍不够，再用旧法（模型写一段缺失场景，插在倒数第 3 段之前），保住章尾钩子。"""
    c0 = core.count_chars(text)
    if c0 < cfg.TARGET[0]:
        try:
            t2 = BX.expand(text, ol, cfg.TARGET[0] + 250 - c0,
                           lambda p, tg: core.ask_json(p, "track", f"{tag}_{tg}", need=["beats"]),
                           lambda p, tg: core.ask(p, "draft", f"{tag}_{tg}")["text"],
                           clean_piece, core.count_chars, n=n, title=title, rules=HARD_RULES + "\n" + OH.block("datang"),
                           cards=cards(n, ol), log=log, cap=cfg.TARGET[1] + 200)
            if t2: log(f"第{n}章 beat 扩写 {c0}→{core.count_chars(t2)}字"); text = t2
        except core.llm.LLMUnavailable: raise
        except Exception as e: log(f"第{n}章 beat 扩写异常：{type(e).__name__} {e}")
    for r in range(rounds):
        c = core.count_chars(text)
        if c >= cfg.TARGET[0]: break
        need = cfg.TARGET[0] + 250 - c
        paras = [p for p in text.split("\n") if p.strip()]
        cut = max(2, len(paras) - 3)
        before, after = "\n".join(paras[:cut]), "\n".join(paras[cut:])
        p = f"""你是{cfg.BOOK}的主笔。第{n}章《{title}》现稿只有{c}字，比要求少约{need}字。
请对照本章细纲，找出细纲里写到但现稿没写或写得太薄的场景，补写成完整场景（约{need}到{need + 300}字）：具体动作、物件、对白往来，不灌水、不重复已有内容、不总结。
补写的文字会插在【插入点之前】和【插入点之后】两段之间，必须前后都接得上，不能改变已有情节和章尾。
只输出要插入的正文段落本身，不要章头、不要任何说明。
{HARD_RULES}
{OH.block("datang")}
【本章细纲】\n{ol or '（缺，按现稿已有情节补细节场景）'}
【现稿前半（插入点之前，截取）】\n{before[-3500:]}
【插入点之后（章尾，不要改）】\n{after}"""
        res = core.ask(p, "draft", f"{tag}_ext{r}")
        piece = clean_piece(res["text"])
        if res["finish"] == "MAX_TOKENS" or not piece or len(piece) < 200:
            log(f"第{n}章 续写第{r+1}轮不合格，丢弃"); continue
        if c + core.count_chars(piece) > cfg.TARGET[1] + 200:
            log(f"第{n}章 续写段{core.count_chars(piece)}字，补完会超上限，丢弃"); continue
        text = before + "\n\n" + piece + "\n\n" + after + "\n"
        log(f"第{n}章 续写缺失场景 {c}→{core.count_chars(text)}字")
    return text

def compress(n, text, title, tag, rounds=2):
    for r in range(rounds):
        c = core.count_chars(text)
        if c <= cfg.TARGET[1]: break
        p = f"""下面是{cfg.BOOK}第{n}章，现有{c}字，超过上限。压缩到{cfg.TARGET[0] + 300}–{cfg.TARGET[1] - 100}字：删过场、重复的心理活动和重复描写，保留全部情节节点、关键对白和章尾钩子，不新增内容。
输出压缩后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明。
{HARD_RULES}
【原稿】\n{text}"""
        res = core.ask(p, "fix" if r % 2 == 0 else "plan", f"{tag}_cmp{r}")   # Gemma 压不准时换 Flash
        t2, why = core.gate(res["text"], n, res["finish"])
        if not t2: log(f"第{n}章 压缩稿被输出门拦下：{why}"); continue
        c2 = core.count_chars(t2)
        if c2 < c and c2 >= cfg.HARD[0]:
            text = t2; log(f"第{n}章 压缩 {c}→{c2}字")
        else:
            log(f"第{n}章 压缩稿字数{c2}不可用")
    return text

DEAI_GUIDE = open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools", "deai_guide.md"), encoding="utf-8").read().strip()   # 2026-12-08 去味通顺改稿总则（两书共用）

def edit_full(n, text, title, instructions, tag, ol="", min_ratio=0.85, tries=2):
    """整章按指令修改（只改相关段落）。输出过门且字数不缩水太多才收。返回新稿或 None。"""
    c = core.count_chars(text)
    p = f"""下面是{cfg.BOOK}第{n}章《{title}》。按【修改指令】改稿：只改指令涉及的句子和段落，其余原样保留，剧情走向、人物、章尾钩子不变。
输出修改后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明、不要列出改了什么。
{HARD_RULES}
{DEAI_GUIDE}
{orig_rules(n)}
{opening_rules(n)}
{cards(n, ol)}
【修改指令】\n{instructions}
{('【本章细纲】' + chr(10) + ol) if ol else ''}
【原稿（约{c}字）】\n{text}"""
    for i in range(tries):
        res = core.ask(p, "fix", f"{tag}_edit{i}")
        t2, why = core.gate(res["text"], n, res["finish"])
        if not t2: log(f"第{n}章 修改稿被输出门拦下：{why}"); continue
        c2 = core.count_chars(t2)
        if c2 < c * min_ratio: log(f"第{n}章 修改稿缩水 {c}→{c2}，不收"); continue
        return t2
    return None

def track(n, text, tag, card=""):
    """本章摘要、事实、活账本增量与约束卡核对（只写进本章自己的状态文件；余额由 ledger.py 脚本累加）。"""
    import ledger, shape
    names = shape.names_of(core.outline_of(n))
    led = ledger.render(n, names)
    p = f"""你是{cfg.BOOK}的连续性编辑。根据第{n}章正文，只输出一个 JSON 对象：
{{"summary":"本章摘要120–200字：事件、出场人物、地点、时间（贞观X年X月，如能判断）、最后一幕状态",
 "time":"本章所处时间，贞观X年X月；判断不了写空串",
 "place":"本章主要地点",
 "dead":["本章死去的有名有姓人物"],
 "facts":["本章新确立、后文必须遵守的事实，每条一句，3–8条"],
 "hooks_new":[{{"desc":"本章新埋的伏笔，一句","plan":"计划回收（第N章或卷X）"}}],
 "hooks_touch":["本章提到但未回收的伏笔编号，如 F12-1"],
 "hooks_close":["本章回收的伏笔编号"],
 "people":[{{"name":"本章出场的有名有姓人物","place":"章末所在","post":"官职/身份（有变化写新的）","goal":"当前目标","state":"伤病、关系、敌我等一句"}}],
 "numbers":[{{"item":"数字账项目名（与下面账本同名）","delta":本章增减（数字，减为负）,"init":"账本里没有的新项目才填当前值，否则 null","unit":"单位"}}],
 "ending":"本章实际的结尾方式，只写名称（未完成动作/新信息落地/期限压身/对手出招/两难抉择/意外来人/命令下达/伤情或险情突发/赌约承诺立下/反转台词/其他）",
 "check":{{"must":本章是否写到了约束卡“必须发生”(true/false),"forbid_hit":是否写了约束卡“不得提前”的事(true/false),"time":时间锚点是否一致(true/false),"ending":结尾是否按约束卡的结尾方式且不是套路悬念(true/false),"why":"不满足时说明哪条、原句"}}}}
没有的项给空数组。数字只报本章的增量，不要自己算余额。
【写前约束卡】\n{card or '（无）'}
【活账本（截至上一章）】\n{led or '（空）'}
【第{n}章正文】\n{text}"""
    o = core.ask_json(p, "track", f"{tag}_trk", need=["summary"])
    if not o: return {"summary": "", "track_failed": True}
    return {k: o.get(k) for k in ("summary", "time", "place", "dead", "facts", "hooks_new", "hooks_touch", "hooks_close", "people", "numbers", "ending", "check")}

# ---------------- 收稿质检修稿（fix1 / write / review 共用；正文不放宽） ----------------
FIX_RULE = f"""逐段小修，只动有问题的词句，语气、情节、对白内容不变：
- 删去或换掉这些套话：{'、'.join(core.STYLE_BANNED)}；少用修饰虚词（一丝、几分、一阵、隐隐、仿佛、似乎、微微、缓缓、淡淡、轻轻、默默、渐渐、骤然、凝视、不由得），能删就删，要么换成具体动作或物件。
- 叙述里不用破折号，改成逗号或句号；不写“不是A，而是B”，直接写B；不写“他知道/意识到……是……”这类心理总结句，改成动作或台词。
- 现代物件、现代用语换成唐代说法：圆珠笔/铅笔→他自己削的炭条；“鸿运婚庆”或任何现代印刷品→删掉，账本是他自己用麻纸订的册子、封皮包一块靛蓝粗布（蓝皮账本）；算盘→算筹；风油精→薄荷膏或醋；幺鸡牌/麻将→樗蒲或双陆；腻子粉→石灰泥或桐油灰；玻璃瓶/玻璃→粗陶瓶或琉璃；酒精→烈酒；几秒钟/几分钟→几息/一盏茶工夫；公里→里；公斤→斤；厘米→寸；老板→掌柜；靠谱→稳当；电脑→删去；任何“半截笔/笔盖/公司笔/那支笔”指的都是现代笔，一律改成他自己削的炭条或毛笔；作战靴→厚底皮靴；“物流公司/冷链公司”这类实物来历删掉（前世做物流的记忆可以留，但手里不能有现代东西）；口癖“家人们”→删掉或换“弟兄们”；会析出油脂、发光、自己变字的东西→换成真实可信的唐代生活小细节，一句带过。
- 叙述用第三人称（陆兴汉/他），对白里的“我”不改。"""

def target_paras(t, hz=None):
    words = list(core.STYLE_BANNED) + list(cfg.MODERN_HARD) + ["而是", "知道", "意识到"]
    if hz and int(hz.get("index") or 0) < cfg.MIN_INDEX:
        words += ["一丝", "几分", "一阵", "隐隐", "仿佛", "似乎", "微微", "缓缓", "淡淡", "轻轻", "默默", "渐渐", "骤然", "凝视", "不由得", "如同", "宛如", "带着"]
        words += [b.get("snippet", "") for b in hz.get("breakdown", []) if b.get("snippet")]
    paras = t.split("\n"); out = []
    for i, x in enumerate(paras):
        if i == 0 or not x.strip(): continue
        nar = QUOTE.sub("", x)
        if any(w and w in x for w in words) or "——" in nar or re.search(cfg.MODERN_RE, x) or nar.replace("苏我", "").count("我") >= 2: out.append(i)
    return out

def para_fix(n, t, idxs, rule, tag):
    """逐段 JSON 修改：只改 idxs 里的段落。返回 (新文本, 改了几段)。"""
    paras = t.split("\n"); changed = 0
    for s in range(0, len(idxs), 12):
        chunk = idxs[s:s + 12]
        q = {str(i): paras[i] for i in chunk}
        must = {}
        for i in chunk:
            hit = [w for w in list(core.STYLE_BANNED) + list(cfg.MODERN_HARD) if w in paras[i]] + re.findall(cfg.MODERN_RE, paras[i])
            if "——" in QUOTE.sub("", paras[i]): hit.append("叙述里的破折号")
            if hit: must[str(i)] = hit
        p = f"""你在给历史网文{cfg.BOOK}第{n}章做小修。下面是若干段落（JSON，键是段号）。
{rule}
【逐段必须去掉的词（对白里也要去掉，换成别的说法）】{json.dumps(must, ensure_ascii=False) if must else '（无，按上面规则去修饰虚词）'}
每段只改必须改的词句，长度变化不超过40字；不需要改的段原样返回。对白用全角引号“”，不加解释。
只输出同样键的一个 JSON 对象。
【本章上下文（只供理解，不要改）】\n{core.body_of(t)[:1500]}
【要处理的段落】\n{json.dumps(q, ensure_ascii=False)}"""
        o = core.ask_json(p, "fix", f"{tag}_{s}")
        if not isinstance(o, dict): log(f"第{n}章 逐段修改 JSON 失败（{tag}）"); continue
        for k, v in o.items():
            if not str(k).isdigit(): continue
            i = int(k)
            if i in chunk and isinstance(v, str) and v.strip() and v != paras[i] and abs(len(v) - len(paras[i])) <= 80 \
               and not core.ENGLISH.search(v) and not core.META.search(v):
                paras[i] = v.strip(); changed += 1
    return "\n".join(paras), changed

def _rank(q):  # q = (ok, probs, idx, hz)
    # 2026-12-08：字数进了硬区间的稿优先（以前按问题条数比，续写补足字数但多带一个禁用词的稿会被丢掉，白修三轮）
    return (q[0], not any(str(p).startswith("字数") for p in q[1]), -len(q[1]), q[2])

def qc_repair(n, text, title, tag, ol="", rounds=3, min_chars=None):
    """质检不过就修：逐段小修 → 必要时整章按问题单改 → 字数调整。最多 rounds 轮，择优。返回 (text, ok, probs, idx, did)。
    min_chars：额外字数下限（fix1 要求 ≥3000）。"""
    def q_of(t):
        q = core.qc(t, n)
        if min_chars and core.count_chars(t) < min_chars and q[0]: q = (False, q[1] + [f"字数{core.count_chars(t)}<{min_chars}"], q[2], q[3])
        elif min_chars and core.count_chars(t) < min_chars: q[1].append(f"字数{core.count_chars(t)}<{min_chars}")
        return q
    best_t, best_q = text, q_of(text); did = []
    for r in range(rounds):
        if best_q[0]: break
        log(f"第{n}章 质检第{r+1}轮未过：{best_q[1]}")
        t = best_t
        # 0 确定性修整（2026-12-08）：删重复整句、合并碎段/切超长段，不调模型
        import shape
        t0 = shape.tidy(t)
        if t0 != t: t = t0; did.append("合并碎段/去重句")
        # 1 逐段小修（禁用词、现代物、破折号、修饰虚词、人称）
        idxs = target_paras(t, best_q[3])
        if idxs:
            t, c = para_fix(n, t, idxs, FIX_RULE, f"{tag}_p{r}")
            if c: did.append(f"逐段修{c}段")
        # 1b 对白整章没引号：逐段只加“”，不改字
        if any(("缺少全角引号" in p or p.startswith("对白：")) for p in q_of(t)[1]):
            allp = [i for i, x in enumerate(t.split("\n")) if i > 0 and x.strip()]
            t, c = para_fix(n, t, allp, "这一章人物说出口的话都漏了引号。只做一件事：把每段里人物说出口的话用全角引号“”括起来（整段都是一句话的也要括）；叙述、动作、心理活动不加引号；一个字都不要改、不要增删。", f"{tag}_qt{r}")
            if c: did.append(f"补对白引号{c}段")
        # 2 叙述第一人称 / 去味指数仍低 / 输出门问题 → 整章按问题单改
        q = q_of(t)
        heavy = [p for p in q[1] if p.startswith(("叙述第一人称", "去味指数", "输出门", "结尾", "重复"))]
        if heavy:
            hits = "、".join(sorted({b.get("snippet", "") for b in q[3].get("breakdown", []) if b.get("snippet")}))[:600]
            ins = "修掉下列质检问题，不动剧情：\n- " + "\n- ".join(q[1]) + (f"\n- 去味体检点名的 AI 腔片段：{hits}" if hits else "") + \
                  "\n- 叙述（引号外）一律第三人称，指陆兴汉的“我”改成“陆兴汉/他”。" + \
                  ("\n- 本章人物说出口的话没有加引号：把每一句对白用全角“”括起来（独立成行的话也要加），叙述和心理不加引号，其余文字原样保留，不要改写剧情。" if any(("缺少全角引号" in p or p.startswith("对白：")) for p in q[1]) else "") + "\n" + FIX_RULE
            t2 = edit_full(n, t, title, ins, f"{tag}_e{r}", ol, min_ratio=0.9, tries=1)
            if t2 and _rank(q_of(t2)) > _rank(q): t = t2; did.append("整章按问题单改")
        # 3 字数
        lo = max(min_chars or 0, cfg.HARD[0])
        if core.count_chars(t) < lo:
            c0 = core.count_chars(t); t = extend(n, t, title, ol, f"{tag}_x{r}", rounds=2)
            if core.count_chars(t) != c0: did.append(f"续写缺失场景{c0}→{core.count_chars(t)}")
        if core.count_chars(t) > cfg.HARD[1]:
            c0 = core.count_chars(t); t = compress(n, t, title, f"{tag}_c{r}", rounds=2)
            if core.count_chars(t) != c0: did.append(f"压缩{c0}→{core.count_chars(t)}")
        q = q_of(t)
        if _rank(q) > _rank(best_q): best_t, best_q = t, q
    return best_t, best_q[0], best_q[1], best_q[2], did
