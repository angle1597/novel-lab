#!/usr/bin/env python3
"""番茄手机排版重排（2026-12-08，按 research/番茄排版规范.md）。纯确定性，不调模型。
只在句末标点（。！？!?…… 及其后的 ”’」』）)）处插入段落分隔，绝不增删改任何字符；不合并原有段落。
自检：去掉所有换行和行首空白后，新旧文本逐字一致，否则抛错、拒绝写出。

规则（参数见下方 P，按番茄榜前长篇实测定）：
1 原段 ≤30 字不动。引号（“”「」『』）里面永不切。
2 对话与叙述分段：一句台词连同紧贴的说话人动作（前一句≤15字的短动作，或后面≤12字的“某某说/问/道”）成一段；
  以引号开头的新台词另起一段（换人换段）；台词前后的叙述各自成段。
3 叙述按句末切，动态规划求切法：一般≤50字、超过100字一定切；目标段长在 22/30/40 字之间轮换，段长错落；
  “这时/随后/忽然/可/但……”这类转场词前、感叹/问句/省略号后更容易切；不到8字的碎句不单独成段（感叹/省略收尾的除外），
  相邻两段都不到8字不切（防分行诗）。切不开的超长单句/长台词原样保留，质检报出（>120字≥3段或任一段>200字）。
4 对标书几乎一句一段（单句成段79–97%），所以多切一段的代价很小；短句挨着短句时会两三句并一段。

用法：
  python3 tools/relayout.py 章节.md [...]               打印前后分布统计，不写文件
  python3 tools/relayout.py 章节.md [...] --out DIR     写出重排后的文件到 DIR（不覆盖正文）
  python3 tools/relayout.py 章节.md --inplace           就地重排（先不用：全书批量重排等作者确认）
import：relayout(text) -> 新文本；verify(a, b) -> bool；stats(text) -> dict；over_limit(text) -> 超限段列表"""
import hashlib, json, os, re, sys

OPEN, CLOSE = "“「『", "”」』"
END = "。！？!?…"
TAIL = "”’」』）)"
SAYV = re.compile(r"^[^，。！？“”]{0,8}?(?:说|道|问|喊|吼|叫|骂|笑|应|答|嘀咕|嘟囔|开口|补了一句|追问|低声|沉声|冷声|声音|嗓|语气|口气|哼)")
TRANS = re.compile(r"^(?:这时|此时|这一刻|随后|片刻|半晌|过了|下一刻|与此同时|忽然|突然|就在|可|但|然而|不过|于是|紧接着|另一边|等到|直到|第二天|次日|当晚|当夜|天亮|入夜|门外|远处|身后|话音)")
# 番茄长篇参数（research/番茄排版规范.md 第一节；2026-12-08 按《十日终焉》《我在精神病院学斩神》等6本番茄榜前长篇前3章实测定）
# 对标书：段均 23–39 字、P50 23–32、P80 33–53、P90 37–70、单句成段 79–97%。两书统计差异小，共用一套。
P = {"keep": 30,            # 原段不超过这么长就不动
     "soft": 50, "hard": 100, # 切分时：一般≤50字，超过100字的段一定要切（切得开的话）
     "targets": (22, 30, 40), # 目标段长轮换，段长错落
     "seg_cost": 1,           # 每多一段的代价（小：对标书几乎一句一段）
     "frag": 8,               # 短于这个的单句不单独成段（感叹/问句/省略号收尾的除外）
     "pre": 15, "post": 12,   # 台词前≤15字的短动作并进台词段；台词后≤12字的“某某说/问”并进
     "poem": 8}               # 相邻两段都短于这个且不是感叹收尾 → 不切（防分行诗）
KEEP, SOFT, HARD = P["keep"], P["soft"], P["hard"]
QC_LONG, QC_MAX = 120, 200   # 质检：重排后仍>120字的段≥3段，或任一段>200字 → 不过

def hz(s):
    return len(re.sub(r"\s", "", s))

