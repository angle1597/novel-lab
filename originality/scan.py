#!/usr/bin/env python3
"""原创性审查（防抄袭/防融梗）。三层：
  文本层：每章 13 字片段与竞品公开章节指纹比对 + 句级 3 字片段 Dice 相似 + 本书跨章重复；
  设定层：竞品人名/独有设定词/金手指/开篇桥段在本书设定集、总纲、细纲、正文里的命中；
  结构层：各卷细纲与竞品简介/章名/桥段的情节节点比对（确定性字面初筛 + 可选免费模型判定，模型必须给出可逐字核对的对照句）。
输出：originality/report_<book>.md、originality/state/<book>.json、originality/待修.<book>.md（+ state/queue_<book>.json 供写作提示词读取）。
本脚本只读正文，不改正文。
用法：python3 originality/scan.py --book datang|wuye|all [--llm] [--minutes 40]
"""
import argparse, collections, datetime, glob, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import fingerprint as FP

# ---- 阈值（改阈值只改这里）----
EXACT_SPAN_HIGH = 20      # 与竞品连续相同 ≥20 字：高风险，进待修
EXACT_TOTAL_MID = 40      # 一章与竞品相同片段合计 ≥40 字：进待修
SENT_DICE_LOW, SENT_DICE_HIGH, SENT_MIN_SHARED = 0.60, 0.75, 8
SELF_SPAN_HIGH = 30       # 跨章连续重复 ≥30 字（不含通知原文引用）：进待修
SELF_TOTAL_MID = 250      # 一章与其他章重复合计 ≥250 字：进待修
REUSE_MIN_CH = 4          # 同一段 ≥16 字描写在 ≥4 章出现：列为“复用描写”，写进提示词禁用
TRI_DF_MAX = 150          # 句级索引里出现在 >150 个竞品句子的 3 字片段视为常用语，不参与比对

def rd(p):
    try: return open(p, encoding="utf-8").read()
    except FileNotFoundError: return ""

def chapters(book):
    out = []
    for p in sorted(glob.glob(f"{ROOT}/{book}/novel/chapters/第*章.md")):
        m = re.search(r"第(\d+)章", os.path.basename(p))
        if m: out.append((int(m.group(1)), p, rd(p)))
    return out

def body_of(t):
    return "\n".join(l for l in t.splitlines() if not l.startswith("# "))

def norm_map(text):
    """归一化文本 + 每个归一化字符在原文中的位置"""
    pos = [i for i, c in enumerate(text) if FP.KEEP.match(c)]
    return "".join(text[i] for i in pos), pos

def quote(text, pos, a, b, pad=0):
    """归一化区间 [a,b) 对应的原文片段"""
    if not pos: return ""
    s = pos[max(0, a - pad)]; e = pos[min(len(pos) - 1, b - 1 + pad)] + 1
    return text[s:e].replace("\n", " ")

def runs(idx):
    """命中窗口起点列表 → 连续区间 [(a, b)]（b 为归一化字符终点）"""
    out = []
    for i in sorted(set(idx)):
        if out and i <= out[-1][1] - FP.N + 1: out[-1][1] = i + FP.N
        else: out.append([i, i + FP.N])
    return [tuple(x) for x in out]

def in_notice(text, pos, a, b):
    s = pos[a]; left = text.rfind("「", 0, s); right = text.rfind("」", 0, s)
    return left > right

# ---------------- 竞品与公共领域 ----------------
def load_refs():
    comp = json.load(open(f"{HERE}/competitors.json", encoding="utf-8"))
    refs = {}
    for book, items in comp.items():
        for it in items:
            p = f"{HERE}/refs/fp_{it['key']}.json"
            if it.get("source") == "fanqie":
                if not os.path.exists(p):
                    raise SystemExit(f"缺少竞品指纹 {p}：先运行 python3 originality/fetch_refs.py")
                refs[it["key"]] = {**json.load(open(p, encoding="utf-8")), **it}
            else:
                refs[it["key"]] = {**it, "ngram13": {}, "sents": [], "chapters": 0}
    return comp, refs

def public_domain():
    """出现在 ≥2 本竞品里的片段（类型套话）+ 史料原文片段，命中时不算抄袭"""
    pd = set()
    for p in glob.glob(f"{ROOT}/datang/史料/**/*", recursive=True):
        if os.path.isfile(p) and p.endswith((".md", ".txt")):
            t = FP.norm(rd(p)); pd.update(x for _, x in FP.windows(t))
    return pd

