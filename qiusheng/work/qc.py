#!/usr/bin/env python3
"""qiusheng 额外质检（从 wuye 复制；第3项阳寿账改成“设施等级与台账一致”，去掉负阳寿检查）。原说明：wuye 额外质检（2026-12-08，按 research/总编指导-2026-12-08.md 四B 落地）。四项都是阻断项，进收稿门槛：
1 句级去重：同章内 ≥14 字的整句重复，或末尾3段里的句子在前文出现过（末尾重复）。
2 段落（2026-12-08 晚改，见 research/番茄排版规范.md）：取消“段落过碎”；改为长段超限（导出重排后仍>120字的段≥3段或任一段>200字）不过。
3 阳寿账一致：正文里沈一“扣/花/抽走/预支/反噬/回填…阳寿”的数字，必须是脚本账本给本章（或前文已记账）的数之一，±5%。
4 套路钩子：末尾3段出现固定悬念套话（这只是开始、他不知道的是、一场风暴正在酝酿……）。
用法：python3 work/qc.py 第NNN章.md [章号]   → 打印问题，有问题退出码1。也可 import：issues(text, n)。"""
import re, sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as LG
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "book.json"), encoding="utf-8"))
FACTS = os.path.join(ROOT, "novel/facts.md")

CN = {"零": 0, "〇": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
def cnum(s):
    try: return int(s)
    except ValueError: return CN.get(s)

def ledger_issues(text, n, L=None):
    """正文里“某设施 X级”的等级必须等于台账里本章前或本章后的等级。"""
    L = L or LG.load(FACTS)
    if str(n) not in L["chapters"]: return []
    before = LG.levels_at(L, CFG, n - 1); after = LG.levels_at(L, CFG, n); out = []
    body = re.sub(r"「[^」]*」", lambda m: m.group(0), text.split("\n", 1)[-1])
    for f in CFG["state"]["facilities"]:
        for m in re.finditer(re.escape(f) + r"[^。！？\n“”]{0,8}?([0-9一二两三四五六七八九])\s*级", body):
            v = cnum(m.group(1))
            if v is None: continue
            if v not in (before.get(f, 0), after.get(f, 0)):
                out.append(f"台账数字不对：“{m.group(0)[:20]}”，台账里{f}本章前{before.get(f,0)}级、本章后{after.get(f,0)}级")
    return out[:3]

def paras(text):
    return [p.strip() for p in text.split("\n", 1)[-1].splitlines() if p.strip() and not p.startswith("#")]

def sents(p):
    return [s.strip() for s in re.split(r"(?<=[。！？!?…])", p) if s.strip()]

def dup_issues(text):
    ps = paras(text); seen = {}; out = []
    for i, p in enumerate(ps):
        for s in sents(p):
            k = re.sub(r"[“”「」\s，。！？、]", "", s)
            if len(k) < 14: continue
            if k in seen and seen[k] != i: out.append(f"整句重复：“{s[:24]}…”（第{seen[k]+1}段与第{i+1}段）")
            seen.setdefault(k, i)
    tail = [re.sub(r"[“”「」\s，。！？、]", "", s) for p in ps[-3:] for s in sents(p)]
    head = re.sub(r"[“”「」\s，。！？、]", "", "".join(ps[:-3]))
    for k in tail:
        if len(k) >= 10 and k in head: out.append(f"末尾重复：章末句子在前文出现过（“{k[:20]}…”）"); break
    return out[:4]

def clause_dup_issues(text):
    """分句级复读：同一个≥9字分句在全章出现≥2次（如“皮鞋踩在水洼里发出吧唧吧唧的声响”反复）。2026-12-08 巡检加。"""
    body = "\n".join(paras(text)); cnt = {}
    for c in re.split(r"[，。！？、；：…\n]", body):
        k = re.sub(r"[“”「」\s]", "", c)
        if len(k) >= 9: cnt[k] = cnt.get(k, 0) + 1
    hits = [k for k, v in cnt.items() if v >= 2]
    return [f"分句复读：“{k[:20]}”出现{cnt[k]}次（删或换写法，别靠重复凑字数）" for k in hits[:3]]

def frag_issues(text):
    """2026-12-08 晚：取消“段落过碎”（番茄长篇对标书单句成段79–97%）；只判长段超限，分段交给导出时的 tools/relayout.py。"""
    return chapfmt.long_issues(text)

CLICHE = r"这只是开始|才刚刚开始|只是个开始|他不知道的是|她不知道的是|没有人知道|没人注意到|一场风暴|风暴正在|正在酝酿|暗处[^。]{0,8}(眼睛|注视)|一双眼睛|好戏[^。]{0,3}开场|真正的考验|等待他的|注定(?:不|无)|命运的|今夜注定|新的篇章|拉开了序幕|更大的危机|一切都(?:变了|不一样)|迫在眉睫|即将到来|即将(?:来临|降临|揭开)|风雨欲来"  # 2026-12-08 体检补后四项
def hook_issues(text):
    tail = "".join(paras(text)[-3:])
    hits = sorted(set(m.group(0) for m in re.finditer(CLICHE, tail)))
    return [f"章末套路钩子句：{'、'.join(hits)}（改成落在具体规则/事件的未完成动作或新信息上）"] if hits else []

def neg_issues(text):
    return []

def junk_issues(text):
    """2026-12-08 体检补：Markdown 星号、提纲/元信息（第33章“【事实账本（第33章更新）】”）、小写英文单词（Month、merged 之类；Logo/LOGO 这种都市常见写法不算）混入正文。"""
    b = text.split("\n", 1)[-1]; out = []
    if "*" in b: out.append("正文混入 Markdown 星号（删掉星号，强调用措辞表达）")
    mm = re.findall(r"事实账本|插入点|细纲|提纲|本章(?:要点|目标|节拍|摘要)|字数[:：]|【[^】\n]{0,12}(?:更新|插入|第\d+章)[^】\n]{0,6}】|^\s*#{1,6}\s|^\s*-\s", b, re.M)
    if mm: out.append("正文混入提纲/元信息：" + "、".join(sorted(set(x.strip() for x in mm))[:3]) + "（删掉，只留小说正文）")
    en = sorted(set(re.findall(r"\b(?:[a-z]{3,}|Month|Day|Chapter)\b", b)))
    if en: out.append("正文混入英文单词：" + "、".join(en[:4]) + "（换成中文）")
    return out

sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "tools")); import chapfmt   # 2026-12-08 两书共用格式工具

