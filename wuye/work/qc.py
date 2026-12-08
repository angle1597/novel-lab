#!/usr/bin/env python3
"""wuye 额外质检（2026-12-08，按 research/总编指导-2026-12-08.md 四B 落地）。四项都是阻断项，进收稿门槛：
1 句级去重：同章内 ≥14 字的整句重复，或末尾3段里的句子在前文出现过（末尾重复）。
2 段落过碎：单句成段占比 >40%，或平均段长 <18 字。
3 阳寿账一致：正文里沈一“扣/花/抽走/预支/反噬/回填…阳寿”的数字，必须是脚本账本给本章（或前文已记账）的数之一，±5%。
4 套路钩子：末尾3段出现固定悬念套话（这只是开始、他不知道的是、一场风暴正在酝酿……）。
用法：python3 work/qc.py 第NNN章.md [章号]   → 打印问题，有问题退出码1。也可 import：issues(text, n)。"""
import re, sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as LG
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "book.json"), encoding="utf-8"))
FACTS = os.path.join(ROOT, "novel/facts.md")

CN = {"零": 0, "〇": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5, "百": 100}
def cnum(s):
    s = s.strip()
    try: return float(s)
    except ValueError: pass
    if s in ("半",): return 0.5
    if "百" in s:
        a, _, b = s.partition("百"); return (CN.get(a, 1) if a else 1) * 100 + (cnum(b) if b else 0)
    if "十" in s:
        a, _, b = s.partition("十"); return (CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0)
    v = 0
    for ch in s:
        if ch not in CN: return None
        v = v * 10 + CN[ch]
    return v

AMT = r"([0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百半]+)\s*(?:个)?\s*(年|月|天|日)"
VERB = r"入账|收进|收回|追回|扣回|扣|花|花掉|花了|抽走|抽掉|消耗|支付|付出|预支|透支|折损|折寿|反噬|回填|补回|抵扣|搭进|赔进|烧掉|代价|成本"
SPEND = re.compile(rf"(?:{VERB})[^。！？\n“”]{{0,12}}?{AMT}[^。！？\n]{{0,4}}阳寿|{AMT}(?:的)?阳寿[^。！？\n]{{0,6}}(?:{VERB})|(?:{VERB})[^。！？\n]{{0,6}}阳寿[^。！？\n]{{0,6}}?{AMT}")

def months(v, unit):
    return v * 12 if unit == "年" else v / 30 if unit in ("天", "日") else v

def allowed_months(n, L):
    vals = set()
    for k, e in L["chapters"].items():
        if int(k) > n: continue
        for r in e.get("new_rules") or []: vals.add(LG.num(r.get("cost_months")))
        for f in ("penalty_months", "earned_months", "clawback_months"): vals.add(LG.num(e.get(f)))
        for x in e.get("income") or []: vals.add(LG.num(x.get("months")))   # 2026-12-08 违规扣寿入账
        if int(k) == n: vals.add(LG.chapter_cost(e)); vals.add(LG.net(e)); vals.add(LG.income(e))
    start = CFG["ledger"]["start_lifespan_months"]
    vals.add(start - LG.totals(L, n)); vals.add(start - LG.totals(L, n - 1))
    return {v for v in vals if v > 0}

def ledger_issues(text, n, L=None):
    L = L or LG.load(FACTS)
    if str(n) not in L["chapters"]: return []
    ok = allowed_months(n, L); out = []
    body = re.sub(r"「[^」]*」", "", text)   # 通知原文里的条款不算沈一的花费
    for m in SPEND.finditer(body):
        g = [x for x in m.groups() if x]
        if len(g) < 2: continue
        v = cnum(g[0])
        if v is None: continue
        mo = months(v, g[1])
        if not any(abs(mo - a) <= max(0.05 * a, 0.01) for a in ok):
            out.append(f"阳寿数字与账本不符：“{m.group(0)[:30]}”={mo:.3g}个月，账本本章及前文只有 {sorted(round(a, 3) for a in ok)[:8]}（模型只能用账本给的增量）")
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
    """单句段占比按叙述段算（以引号开头的对白段按网文惯例一句一段，不计入分子分母）；平均段长按全部段算。"""
    ps = paras(text)
    if not ps: return []
    nar = [p for p in ps if not re.match(r"^[“「]", p)]
    single = sum(1 for p in nar if len(sents(p)) <= 1); avg = sum(len(re.sub(r"\s", "", p)) for p in ps) / len(ps)
    out = []
    if nar and single / len(nar) > 0.40: out.append(f"段落过碎：叙述段里单句成段 {single}/{len(nar)}={single/len(nar):.0%}（上限40%），把同一动作/同一场景的碎句并成40–120字的段")
    if avg < 18: out.append(f"段落过碎：平均段长 {avg:.1f} 字（下限18）")
    return out

CLICHE = r"这只是开始|才刚刚开始|只是个开始|他不知道的是|她不知道的是|没有人知道|没人注意到|一场风暴|风暴正在|正在酝酿|暗处[^。]{0,8}(眼睛|注视)|一双眼睛|好戏[^。]{0,3}开场|真正的考验|等待他的|注定(?:不|无)|命运的|今夜注定|新的篇章|拉开了序幕|更大的危机|一切都(?:变了|不一样)|迫在眉睫|即将到来|即将(?:来临|降临|揭开)|风雨欲来"  # 2026-12-08 体检补后四项
def hook_issues(text):
    tail = "".join(paras(text)[-3:])
    hits = sorted(set(m.group(0) for m in re.finditer(CLICHE, tail)))
    return [f"章末套路钩子句：{'、'.join(hits)}（改成落在具体规则/事件的未完成动作或新信息上）"] if hits else []

NEG_LIFE = re.compile(r"(?:阳寿|余额|剩下|剩余|还剩)[^。！？\n]{0,12}(?:-|－|负)\s*[0-9０-９.一二三四五六七八九十百千]+\s*(?:个月|年|天)|(?:-|－)[0-9.]+个月阳寿")

def neg_issues(text):
    """2026-12-08 体检：账本第201章后余额算成负数，正文出现“剩下的-423.7个月阳寿”。负的阳寿余额一律不过。"""
    hits = NEG_LIFE.findall(text.split("\n", 1)[-1])
    return [f"阳寿余额写成负数：{'、'.join(hits[:3])}（删掉余额数字，只写他感到的代价，不写账面余额）"] if hits else []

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