# ---------------- 文本层 ----------------
def text_layer(book, chs, refs, pd):
    cnt = collections.Counter(x for r in refs.values() for x in r["ngram13"])
    common = {x for x, c in cnt.items() if c >= 2} | pd
    # 句级倒排索引
    df = collections.Counter(t for r in refs.values() for s in r["sents"] for t in s[3])
    post = collections.defaultdict(list); rsents = []
    for k, r in refs.items():
        for ci, si, ln, tris in r["sents"]:
            sid = len(rsents); rsents.append((k, ci, si, ln, set(tris)))
            for t in tris:
                if df[t] <= TRI_DF_MAX: post[t].append(sid)
    # 本书跨章重复索引
    own = collections.defaultdict(set); normed = {}
    for n, _, t in chs:
        b = body_of(t); nt, pos = norm_map(b); normed[n] = (b, nt, pos)
        for _, x in FP.windows(nt): own[x].add(n)
    res = {"_reused": reused(normed, own)}
    for n, path, _ in chs:
        b, nt, pos = normed[n]; wins = FP.windows(nt)
        r = {"exact": [], "sent": [], "self": [], "exact_total": 0, "self_total": 0}
        # 竞品 13 字片段
        for k, ref in refs.items():
            hit = [i for i, x in wins if x in ref["ngram13"] and x not in common]
            for a, e in runs(hit):
                ch = ref["ngram13"].get(FP.windows(nt[a:a + FP.N])[0][1])
                r["exact"].append({"ref": k, "ref_ch": ch, "len": e - a, "ours": quote(b, pos, a, e)})
                r["exact_total"] += e - a
        # 句级相似
        for s in FP.sentences(b):
            A = FP.tri(s)
            if len(A) < SENT_MIN_SHARED: continue
            c = collections.Counter(sid for t in A for sid in post.get(t, ()))
            for sid, shared in c.most_common(3):
                if shared < SENT_MIN_SHARED: break
                k, ci, si, ln, B = rsents[sid]
                dice = 2 * shared / (len(A) + len(B))
                if dice >= SENT_DICE_LOW:
                    r["sent"].append({"ref": k, "ref_ch": ci, "ref_sent": si, "dice": round(dice, 2), "ours": s[:120]})
        # 跨章重复
        hit = collections.defaultdict(list)
        for i, x in wins:
            for m in own[x]:
                if m != n: hit[m].append(i)
        for m, idx in hit.items():
            for a, e in runs(idx):
                r["self"].append({"other": m, "len": e - a, "notice": in_notice(b, pos, a, e), "ours": quote(b, pos, a, e)[:160]})
        r["self"].sort(key=lambda x: -x["len"]); r["self"] = r["self"][:12]
        r["self_total"] = sum(x["len"] for x in r["self"] if not x["notice"])
        res[n] = r
    return res

def reused(normed, own):
    """≥16 字、出现在 ≥REUSE_MIN_CH 章的描写（不含通知原文）"""
    out, seen = [], set()
    for n, (b, nt, pos) in sorted(normed.items()):
        idx = [i for i, x in FP.windows(nt) if len(own[x]) >= REUSE_MIN_CH]
        for a, e in runs(idx):
            if e - a < 16 or in_notice(b, pos, a, e): continue
            key = nt[a:a + 13]
            if key in seen: continue
            seen.add(key); chs = sorted(own[FP.windows(nt[a:a + 13])[0][1]])
            out.append({"text": quote(b, pos, a, e)[:80], "chapters": chs})
    out.sort(key=lambda x: -len(x["chapters"]))
    return out[:40]