def issues(text, n, L=None):
    return chapfmt.quote_issues(text) + dup_issues(text) + frag_issues(text) + ledger_issues(text, n, L) + hook_issues(text) + neg_issues(text) + junk_issues(text) + clause_dup_issues(text)

if __name__ == "__main__":
    p = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else int(re.search(r"(\d+)", os.path.basename(p)).group(1))
    P = issues(open(p, encoding="utf-8").read(), n)
    for x in P: print("[FAIL]", x)
    print("额外质检：", "通过" if not P else "未通过")
    sys.exit(1 if P else 0)

def merge_fragments(text, short=26, cap=120):
    """排版归并（不改字）：连续的、不含对白和通知原文的短叙述段（<short 字）并成一段，单段不超过 cap 字。"""
    lines = text.split("\n"); head = []; i = 0
    while i < len(lines) and (lines[i].startswith("#") or not lines[i].strip()): head.append(lines[i]); i += 1
    out = []; buf = ""
    def flush():
        nonlocal buf
        if buf: out.append(buf); buf = ""
    for l in lines[i:]:
        s = l.strip()
        if not s: continue
        plain = not re.search(r"[“”「」]", s) and len(s) < short
        if plain and len(buf) + len(s) <= cap and (not buf or not re.search(r"[“”「」]", buf)):
            buf += s
        else:
            flush()
            if plain: buf = s
            else: out.append(s)
    flush()
    return "\n".join(head).rstrip("\n") + "\n\n" + "\n\n".join(out) + "\n"
