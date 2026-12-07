#!/usr/bin/env python3
"""《大唐》写作/修稿共用操作：上下文拼装、续写缺失场景、压缩、整章修改、追踪摘要、叙述替换。在 datang/ 下运行。
所有模型输出都过 core.gate（输出门）；字数一律取 cfg.TARGET / cfg.HARD。"""
import os, re, sys, json, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, facts as F
from core import rd, wr, log, N

def now():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")

def rules():
    return rd("novel/05-反AI味手册.md")

def fixes():
    return rd("work/prompts/fixes.md")

HARD_RULES = f"""硬性要求（违反任何一条整章作废）：
- 第一行写章头，之后直接正文。不要任何说明、小标题、分割线、列表符号、星号、英文、写作思路或自检文字。
- 正文{cfg.TARGET[0]}–{cfg.TARGET[1]}字。对话用全角引号“”；旁白不用破折号。
- 竖屏短段，每段多数20–40字；每百字5–8个句号。
- 不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、不是A而是B、才刚刚开始。
- 陆兴汉是魂穿，没带任何现代物件。他的账本是自己用麻纸订的册子，封皮包一块靛蓝粗布（兵们叫“蓝皮账本”），写字用自己削的炭条，后来用毛笔。唐人算账用算筹，不用算盘。
- 禁止出现：{'、'.join(w for w in cfg.BANNED_TEXT if w != '全书完')}；不写灵异、发光、变字、怪虫、析出油脂的木牌之类。怪异细节每3–5章最多一个，只能是真实可信的唐代生活小细节，一句带过。
- 称呼：叙述里写“崔砚”“薛仁贵”，熟人当面叫崔砚“九郎”；长官对白可叫“薛礼”。只用古称，不用任何现代蔑称。敌人是权臣、军阀、豪族，不是民族。
- 第三人称叙述，视角跟着陆兴汉；不写年份数字。章末停在具体动作或台词上留钩子，不总结不升华。"""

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
    return QUOTE.sub("", core.body_of(text)).count("我")

# ---------------- 模型操作 ----------------
def clean_piece(raw):
    """补写段落的门：不许章头、元文字、英文、禁用词。返回干净文本或 None。"""
    s = re.sub(r"```.*?```", "", (raw or "").replace("\r", ""), flags=re.S).strip()
    s = re.sub(r"^#.*\n", "", s).strip()
    if not s or re.search(r"^#\s*第", s, re.M): return None
    if core.META.search(s) or core.ENGLISH.search(s): return None
    if any(w in s for w in cfg.BANNED_TEXT): return None
    return s.replace('"', "")

def extend(n, text, title, ol, tag, rounds=2):
    """续写缺失场景：模型只写要插进去的新场景，插在倒数第 3 段之前，保住章尾钩子。"""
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

def edit_full(n, text, title, instructions, tag, ol="", min_ratio=0.85, tries=2):
    """整章按指令修改（只改相关段落）。输出过门且字数不缩水太多才收。返回新稿或 None。"""
    c = core.count_chars(text)
    p = f"""下面是{cfg.BOOK}第{n}章《{title}》。按【修改指令】改稿：只改指令涉及的句子和段落，其余原样保留，剧情走向、人物、章尾钩子不变。
输出修改后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明、不要列出改了什么。
{HARD_RULES}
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

def track(n, text, tag):
    """本章摘要与事实（只写进本章自己的状态文件）。"""
    p = f"""你是{cfg.BOOK}的连续性编辑。根据第{n}章正文，只输出一个 JSON 对象：
{{"summary":"本章摘要120–200字：事件、出场人物、地点、时间（贞观X年X月，如能判断）、最后一幕状态",
 "time":"本章所处时间，贞观X年X月；判断不了写空串",
 "place":"本章主要地点",
 "dead":["本章死去的有名有姓人物"],
 "facts":["本章新确立、后文必须遵守的事实，每条一句，3–8条"]}}
【第{n}章正文】\n{text}"""
    o = core.ask_json(p, "track", f"{tag}_trk", need=["summary"])
    if not o: return {"summary": "", "track_failed": True}
    return {k: o.get(k) for k in ("summary", "time", "place", "dead", "facts")}