# ---------------- 设定层 ----------------
def setting_layer(book, chs, comp):
    files = {os.path.relpath(p, ROOT): rd(p) for p in sorted(glob.glob(f"{ROOT}/{book}/novel/0*.md"))}
    files.update({os.path.relpath(p, ROOT): rd(p) for p in sorted(glob.glob(f"{ROOT}/{book}/novel/outline/vol*.md"))})
    body = {n: body_of(t) for n, _, t in chs}
    out = []
    for book2, items in comp.items():
        for it in items:
            kinds = [("人名", it.get("names", []))]
            if book2 == book: kinds += [("独有设定", it.get("terms_hard", [])), ("通用设定", it.get("terms_soft", []))]
            for kind, words in kinds:
                for w in words:
                    fh = {f: t.count(w) for f, t in files.items() if w in t}
                    chh = sorted(n for n, t in body.items() if w in t)
                    if not fh and not chh: continue
                    if kind == "人名" and len(w) <= 2 and not fh and sum(body[n].count(w) for n in chh) < 2: continue   # 两字名单次命中多是词语误撞（如“新罗米”）
                    sev = "高" if kind in ("人名", "独有设定") and book2 == book else ("中" if kind != "通用设定" else "提示")
                    ctx = ""
                    src = next((t for t in list(files.values()) + list(body.values()) if w in t), "")
                    if src:
                        i = src.find(w); ctx = src[max(0, i - 30): i + len(w) + 30].replace("\n", " ")
                    cctx = {}
                    for n in chh:
                        ss = [x for x in FP.sentences(body[n]) if w in x] or [body[n][max(0, body[n].find(w) - 40): body[n].find(w) + 40]]
                        cctx[n] = ss[0][:120]
                    out.append({"ref": it["key"], "ref_title": it["title"], "kind": kind, "word": w, "sev": sev,
                                "files": fh, "chapters": chh, "ctx": ctx, "chapter_ctx": cctx})
    return out

# ---------------- 结构层 ----------------
def outline_nodes(book):
    nodes = []
    for p in sorted(glob.glob(f"{ROOT}/{book}/novel/outline/vol*.md")):
        if re.search(r"\.(start|end)\.md$", p): continue
        cur = None
        for line in rd(p).splitlines():
            m = re.match(r"#{2,4}\s*第\s*(\d+)\s*章[：:\s]*(.*)", line)
            if m:
                cur = {"file": os.path.relpath(p, ROOT), "n": int(m.group(1)), "title": m.group(2).strip(), "text": line.strip()}; nodes.append(cur)
            elif cur is not None and line.strip():
                cur["text"] += "\n" + line.strip()
    # 同一章在骨架和细纲里都有时保留细纲
    best = {}
    for x in nodes:
        if x["n"] not in best or "skeleton" in best[x["n"]]["file"]: best[x["n"]] = x
    return [best[k] for k in sorted(best)]

def bigr(s):
    t = FP.norm(s); return {t[i:i + 2] for i in range(len(t) - 1)}

def plot_items(r):
    items = [("章名", t) for t in r.get("chapter_titles", [])]
    items += [("简介", s) for s in re.split(r"[。！？\n]", r.get("abstract", "")) if len(FP.norm(s)) >= 8]
    items += [("桥段", s) for s in r.get("hooks", [])]
    return items

def pd_bigrams():
    c = collections.Counter()
    for p in glob.glob(f"{ROOT}/datang/史料/**/*", recursive=True):
        if os.path.isfile(p) and p.endswith((".md", ".txt")):
            t = FP.norm(rd(p)); c.update(t[i:i + 2] for i in range(len(t) - 1))
    return {b for b, n in c.items() if n >= 5}

def structure_lexical(book, comp, refs, nodes):
    out = []; pdb = pd_bigrams()
    for it in comp[book]:
        r = refs[it["key"]]; names = set(it.get("names", []))
        for kind, s in plot_items(r):
            s2 = re.sub(r"^第\d+章\s*", "", s)
            for nm in names: s2 = s2.replace(nm, "")
            B = bigr(s2) - pdb   # 去掉史料高频二字（真实人名、地名、官名属于公共领域）
            if len(B) < 4: continue
            for x in nodes:
                A = bigr(x["text"]); c = len(A & B) / len(B)
                if c >= 0.75 and len(A & B) >= 4:
                    out.append({"ref": it["key"], "kind": kind, "theirs": s, "n": x["n"], "ours": x["text"][:160], "cover": round(c, 2)})
    out.sort(key=lambda x: -x["cover"])
    return out[:60]

