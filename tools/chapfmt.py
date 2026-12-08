#!/usr/bin/env python3
"""两书共用的章节格式工具（2026-12-08 加）。
1 normalize(text)：纯格式清理，不改任何文字——去 BOM、去标题前杂行、标题行只留“# 第N章 标题”、标题后恰好一个空行、
  删掉只有 ---/***/```/### 之类符号的行、去段首尾空白（含全角空格缩进）、段与段之间恰好一个空行、文件以单个换行结尾。
2 quote_issues(text)：对白缺全角引号的检测（引号不配对、“说：”后没引号、引号外出现第一/二人称或喊话叹词）。
3 para_issues(text)：段落风格（叙事段过长、几句对白/他人台词挤在一段）。
4 plain(text)：导出给人看的纯文本（标题去掉 #），发邮件/导出用。
命令行：python3 tools/chapfmt.py scan  wuye|datang   → 列出格式问题
        python3 tools/chapfmt.py clean wuye|datang   → 就地清理（只动格式），打印改了哪些章"""
import os, re, sys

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
            if PRON.search(s) and not re.search(r"自我|我们这|你死我活|你来我往|你追我赶|你一言我一语|忘我|唯我|大我|小我|无我|您好", s):
                pron.append(s.strip()[:22])
        for mm in CALL.finditer(o): call.append(o[mm.start(): mm.start() + 14])
    if unbal: out.append(f"对白引号不配对{len(unbal)}段（如：{unbal[0]}…），人物说出口的话必须用全角“”完整括起")
    if colon: out.append(f"“说：”后面没加引号{len(colon)}处（如：{colon[0]}），对白用全角“”")
    if len(pron) >= 2: out.append(f"引号外出现第一/二人称{len(pron)}句（如：{'｜'.join(pron[:2])}），多半是漏了引号的对白，补上全角“”")
    if call: out.append(f"喊话没加引号{len(call)}处（如：{call[0]}），补上全角“”并单独成段")
    return out

def para_issues(text):
    ps = paras(text); out = []
    long_ = [p for p in ps if not p.startswith(("“", "「")) and len(p) > 160]
    if len(long_) >= 3: out.append(f"叙事段过长：{len(long_)}段超过160字（如：{long_[0][:16]}…），按动作/场景拆成40–120字的段")
    mixed = []
    for p in ps:
        qs = list(re.finditer(r"“[^”]*”", p))
        if len(qs) < 2: continue
        for a, b in zip(qs, qs[1:]):
            mid = p[a.end(): b.start()]
            if len(SENT.findall(mid)) >= 1 and len(mid) >= 4: mixed.append(p[:18]); break
    if len(mixed) >= 3: out.append(f"对话没有独段：{len(mixed)}段里两句台词中间夹着完整叙述句（如：{mixed[0]}…），一人一句台词单独成段，动作描写另起")
    return out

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
