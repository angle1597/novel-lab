#!/usr/bin/env python3
"""章节结构检查与确定性修整（2026-12-08 按总编指导落地，不调模型、不降速）。
- 段落（2026-12-08 晚按 research/番茄排版规范.md 改）：取消“段落过碎”不过；改为长段超限（导出重排后仍超120字的段≥3段或任一段>200字）不过。
  tidy() 不再合并短段（旧 reflow 把短段并成40–120字，和番茄手机短段相反）；分段交给导出时的 tools/relayout.py。
- 句级重复：同章整句（≥15 字）重复 → 不过；dedupe() 删掉叙述里后出现的重复句（对白重复留给模型改）。
- 收尾：末 3 段不出现主角、且末段以其他人物开头 → 非主角视角收尾，不过；套路钩子（他不知道的是／一场风暴正在酝酿／然而……／这只是开始）→ 不过。
可命令行：python3 work/shape.py 章节文件  → 打印问题。"""
import re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

HERO = ("陆兴汉", "兴汉", "子安")
SENT = re.compile(r"[^。！？!?…]+(?:[。！？!?]|…+)+[”’」』）)]*")
CLICHE_END = re.compile(r"他不知道的是|他们不知道的是|殊不知|一场(更大的)?风暴|正在酝酿|山雨欲来|暗流(正在)?涌动|这(才|只)是(刚刚)?开始|才刚刚开始|命运的齿轮|好戏(才刚)?开场|一切都将改变|迫在眉睫|即将到来|即将(来临|降临|揭开)|风雨欲来|大幕(正在|徐徐)?拉开|拉开了序幕|新的篇章")
# 2026-12-08 体检补：末段≤14字的总结/感慨短句（“这一仗，值得。”“三日之限，迫在眉睫。”）算套路收尾
SUMMARY_END = re.compile(r"^[^“”]{0,14}(值得|结束了|赢了|开始了|迫在眉睫|才是真正的|不会太远)[。！]$")
# 结尾方式轮换（相邻三章不重样）
ENDINGS = [
    "未完成动作：停在主角正在做、还没做完的一个具体动作上（刀出鞘一半、话说到一半、门推开一半）",
    "新信息落地：最后一段送来一条具体新消息/证据（信、口供、账目对不上的数字），主角刚看到，还没处理",
    "期限压身：最后落在一个明确的时限或倒数上（几日之内、天亮前），并写出不按时的后果",
    "对手出招：对手的一个具体动作已经发生（弹劾奏章、截粮、调兵），主角正面接到",
    "两难抉择：主角面前摆着两个都有代价的选项，最后一句是他开始做选择的动作，不交代结果",
    "意外来人：一个具体的人出现在门口/营前，带着明确目的，台词停在关键处",
    "命令下达：主角下了一道具体命令（人数、地点、时辰），命令刚出口、众人刚动",
    "伤情或险情突发：身边具体的人或物出了事（伤员、粮仓、马匹），正在发生",
    "赌约/承诺立下：主角当众立下一个可验证的承诺或赌约，数字写明",
    "反转台词：最后一句是某个人物说出的一句改变局面的话，说完即停",
]

def paras(text):
    return [p.strip() for p in core.body_of(text).split("\n") if p.strip()]

def is_dialogue(p):
    return p.startswith(("“", "「"))

def stats(text):
    ps = paras(text)
    if not ps: return 0, 1.0, 0.0
    single = sum(1 for p in ps if len(SENT.findall(p)) <= 1)
    return len(ps), single / len(ps), sum(len(p) for p in ps) / len(ps)

def dup_sents(text, minlen=15):
    seen, dup = set(), []
    for p in paras(text):
        for s in SENT.findall(p):
            s = s.strip()
            if len(s) < minlen: continue
            if s in seen and s not in dup: dup.append(s)
            seen.add(s)
    return dup