def units(p):
    """把一段切成句子单元 [(start, end)]，只在引号外的句末切。"""
    out, depth, i, st, n = [], 0, 0, 0, len(p)
    while i < n:
        c = p[i]
        if c in OPEN: depth += 1
        elif c in CLOSE: depth = max(0, depth - 1)
        if c in END:
            j = i
            while j < n and p[j] in END: j += 1
            while j < n and p[j] in TAIL:
                if p[j] in CLOSE: depth = max(0, depth - 1)
                j += 1
            if depth == 0 and j < n:
                k = j
                while k < n and p[k] in " \t\u3000\u00a0": k += 1   # 句后空白留在上一段末尾，下一段不以空白开头
                if k < n: out.append((st, k)); st = k
            i = j; continue
        i += 1
    out.append((st, n))
    return [u for u in out if p[u[0]:u[1]].strip()]

def has_q(s):
    return any(c in s for c in OPEN)

def _t(seed):
    return P["targets"][int(hashlib.md5(seed.encode("utf-8")).hexdigest(), 16) % len(P["targets"])]

def chunk_narr(p, us):
    """叙述句序列 → 切成若干段（动态规划）。返回每段的 (start, end)。"""
    L = [hz(p[a:b]) for a, b in us]
    SOFT, HARD = P["soft"], P["hard"]
    if sum(L) <= SOFT: return [(us[0][0], us[-1][1])]
    k = len(us); INF = float("inf"); best = [INF] * (k + 1); prev = [0] * (k + 1); best[0] = 0
    for j in range(1, k + 1):
        for i in range(j - 1, -1, -1):
            ln = sum(L[i:j])
            if ln > HARD and j - i > 1: break
            seg = p[us[i][0]:us[j - 1][1]].strip()
            T = _t(p[us[i][0]:us[i][1]])
            if ln > HARD: c = 1000 + ln
            elif ln > SOFT: c = 20 + (ln - SOFT) * 1.0
            else: c = abs(ln - T) * 0.15
            if j - i == 1 and ln < P["frag"]: c += 2 if seg.rstrip(TAIL)[-1:] in "！!？?…" else 10
            c += P["seg_cost"]                                 # 每多一段的代价：不把每句都拆开
            if j < k:
                nxt = p[us[j][0]:us[j][1]].lstrip()
                if TRANS.match(nxt): c -= 6
                if seg.rstrip(TAIL)[-1:] in "！!？?…": c -= 2
            if best[i] + c < best[j]: best[j] = best[i] + c; prev[j] = i
    cuts, j = [], k
    while j > 0: cuts.append((prev[j], j)); j = prev[j]
    return [(us[i][0], us[j - 1][1]) for i, j in reversed(cuts)]

def split_para(p):
    """一段 → 段内切点（相对位置列表）。"""
    HARD = P["hard"]
    if hz(p) <= P["keep"]: return []
    us = units(p)
    if len(us) <= 1: return []
    # 1 组块：台词单元 + 紧贴的短叙述；其余叙述成串
    blocks = []   # [kind, [unit...]]  kind: q / n
    for u in us:
        s = p[u[0]:u[1]]
        if has_q(s):
            prev = blocks[-1] if blocks else None
            if prev and prev[0] == "q" and not s.lstrip().startswith(tuple(OPEN)) \
               and hz(p[prev[1][0][0]:u[1]]) <= HARD:
                prev[1].append(u); continue                      # 同一人接着说（他顿了顿，“……”）
            if prev and prev[0] == "n" and hz(p[prev[1][-1][0]:prev[1][-1][1]]) <= P["pre"] and hz(p[prev[1][-1][0]:u[1]]) <= HARD:
                tail = prev[1].pop()                              # 台词前的短动作并进台词段
                if not prev[1]: blocks.pop()
                blocks.append(["q", [tail, u]]); continue
            blocks.append(["q", [u]])
        else:
            prev = blocks[-1] if blocks else None
            if prev and prev[0] == "q" and len([x for x in prev[1] if not has_q(p[x[0]:x[1]])]) == 0 \
               and hz(s) <= P["post"] and hz(p[prev[1][0][0]:u[1]]) <= HARD and SAYV.match(s.lstrip()):
                prev[1].append(u); continue                       # 台词后的说话人标注（陆兴汉问。/他低声道。）；换了人的动作另起一段
            if prev and prev[0] == "n": prev[1].append(u)
            else: blocks.append(["n", [u]])
    # 2 叙述串再按长度切
    segs = []
    for kind, bu in blocks:
        if kind == "q": segs.append((bu[0][0], bu[-1][1]))
        else: segs += chunk_narr(p, bu)
    # 3 太碎的合回去：两段都是很短的叙述（<14字）且不是感叹收尾 → 不切（避免分行诗）
    cuts = [b for a, b in segs[:-1]]
    keep = []
    for idx, c in enumerate(cuts):
        a = segs[idx]; b = segs[idx + 1]
        sa, sb = p[a[0]:a[1]], p[b[0]:b[1]]
        if not has_q(sa) and not has_q(sb) and hz(sa) < P["poem"] and hz(sb) < P["poem"] and sa.rstrip(TAIL)[-1:] not in "！!…":
            continue
        keep.append(c)
    return keep