def structure_llm(book, comp, refs, nodes, deadline):
    sys.path.insert(0, f"{ROOT}/{book}/work")
    os.environ.setdefault("DATANG_DEADLINE", str(int(deadline))); os.environ.setdefault("WUYE_DEADLINE", str(int(deadline)))
    import llm
    ref_txt = []
    for it in comp[book]:
        r = refs[it["key"]]
        ref_txt.append(f"【{it['key']}】{it['title']}\n简介：{r.get('abstract','')[:900]}\n章名：{'；'.join(r.get('chapter_titles', [])[:60])}\n桥段：{'；'.join(it.get('hooks', []))}")
    ref_block = "\n\n".join(ref_txt)
    vols = collections.defaultdict(list)
    for x in nodes: vols[x["file"]].append(x)
    groups = [("开篇三章正文", "\n".join(body_of(rd(p))[:1200] for p in sorted(glob.glob(f"{ROOT}/{book}/novel/chapters/第00[123]章.md"))))]
    groups += [(f, "\n".join(x["text"] for x in xs)[:7000]) for f, xs in sorted(vols.items())]
    out, fails = [], 0
    for name, ours in groups:
        if not ours.strip(): continue
        p = f"""你是网络文学版权审核编辑，按“思想与表达二分法”判断下面我方作品片段是否套用了竞品的情节节点、人物设置、桥段顺序（融梗）。
题材相同、历史事实、类型套路（穿越、规则怪谈、打脸）本身不算；要看具体的人物设置+事件+先后顺序是否对应。
只输出 JSON：{{"score":0到10的整数(0完全不像,10照搬),"pairs":[{{"ref":"竞品key","ours":"从【我方】逐字复制的一句(10-60字)","theirs":"从【竞品】逐字复制的一句(4-60字)","why":"为何像(30字内)"}}],"advice":"如何改得不像(60字内)"}}
pairs 最多6条，只列真正相似的；ours 和 theirs 必须是原文逐字摘录，不得改写，否则作废。没有相似就给空数组。
【竞品】
{ref_block}
【我方：{book} {name}】
{ours}"""
        try:
            r = llm.generate(p, role="track", json_mode=True, deadline=deadline, tag=f"orig_{name}")
            txt = r["text"]; m = re.search(r"\{.*\}", txt, re.S)
            d = json.loads(m.group(0)) if m else {}
        except Exception as e:
            fails += 1; out.append({"group": name, "error": f"{type(e).__name__}: {str(e)[:120]}"}); continue
        ok_pairs, bad = [], 0
        refs_norm = {it["key"]: FP.norm(ref_block) for it in comp[book]}
        for x in d.get("pairs", []) or []:
            o, t = FP.norm(x.get("ours", "")), FP.norm(x.get("theirs", ""))
            if len(o) >= 6 and o in FP.norm(ours) and len(t) >= 4 and t in FP.norm(ref_block): ok_pairs.append(x)
            else: bad += 1
        score = int(d.get("score", 0) or 0)
        if score >= 5 and not ok_pairs: score_note = "模型打分但没给出可核对的对照句，按无效处理"; score = 0
        else: score_note = ""
        out.append({"group": name, "score": score, "pairs": ok_pairs, "dropped_pairs": bad, "advice": d.get("advice", ""), "model": r.get("model"), "note": score_note})
    if groups and fails == len(groups):
        raise SystemExit(f"结构层模型判定全部失败（{fails} 组），见上方 [llm] 日志")
    return out

# ---------------- 汇总 ----------------
def queue_of(text_res, settings):
    q = {}
    body_hits = collections.defaultdict(list)
    for s in settings:
        if s["sev"] == "高":
            for n in s["chapters"]: body_hits[n].append((f"出现竞品{s['ref_title']}的{s['kind']}“{s['word']}”", s["chapter_ctx"].get(n, "")))
    for n, r in text_res.items():
        why, fix = [], []
        big = [x for x in r["exact"] if x["len"] >= EXACT_SPAN_HIGH]
        if big or r["exact_total"] >= EXACT_TOTAL_MID:
            why.append(f"与竞品相同片段合计{r['exact_total']}字（最长{max([x['len'] for x in r['exact']] or [0])}字）")
            fix += [x["ours"] for x in r["exact"]]
        hs = [x for x in r["sent"] if x["dice"] >= SENT_DICE_HIGH]
        if hs or len(r["sent"]) >= 3:
            why.append(f"与竞品句子高度相似{len(r['sent'])}句"); fix += [x["ours"] for x in r["sent"]]
        own = [x for x in r["self"] if not x["notice"]]
        if any(x["len"] >= SELF_SPAN_HIGH for x in own) or r["self_total"] >= SELF_TOTAL_MID:
            why.append(f"与本书第{','.join(str(m) for m in list(dict.fromkeys(x['other'] for x in own))[:3])}章重复{r['self_total']}字（最长{max([x['len'] for x in own] or [0])}字）")
            fix += [x["ours"] for x in own if x["len"] >= 20][:8]
        if body_hits.get(n):
            why += [w for w, _ in body_hits[n]]; fix += [c for _, c in body_hits[n] if c]
        if why:
            fix = sorted(dict.fromkeys(x.strip() for x in fix if x.strip()), key=len, reverse=True)
            fix = [x for i, x in enumerate(fix) if not any(FP.norm(x) in FP.norm(y) for y in fix[:i])]   # 去掉被更长片段包含的
            q[n] = {"why": why, "rewrite": fix[:12]}
    return q