def ending_probs(text, names=()):
    ps = paras(text); out = []
    if not ps: return out
    tail = ps[-3:]
    joined = "".join(tail)
    others = [x for x in names if x and x not in HERO and len(x) >= 2]
    if not any(h in joined for h in HERO):
        lead = ps[-1].lstrip("“「")
        if any(lead.startswith(x) for x in others) or any(x in ps[-1] for x in others):
            out.append("结尾：末段是非主角视角收尾（末三段没有陆兴汉），改成落在陆兴汉的动作或他接到的新信息上")
    last_sent = (SENT.findall(ps[-1]) or [ps[-1]])[-1].strip()
    if CLICHE_END.search("".join(ps[-2:])) or re.match(r"^(然而|可是|但是|只是)[，,]", ps[-1]) or SUMMARY_END.match(last_sent):
        out.append("结尾：套路悬念钩子（“他不知道的是/一场风暴正在酝酿/然而……/这只是开始”之类），改成落在具体事件的未完成动作或新信息上")
    return out

def probs(text, names=()):
    out = []
    n, sr, avg = stats(text)
    if n: out += ["段落：" + x for x in core.chapfmt.long_issues(text)]   # 2026-12-08 晚：取消“过碎”，只判长段超限
    d = dup_sents(text)
    if d: out.append("重复：整句重复 " + "｜".join(x[:24] for x in d[:3]))
    out += ending_probs(text, names)
    return out

def _split_long(p, limit=160):
    if len(p) <= limit: return [p]
    ss = SENT.findall(p) or [p]
    out, buf = [], ""
    for s in ss:
        if buf and len(buf) + len(s) > 110: out.append(buf); buf = ""
        buf += s
    if buf: out.append(buf)
    rest = p[sum(len(x) for x in ss):]
    if rest.strip(): out[-1] += rest
    return out

def reflow(text):
    """（2026-12-08 晚起停用，tidy 不再调用）确定性合并碎段：叙述短段与相邻叙述段合并到 ≤120 字；短叙述后紧跟一句对白时并成“动作+台词”段；两段不同对白不合并。超长段按句切。"""
    lines = text.replace("\r", "").split("\n")
    head = lines[0] if lines and lines[0].startswith("#") else None
    ps = paras(text)
    tmp = []
    for p in ps: tmp += _split_long(p)
    out = []
    for p in tmp:
        if out:
            last = out[-1]
            if not is_dialogue(p) and not is_dialogue(last) and len(last) < 60 and len(last) + len(p) <= 120:
                out[-1] = last + p; continue
            if is_dialogue(p) and not is_dialogue(last) and len(last) < 40 and len(last) + len(p) <= 120 and len(SENT.findall(last)) <= 1:
                out[-1] = last + p; continue
            if not is_dialogue(p) and is_dialogue(last) and len(p) < 25 and len(last) + len(p) <= 120:
                out[-1] = last + p; continue   # 台词后的一句短动作（“……”他说完转身。）并回去
        out.append(p)
    body = "\n\n".join(out)
    return (head + "\n\n" + body + "\n") if head else body + "\n"

def dedupe(text):
    """删去叙述段里后出现的重复整句（≥15字）。对白里的重复不动，留给质检报模型改。"""
    lines = text.split("\n"); seen = set(); out = []
    for i, l in enumerate(lines):
        if i == 0 and l.startswith("#"): out.append(l); continue
        if not l.strip() or is_dialogue(l.strip()):
            for s in SENT.findall(l): seen.add(s.strip())
            out.append(l); continue
        keep = []
        for s in SENT.findall(l) or [l]:
            st = s.strip()
            if len(st) >= 15 and st in seen: continue
            seen.add(st); keep.append(s)
        tail = l[sum(len(x) for x in SENT.findall(l)):] if SENT.findall(l) else ""
        nl = "".join(keep) + tail
        if nl.strip(): out.append(nl)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))

def tidy(text):
    """质检前的确定性修整：只去重句。2026-12-08 晚起不再 reflow 合并短段（番茄手机排版要短段，分段在导出时由 tools/relayout.py 做）。"""
    return dedupe(text)

def names_of(ol):
    m = re.search(r"出场人物[：:]\s*([^\n]+)", ol or "")
    return [x.strip(" （）()") for x in re.split(r"[、，,/ ]", m.group(1)) if x.strip()] if m else []

if __name__ == "__main__":
    t = open(sys.argv[1], encoding="utf-8").read()
    print(stats(t), probs(t))
    t2 = tidy(t); print("tidy后", stats(t2), probs(t2), core.count_chars(t), "→", core.count_chars(t2))