def relayout(text):
    """返回重排后的全文（标题行原样；段间分隔沿用原文的空行习惯，新切点插入同样的分隔）。"""
    return _relayout(text)

def _relayout(text):
    t = text
    head = ""
    if t.lstrip("\ufeff").startswith("#"):
        k = t.find("\n")
        head, t = (t, "") if k < 0 else (t[:k + 1], t[k + 1:])
    sep = "\n\n" if "\n\n" in t else "\n"
    out, pos = [], 0
    for m in re.finditer(r"[^\n]+", t):
        line = m.group(0)
        lead = len(line) - len(line.lstrip(" \t\u3000\u00a0"))
        body = line[lead:]
        out.append(t[pos:m.start()] + line[:lead])
        cuts = split_para(body) if body.strip() else []
        last = 0
        for c in cuts:
            out.append(body[last:c] + sep); last = c
        out.append(body[last:]); pos = m.end()
    out.append(t[pos:])
    new = head + "".join(out)
    if not verify(text, new): raise ValueError("relayout 自检失败：重排前后文字不一致，拒绝写出")
    return new

def _flat(s):
    return "".join(l.lstrip(" \t\u3000\u00a0\ufeff") for l in s.replace("\r", "").split("\n"))

def verify(a, b):
    """去掉所有换行和行首空白后逐字一致。"""
    return _flat(a) == _flat(b)

def paras(text):
    t = text.replace("\ufeff", "")
    if t.lstrip().startswith("#"): t = t.split("\n", 1)[1] if "\n" in t else ""
    return [p.strip() for p in t.split("\n") if p.strip()]

def pct(xs, q):
    if not xs: return 0
    s = sorted(xs); return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]

def stats(text):
    ps = paras(text); L = [hz(p) for p in ps]
    if not L: return {}
    single = sum(1 for p in ps if len(units(p)) <= 1)
    dlg = sum(1 for p in ps if has_q(p))
    qchars = sum(len(x) for x in re.findall(r"“[^”]*”", "".join(ps)))
    return {"段数": len(L), "均值": round(sum(L) / len(L), 1), "中位": pct(L, .5), "P80": pct(L, .8), "P90": pct(L, .9),
            "最长": max(L), "单句段占比": round(single / len(L), 2), "含对白段占比": round(dlg / len(L), 2),
            "引号内字数占比": round(qchars / max(1, sum(L)), 2), "≤25字段占比": round(sum(1 for x in L if x <= 25) / len(L), 2),
            ">80字段": sum(1 for x in L if x > 80), ">120字段": sum(1 for x in L if x > 120)}

def over_limit(text, after_relayout=True):
    """质检用：按导出时的样子（先 relayout）找仍超过 120 字的段（切不开的长句/长台词，要改写）。"""
    t = relayout(text) if after_relayout else text
    return [p for p in paras(t) if hz(p) > QC_LONG]

if __name__ == "__main__":
    args = sys.argv[1:]; out = None; inplace = "--inplace" in args
    if "--out" in args: out = args[args.index("--out") + 1]; args = [a for a in args if a not in ("--out", out)]
    args = [a for a in args if a != "--inplace"]
    for f in args:
        t = open(f, encoding="utf-8").read(); n = relayout(t)
        print(os.path.basename(f), "前", json.dumps(stats(t), ensure_ascii=False))
        print(os.path.basename(f), "后", json.dumps(stats(n), ensure_ascii=False), "逐字一致" if verify(t, n) else "不一致！")
        if out:
            os.makedirs(out, exist_ok=True); open(os.path.join(out, os.path.basename(f)), "w", encoding="utf-8").write(n)
        elif inplace and n != t: open(f, "w", encoding="utf-8").write(n)
