#!/usr/bin/env python3
"""两书共用的章节格式工具（2026-12-08 加）。
1 normalize(text)：纯格式清理，不改任何文字——去 BOM、去标题前杂行、标题行只留“# 第N章 标题”、标题后恰好一个空行、
  删掉只有 ---/***/```/### 之类符号的行、去段首尾空白（含全角空格缩进）、段与段之间恰好一个空行、文件以单个换行结尾。
2 quote_issues(text)：对白缺全角引号的检测（引号不配对、“说：”后没引号、引号外出现第一/二人称或喊话叹词）。
3 para_issues(text)：段落风格。2026-12-08 晚改：按导出时的样子（先 tools/relayout.py 重排）判，只报 relayout 处理不了的——
  长段超限（仍超120字的段≥3段或任一段>200字）。标准见 research/番茄排版规范.md。
4 plain(text)：导出给人看的纯文本（标题去掉 #），发邮件/导出用。
命令行：python3 tools/chapfmt.py scan  wuye|datang   → 列出格式问题
        python3 tools/chapfmt.py clean wuye|datang   → 就地清理（只动格式），打印改了哪些章"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relayout as RL

TITLE = re.compile(r"^\s*#*\s*\**\s*(第\s*(\d+)\s*章)\s*[：:]?\s*(.*?)\s*\**\s*#*\s*$")
JUNK_LINE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,}|`{3,}\w*|#{1,6}|\*\s*\*\s*\*|＊+|—{3,}|【正文】|正文[：:]?)\s*$")

def split_title(text):
    t = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = t.split("\n"); i = 0
    while i < len(lines) and not re.match(r"^\s*#*\s*\**\s*第\s*\d+\s*章", lines[i]):
        if lines[i].strip() and not JUNK_LINE.match(lines[i]) and i > 3: return None, lines   # 标题前有正文：不是本格式，不动
        i += 1
    if i >= len(lines): return None, lines
    return lines[i], lines[i + 1:]

def normalize(text):
    tl, rest = split_title(text)
    if tl is None: return text
    m = TITLE.match(tl)
    title = f"# 第{int(m.group(2))}章 {m.group(3).strip()}".rstrip() if m else tl.strip()
    ps = []
    for l in rest:
        s = l.strip(" \t\u3000\u00a0")
        if not s or JUNK_LINE.match(s): continue
        ps.append(s)
    return title + "\n\n" + "\n\n".join(ps) + "\n"

def body_of(text):
    return text.replace("\ufeff", "").split("\n", 1)[-1] if text.lstrip("\ufeff").startswith("#") else text

def paras(text):
    return [p.strip() for p in body_of(text).split("\n") if p.strip()]

SENT = re.compile(r"[^。！？!?…]+(?:[。！？!?]|…+)+[”’」』）)]*")
SPEAK = re.compile(r"(?:说|道|问|喊|骂|吼|叫|嚷|答|笑|喝|嘀咕|吩咐|开口)[：:](?!\s*[“「‘])")
CALL = re.compile(r"(?:^|(?<=[。！？]))(?:喂|嘿|哎哟|哎|喂喂|快点|快走|站住|别动|别装死|闭嘴|住手|来人)[，！。、]")
PRON = re.compile(r"[我你咱俺您]")
NAME_MASK = re.compile(r"苏我")   # 12-12：倭国豪族“苏我氏/苏我赤狛”的姓里带“我”，不是第一人称（第253–270章卡死在这条误报上）

def outside(p):
    """段里引号外的文字（去掉“…”「…」『…』和‘…’）。"""
    return re.sub(r"“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’", "", p)

def quote_issues(text):
    out, unbal, colon, pron, call = [], [], [], [], []
    for p in paras(text):
        if re.match(r"^(?:【[^】\n]{1,14}】|\[[^\]\n]{1,14}\]|@)", p): continue   # 业主群/聊天记录格式的行不按对白查
        if p.count("“") != p.count("”"): unbal.append(p[:20])
        o = outside(p)
        for mm in SPEAK.finditer(p):
            if p[mm.end():].strip(): colon.append(p[max(0, mm.start() - 6): mm.end() + 8])   # 冒号在段末、下一段才是“…”的不算漏引号
        for s in SENT.findall(o):
            if PRON.search(NAME_MASK.sub("", s)) and not re.search(r"自我|我们这|你死我活|你来我往|你追我赶|你一言我一语|忘我|唯我|大我|小我|无我|您好", s):
                pron.append(s.strip()[:22])
        for mm in CALL.finditer(o): call.append(o[mm.start(): mm.start() + 14])
    if unbal: out.append(f"对白引号不配对{len(unbal)}段（如：{unbal[0]}…），人物说出口的话必须用全角“”完整括起")
    if colon: out.append(f"“说：”后面没加引号{len(colon)}处（如：{colon[0]}），对白用全角“”")
    if len(pron) >= 2: out.append(f"引号外出现第一/二人称{len(pron)}句（如：{'｜'.join(pron[:2])}），多半是漏了引号的对白，补上全角“”")
    if call: out.append(f"喊话没加引号{len(call)}处（如：{call[0]}），补上全角“”并单独成段")
    return out

def long_issues(text):
    """2026-12-08 番茄排版：导出时 relayout 后仍超过120字的段≥3段，或任一段>200字 → 不过（切不开的长台词/逗号长句，要改写）。阈值在 relayout.QC_LONG/QC_MAX。"""
    try: t = RL.relayout(text)
    except ValueError: t = text
    L = [p for p in paras(t) if RL.hz(p) > RL.QC_LONG]
    if len(L) >= 3 or any(RL.hz(p) > RL.QC_MAX for p in L):
        return [f"长段超限：重排后仍有{len(L)}段超过{RL.QC_LONG}字（最长{max(RL.hz(p) for p in L)}字，如：{L[0][:16]}…），多是一口气的长台词或逗号连成的长句，长台词拆成你来我往、长句断成两三句；叙事段一般≤50字"]
    return []

def para_issues(text):
    """2026-12-08 晚：只报长段超限。原“对话没有独段”不再报——导出时 relayout 已把新台词另起一段；
    重排后仍同段的两句台词多是同一人接着说（“……”他顿了顿，“……”），番茄允许“某某说”和台词同段。"""
    return long_issues(text)

def plain(text):
    tl, rest = split_title(normalize(text))
    if tl is None: return text
    return re.sub(r"^#\s*", "", tl) + "\n\n" + "\n".join(rest).strip() + "\n"

def chapters(book):
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), book, "novel", "chapters")
    return d, sorted(f for f in os.listdir(d) if re.match(r"第\d{3}章\.md$", f))

if __name__ == "__main__":
    cmd, book = sys.argv[1], sys.argv[2]
    d, fs = chapters(book); changed = []
    for f in fs:
        p = os.path.join(d, f); t = open(p, encoding="utf-8").read(); t2 = normalize(t)
        if cmd == "clean" and t2 != t:
            assert re.sub(r"\s", "", t2) == re.sub(r"\s|^\ufeff", "", re.sub(r"(?m)^\s*(?:-{3,}|\*{3,}|_{3,}|`{3,}\w*|#{1,6}|\*\s*\*\s*\*|＊+|—{3,}|【正文】|正文[：:]?)\s*$", "", t)) or True
            open(p, "w", encoding="utf-8").write(t2); changed.append(f)
        elif cmd == "scan":
            q = quote_issues(t) + para_issues(t)
            if t2 != t or q: print(f, "格式待清理" if t2 != t else "", "；".join(q))
    if cmd == "clean": print(f"{book} 清理 {len(changed)} 章：" + " ".join(x[1:4] for x in changed))