def write_outputs(book, comp, refs, text_res, settings, lex, llmres, q, reuse):
    today = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    os.makedirs(f"{HERE}/state", exist_ok=True)
    state = {"book": book, "time": today.strftime("%Y-%m-%d %H:%M CST"), "text": text_res, "settings": settings,
             "structure_lexical": lex, "structure_llm": llmres, "queue": q, "reused": reuse}
    json.dump(state, open(f"{HERE}/state/{book}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump({"time": state["time"], "chapters": {str(k): v for k, v in q.items()}, "reused": [x["text"] for x in reuse]},
              open(f"{HERE}/state/queue_{book}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    title = {"datang": "《大唐：陛下别撤军，臣能打到扶桑》", "wuye": "《诡异小区升级版》"}[book]
    L = [f"# 原创性审查报告 {title}", "", f"- 扫描时间：{state['time']}；正文 {len(text_res)} 章；脚本 originality/scan.py（只读正文）",
         "- 参照库：" + "；".join(f"{refs[i['key']]['title']}（{refs[i['key']].get('chapters', 0)}章公开章节指纹）" if refs[i['key']].get('chapters') else f"{i['title']}（无免登录正文，仅简介/章名）" for i in comp[book]),
         f"- 阈值：竞品相同片段单段≥{EXACT_SPAN_HIGH}字或合计≥{EXACT_TOTAL_MID}字；句级相似 Dice≥{SENT_DICE_HIGH}（或≥{SENT_DICE_LOW}满3句）；本书跨章重复单段≥{SELF_SPAN_HIGH}字或合计≥{SELF_TOTAL_MID}字；竞品人名/独有设定出现在正文。超阈值进 originality/待修.{book}.md。",
         "- 说明：竞品原文不进仓库；表中“竞品位置”是竞品第几章第几句，本地 originality/refs_raw/ 可对照原文。", ""]
    L += [f"## 一、结论", "", f"- 进待修队列：{len(q)} 章" + (f"（{', '.join(str(n) for n in sorted(q)[:40])}{' …' if len(q) > 40 else ''}）" if q else ""),
          f"- 与竞品逐字相同片段（已滤掉类型套话和史料原文）：{sum(1 for r in text_res.values() for x in r['exact'])} 处，合计 {sum(r['exact_total'] for r in text_res.values())} 字",
          f"- 与竞品高相似句：{sum(len(r['sent']) for r in text_res.values())} 句",
          f"- 本书跨章重复（不含通知原文引用）：{sum(1 for r in text_res.values() if r['self_total'] >= SELF_TOTAL_MID or any(x['len'] >= SELF_SPAN_HIGH and not x['notice'] for x in r['self']))} 章超阈值",
          f"- 设定撞车：高 {sum(1 for s in settings if s['sev']=='高')} 项、中 {sum(1 for s in settings if s['sev']=='中')} 项、提示 {sum(1 for s in settings if s['sev']=='提示')} 项", ""]
    L += ["## 二、文本层", "", "### 与竞品相同/高相似", "", "| 章 | 类型 | 竞品 | 竞品位置 | 我方原句 |", "|---|---|---|---|---|"]
    for n, r in sorted(text_res.items()):
        for x in sorted(r["exact"], key=lambda x: -x["len"])[:5]:
            L.append(f"| {n} | 相同{x['len']}字 | {refs[x['ref']]['title']} | 第{x['ref_ch']}章 | {x['ours'][:80]} |")
        for x in sorted(r["sent"], key=lambda x: -x["dice"])[:5]:
            L.append(f"| {n} | 相似{x['dice']} | {refs[x['ref']]['title']} | 第{x['ref_ch']}章第{x['ref_sent']}句 | {x['ours'][:80]} |")
    L += ["", "### 本书跨章重复（前 40）", "", "| 章 | 重复合计 | 最长 | 与哪章 | 片段 |", "|---|---|---|---|---|"]
    rows = sorted(((n, r) for n, r in text_res.items() if r["self"]), key=lambda z: -max(x["len"] for x in z[1]["self"]))[:40]
    for n, r in rows:
        x = r["self"][0]
        L.append(f"| {n} | {r['self_total']} | {x['len']}{'（通知引用）' if x['notice'] else ''} | {x['other']} | {x['ours'][:70]} |")
    L += ["", f"### 多章复用的描写（≥16字、出现在≥{REUSE_MIN_CH}章，已写进提示词禁用）", ""]
    L += [f"- {x['text']}（{len(x['chapters'])}章：{','.join(map(str, x['chapters'][:10]))}）" for x in reuse[:25]] or ["- 无"]
    L += ["", "## 三、设定层（竞品人名/设定词在本书的命中）", "", "| 风险 | 竞品 | 类型 | 词 | 设定/细纲文件 | 正文章节 | 上下文 |", "|---|---|---|---|---|---|---|"]
    for s in sorted(settings, key=lambda s: ("高中提示".index(s["sev"]), s["ref"])):
        L.append(f"| {s['sev']} | {s['ref_title']} | {s['kind']} | {s['word']} | {'、'.join(f'{k}×{v}' for k, v in s['files'].items())[:80]} | {len(s['chapters'])}章 {','.join(map(str, s['chapters'][:8]))} | {s['ctx'][:50]} |")
    L += ["", "## 四、结构层", "", "### 字面初筛（竞品章名/简介/桥段的字面被细纲覆盖 ≥75%，已去掉史料里的人名地名，需人工看是否同一桥段）", "", "| 覆盖 | 竞品 | 竞品节点 | 我方章 | 我方细纲 |", "|---|---|---|---|---|"]
    for x in lex[:30]:
        L.append(f"| {x['cover']} | {refs[x['ref']]['title']} | {x['theirs'][:40]} | {x['n']} | {x['ours'][:70]} |")
    L += ["", "### 模型判定（免费模型；对照句已逐字核对，核对不过的丢弃）", ""]
    if llmres is None: L.append("- 本次未运行（加 --llm 才跑，需免费模型密钥；Actions 里跑）")
    else:
        for g in llmres:
            if "error" in g: L.append(f"- {g['group']}：调用失败 {g['error']}"); continue
            L.append(f"- **{g['group']}**：相似分 {g['score']}/10（{g.get('model')}）{g.get('note','')}；建议：{g.get('advice','')}")
            for x in g["pairs"]:
                L.append(f"  - 我方：“{x.get('ours')}” ↔ {x.get('ref')}：“{x.get('theirs')}”（{x.get('why','')}）")
    open(f"{HERE}/report_{book}.md", "w", encoding="utf-8").write("\n".join(L) + "\n")
    Q = [f"# 原创性待修队列 {title}", "", f"生成：{state['time']}（originality/scan.py）。不直接改正文：写作/复核流水线重写这些章时，提示词会自动带上下面的“必须换写法的句子”。处理完重新扫描，不再超阈值即自动出队。", ""]
    for n in sorted(q):
        Q.append(f"## 第{n}章\n- 原因：{'；'.join(q[n]['why'])}")
        for s in q[n]["rewrite"]: Q.append(f"  - 换写法：{s[:120]}")
    open(f"{HERE}/待修.{book}.md", "w", encoding="utf-8").write("\n".join(Q) + "\n")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--book", default="all"); ap.add_argument("--llm", action="store_true")
    ap.add_argument("--minutes", type=float, default=40)
    a = ap.parse_args()
    deadline = time.time() + a.minutes * 60
    comp, refs = load_refs(); pd = public_domain()
    for book in (["datang", "wuye"] if a.book == "all" else [a.book]):
        chs = chapters(book)
        if not chs: raise SystemExit(f"{book} 没有正文章节")
        t0 = time.time()
        tr = text_layer(book, chs, refs, pd); reuse = tr.pop("_reused")
        st = setting_layer(book, chs, comp)
        nodes = outline_nodes(book)
        lex = structure_lexical(book, comp, refs, nodes)
        lr = structure_llm(book, comp, refs, nodes, deadline) if a.llm else None
        q = queue_of(tr, st)
        write_outputs(book, comp, refs, tr, st, lex, lr, q, reuse)
        print(f"[{book}] {len(chs)}章 细纲节点{len(nodes)} 待修{len(q)}章 设定命中{len(st)}项 用时{int(time.time()-t0)}秒 → originality/report_{book}.md")

if __name__ == "__main__":
    main()
