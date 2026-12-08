#!/usr/bin/env python3
"""开篇改写评测（2026-12-08，读者反馈 wuye 第1章开头太长、太AI）。正文不动，只写 results/opening-rewrite/<书>/。
--rewrite：对指定章（默认1–3）各让免费模型按 <书>/work/prompts/opening_rules.md 生成 K 个候选（三种开篇策略），
  每稿测：tools/deai_metrics.py 人味分/AI腔命中、tools/fluency.py 通顺规则问题、本书原质检（final_review 的 b 项：
  wuye review.gates=check_chapter.sh 六件套+qc.py；datang core.qc；两书再加 chapfmt 段落/章首）、开篇规则体检
  （首段类型、首句对白前字数、开头连续无对白段数、核心异常首现位置、前300字比喻/身体反应词、前1500字段长合规率）、
  final_review 编辑打分（开篇吸引力/节奏/爽点/语言，同一提示，每稿打 J 次取均值）。
  选最佳：过原质检、通顺规则问题不多于原稿、字数≥原稿90%、开篇吸引力均值≥原稿+1；同条件按开篇吸引力、四项均分排序。
不加 --rewrite：只给原稿打分体检（datang 用）。
用法（仓库根）：python3 tools/opening_rewrite.py --book wuye|datang [--chapters 1,2,3] [--rewrite] [--k 3] [--judge 2] [--minutes 40]
退出码：0 报告已写；3 有章没打出分或候选全部生成失败（报告照写，失败显性）。"""
import argparse, concurrent.futures as CF, hashlib, json, os, re, sys, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import deai_metrics as DM, fluency as FL, final_review as FR

HOOK_WORDS = {"wuye": ["阳寿", "规则", "盖章", "公章", "「"], "datang": ["账本", "算", "军令", "逃兵", "斩"]}
SIMILE = re.compile(r"仿佛|好像|如同|宛如|犹如|像是|像个|像一|似的|一般")
BODYEMO = re.compile(r"指节发白|指关节[^，。]{0,6}发白|胸口发[闷紧]|喉咙发[紧干]|心头一[紧沉]|心脏[^，。]{0,4}[缩跳]|后背发凉|头皮发麻|翻江倒海|寒意|攥紧|咬紧牙")
# 2026-12-08 用户觉得第1章原稿写得挺好：三种写法都以保留原稿句子和细节质感为前提，只提前冲突/核心异常、压缩开头连续描写
STRAT = {
    1: "写法A·对白先行：把原稿里已有的那句对手逼人的对白（或语音）挪到第一句，原稿开头的细节（咖啡渍、投票结果、记账册算式等）压成短句跟在对白后面，句子尽量沿用原稿。",
    2: "写法B·动作先行：第一句用原稿里已有的对抗性动作（被泼、被逼、被打断），原稿细节保留并压短，嵌进动作和对白之间，句子尽量沿用原稿。",
    3: "写法C·最小改动：保持原稿场景顺序和九成以上原句，只把开头连续的环境/感官段合并压缩、把第一句换成动作或对白、把核心异常提前到规定字数以内。",
}

def nz(s): return re.sub(r"\s", "", s)

def head300(text):
    """前300个非空白字，保留分段（段间用 ／）。"""
    out, c = [], 0
    for p in FL.paras(text):
        q = nz(p); out.append(q[:300 - c]); c += len(q)
        if c >= 300: break
    return "／".join(out)

def open_diag(text, book, n):
    ps = FL.paras(text); b = nz(FL.body_of(text))
    first = ps[0] if ps else ""
    fq = b.find("“")
    lead = 0
    for p in ps:
        if "“" in p: break
        lead += 1
    hook = min([i for i in (b.find(w) for w in HOOK_WORDS[book]) if i >= 0] or [-1])
    head300 = b[:300]; head1500 = b[:1500]
    L, acc = 0, []
    for p in ps:
        if L >= 1500: break
        if "“" not in p: acc.append(len(nz(p)) <= 50)   # 2026-12-08 晚：番茄长篇排版，叙事段≤50字算合规
        L += len(nz(p))
    return {"首段": ("对白" if first.startswith("“") else "叙述") + "：" + nz(first)[:30],
            "首句对白前字数": fq, "开头连续无对白段数": lead, "核心异常词首现位置": hook,
            "前300字比喻": len(SIMILE.findall(head300)), "前1500字比喻": len(SIMILE.findall(head1500)),
            "前1500字身体反应词": len(BODYEMO.findall(head1500)),
            "前1500字叙事段长合规率": round(sum(acc) / len(acc), 2) if acc else None}

def measure(B, book, n, path, text):
    dm = DM.analyze(text); fl = FL.rules(text, book)
    return {"chars": len(nz(FL.body_of(text))), "人味分": dm["score"], "AI腔命中": sum(h["n"] for h in dm["hits"]),
            "AI腔类": [h["name"] for h in dm["hits"]], "通顺规则问题": len(fl), "通顺明细": [f"{x['kind']}：{x['quote'][:30]}" for x in fl][:8],
            "原质检": B.chapter_qc(n, path, text), "开篇体检": open_diag(text, book, n)}

def judge(B, n, text, prev, J, deadline):
    rs, errs = [], []
    for j in range(J):
        try:
            o, model = B.llm_json(FR.judge_prompt(B, n, text, prev) + ("\n（独立复评，不参考任何此前评分）" if j else ""), f"open_judge_{n}_{j}", deadline)
            if not isinstance(o, dict): errs.append("JSON 解析失败"); continue
            d = {k: int(o.get(k) or 0) for k in ("开篇吸引力", "节奏", "爽点", "语言")}
            if min(d.values()) <= 0: errs.append("缺分项"); continue
            rs.append({**d, "model": model, "评价": str(o.get("一句话评价", ""))[:120],
                       "意见": [f"“{str(x.get('位置',''))[:30]}”{x.get('问题','')}→{x.get('改法','')}"[:160] for x in (o.get("修改意见") or []) if isinstance(x, dict)][:4]})
        except BaseException as e:
            errs.append(f"{type(e).__name__}: {e}"[:160])
    if not rs: return {"error": "；".join(errs) or "无结果"}
    avg = {k: round(sum(r[k] for r in rs) / len(rs), 2) for k in ("开篇吸引力", "节奏", "爽点", "语言")}
    avg["均分"] = round(sum(avg.values()) / 4, 2)
    return {**avg, "次数": len(rs), "models": [r["model"] for r in rs], "评价": [r["评价"] for r in rs], "意见": rs[0]["意见"], "errors": errs}

def rewrite_prompt(B, n, text, title, strat, prev):
    A = B.A; c = len(nz(FL.body_of(text)))
    return f"""你是番茄男频网文的主笔（{A.GENRE}）。读者反馈：本书开篇“开头描述太长、钩子出得太晚”；作者本人认为原稿文笔和细节很好。按【黄金三章开篇规则】改第{n}章：保留原稿的细节质感和大部分原句、文风不变，只把冲突和核心异常提前、把开头连续描写压缩。这是对比参考稿。
输出完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明、小标题、分割线、思考过程，不写书名，不用英文。
{A.rd("work/prompts/opening_rules.md").strip()}
【本稿采用的开篇写法】{strat}
硬性要求：
- 正文不少于{int(c * 0.92)}字（原稿约{c}字），不超过{A.CHMAX}字。删掉的描写用对白交锋和具体动作补回，不灌水、不总结。
- 人物、事实、设定、通知/规则原文、阳寿数字、章末最后一幕都不改；只改顺序松紧和描写多少。
- 对话用中文全角引号“”；通知原文用「」括起单独成段；旁白不用破折号；不用冒号引出解释；不用markdown。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 分段按番茄长篇手机排版（research/番茄排版规范.md）：基本一句一段，叙事段一般不超过50字、最长不超过100字，几个很短的句子可以两三句并一段，段长错落；台词单独成段，换人换段，“某某说”和他的台词同段；爽点、反转、悬念句单独成段；只在句号/问号/叹号处分段，不在逗号处断行；不要为了分段把句子写成三五字的碎句，句子本身照常长短交错；全章不重复同一句；章末不用套路悬念句。
- 【本章阳寿账（脚本给定，正文写沈一花/扣/回填多少阳寿只能用这些数）】{A.ledger_brief(n)}
{A.ANTI_COPY}
【本章细纲（剧情以此和原稿为准）】\n{A.outline_of(n) or '（缺）'}
【上一章结尾】\n{prev or '（本章是开篇）'}
【原稿】\n{text}"""

def gen_candidate(B, n, i, text, title, prev, out_d, deadline):
    A = B.A; c0 = len(nz(FL.body_of(text))); why = ""
    for t in range(2):
        if time.time() > deadline: return None, "到时间"
        p = rewrite_prompt(B, n, text, title, STRAT[i], prev) + (f"\n\n【上一次输出不合格：{why}。这次必须满足。】" if why else "")
        try:
            new = A.gen_gated(p, f"open{n}c{i}t{t}", n, title)
        except BaseException as e:
            return None, f"模型调用失败：{type(e).__name__} {e}"[:200]
        if not new: why = "输出门三次退回"; continue
        c = len(nz(FL.body_of(new)))
        if c < c0 * 0.9: why = f"字数{c}，不到原稿{c0}的90%"; continue
        path = os.path.join(out_d, f"第{n:03d}章.c{i}.md"); open(path, "w", encoding="utf-8").write(new)
        return path, ""
    return None, why

def run(a):
    t0 = time.time(); deadline = t0 + a.minutes * 60
    os.environ["WUYE_DEADLINE"] = os.environ["DATANG_DEADLINE"] = str(deadline)
    B = FR.Book(a.book)          # chdir 到 <书>/，import 本书模块
    out_d = os.path.join(REPO, "results", "opening-rewrite", a.book); os.makedirs(out_d, exist_ok=True)
    chs = [int(x) for x in a.chapters.split(",") if x.strip()]
    files = FR.chapter_files(a.book); before = FR.snapshot(a.book)
    data = {"book": a.book, "rewrite": a.rewrite, "k": a.k, "judge_times": a.judge, "at": FR.now(), "chapters": {}}
    texts = {n: open(files[n], encoding="utf-8").read() for n in chs}
    prevs = {n: FR.body(open(files[n - 1], encoding="utf-8").read())[-600:] if n - 1 in files else "" for n in chs}
    if a.rewrite:
        B.A.LOG = "/tmp/opening_rewrite.log"; B.A.VOL = 1
        os.makedirs(B.A.N("work/tmp"), exist_ok=True)
    pool = CF.ThreadPoolExecutor(max_workers=a.workers)
    # 1 原稿打分 + 候选生成并行
    jf = {n: pool.submit(judge, B, n, texts[n], prevs[n], a.judge, deadline) for n in chs}
    gf = {}
    if a.rewrite:
        for n in chs:
            title = (re.match(r"#\s*第\d+章\s*(.*)", texts[n]) or [None, ""])[1].strip()
            prev_long = FR.body(open(files[n - 1], encoding="utf-8").read())[-1200:] if n - 1 in files else ""
            for i in range(1, a.k + 1):
                gf[(n, i)] = pool.submit(gen_candidate, B, n, i, texts[n], title, prev_long, out_d, deadline)
    for n in chs:
        R = data["chapters"][str(n)] = {"orig": measure(B, a.book, n, files[n], texts[n])}
        R["orig"]["judge"] = jf[n].result()
        R["orig"]["head300"] = head300(texts[n])
        print(f"[{a.book}] 第{n}章原稿：{json.dumps({k: R['orig'][k] for k in ('人味分','通顺规则问题','原质检')}, ensure_ascii=False)} 打分 {R['orig']['judge']}", flush=True)
    # 2 候选：测量 + 打分
    cj = {}
    for (n, i), f in gf.items():
        path, why = f.result()
        rec = data["chapters"][str(n)].setdefault("cands", {}).setdefault(str(i), {"strategy": STRAT[i][:12]})
        if not path: rec["error"] = why; print(f"[{a.book}] 第{n}章候选{i}失败：{why}", flush=True); continue
        t = open(path, encoding="utf-8").read()
        rec.update(measure(B, a.book, n, path, t)); rec["file"] = os.path.relpath(path, REPO); rec["head300"] = head300(t)
        cj[(n, i)] = pool.submit(judge, B, n, t, prevs[n], a.judge, deadline)
    for (n, i), f in cj.items():
        data["chapters"][str(n)]["cands"][str(i)]["judge"] = f.result()
    pool.shutdown(wait=True)
    # 3 选最佳
    for n in chs:
        R = data["chapters"][str(n)]; o = R["orig"]; oj = o["judge"].get("开篇吸引力")
        best, why_not = None, {}
        for i, c in (R.get("cands") or {}).items():
            if c.get("error"): why_not[i] = c["error"]; continue
            cj_ = c.get("judge", {}); W = []
            if c["原质检"]: W.append("未过原质检：" + "；".join(c["原质检"])[:120])
            if c["通顺规则问题"] > o["通顺规则问题"]: W.append(f"通顺规则问题 {o['通顺规则问题']}→{c['通顺规则问题']}")
            if c["chars"] < o["chars"] * 0.9: W.append(f"字数 {c['chars']} <原稿90%")
            if cj_.get("error") or oj is None: W.append("没打出分")
            elif cj_["开篇吸引力"] < oj + 1: W.append(f"开篇吸引力 {oj}→{cj_['开篇吸引力']}，没高出1分")
            c["eligible"] = not W; c["not_eligible_why"] = W
            if not W and (best is None or (cj_["开篇吸引力"], cj_["均分"]) > (R["cands"][best]["judge"]["开篇吸引力"], R["cands"][best]["judge"]["均分"])): best = i
        R["best"] = best
        if a.rewrite and best is None:
            scored = [(c.get("judge", {}).get("开篇吸引力", 0), c.get("judge", {}).get("均分", 0), i) for i, c in (R.get("cands") or {}).items() if not c.get("error") and not c.get("judge", {}).get("error")]
            R["closest"] = max(scored)[2] if scored else None
        if best:
            src = os.path.join(REPO, R["cands"][best]["file"]); dst = os.path.join(out_d, f"第{n:03d}章.best.md")
            open(dst, "w", encoding="utf-8").write(open(src, encoding="utf-8").read())
    if FR.snapshot(a.book) != before: print("正文被改动（不应发生），中止", file=sys.stderr); sys.exit(4)
    json.dump(data, open(os.path.join(out_d, "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    report(data, out_d)
    fail = [n for n in chs if data["chapters"][str(n)]["orig"]["judge"].get("error")]
    if a.rewrite: fail += [n for n in chs if not any(not c.get("error") for c in (data["chapters"][str(n)].get("cands") or {}).values())]
    if fail: print(f"有章没打出分或候选全失败：{sorted(set(fail))}", file=sys.stderr); sys.exit(3)

def jtxt(j):
    if not j or j.get("error"): return f"未打出分（{(j or {}).get('error','')[:40]}）"
    return f"开篇{j['开篇吸引力']}/节奏{j['节奏']}/爽点{j['爽点']}/语言{j['语言']}，均分{j['均分']}（{j['次数']}次）"

def report(d, out_d):
    L = [f"# 开篇改写评测：{FR.TITLES[d['book']]}（{d['book']}）", "", f"生成于 {d['at']}（北京时间）。正文未动。"
         + ("每章免费模型按 work/prompts/opening_rules.md 生成候选；" if d["rewrite"] else "只评估原稿，不改写；")
         + f"编辑打分用 tools/final_review.py 同一提示，每稿打 {d['judge_times']} 次取均值。",
         "候选只作对比参考，正文不替换（用户 12-08 决定）。选最佳条件：过本书原质检、通顺规则问题不多于原稿、字数≥原稿90%、开篇吸引力均值≥原稿+1。", ""]
    for n, R in sorted(d["chapters"].items(), key=lambda x: int(x[0])):
        o = R["orig"]; L += [f"## 第{n}章", "", "| 稿 | 字数 | 编辑打分 | 人味分 | AI腔命中 | 通顺规则 | 原质检 | 首段 | 首句对白前字数 | 开头无对白段 | 异常词首现 | 前300字比喻 | 前1500字身体反应 | 前1500段长合规 |",
                             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        def row(name, x):
            g = x["开篇体检"]
            return (f"| {name} | {x['chars']} | {jtxt(x.get('judge'))} | {x['人味分']} | {x['AI腔命中']} | {x['通顺规则问题']} | "
                    f"{'通过' if not x['原质检'] else '不过：' + '；'.join(x['原质检'])[:60]} | {g['首段']} | {g['首句对白前字数']} | {g['开头连续无对白段数']} | "
                    f"{g['核心异常词首现位置']} | {g['前300字比喻']} | {g['前1500字身体反应词']} | {g['前1500字叙事段长合规率']} |")
        L.append(row("原稿", o))
        for i, c in sorted((R.get("cands") or {}).items()):
            L.append(row(f"候选{i}{'★' if R.get('best') == i else ''}", c) if not c.get("error") else f"| 候选{i} | 生成失败：{c['error'][:80]} |" + " |" * 12)
        L.append("")
        if o.get("judge", {}).get("评价"): L += [f"- 原稿编辑评价：{'｜'.join(o['judge']['评价'])}", f"- 原稿编辑意见：{'；'.join(o['judge'].get('意见', []))[:400]}"]
        for i, c in sorted((R.get("cands") or {}).items()):
            if c.get("not_eligible_why"): L.append(f"- 候选{i}未入选：{'；'.join(c['not_eligible_why'])}")
        if d["rewrite"]:
            L.append(f"- 结论（仅参考，正文不替换）：{'最佳候选' + R['best'] + '（另存 第%03d章.best.md）' % int(n) if R.get('best') else '没有候选满足全部条件，正文不建议替换' + ('；最接近的是候选' + str(R.get('closest')) if R.get('closest') else '')}")
        L += ["", "**原稿前300字**", "", "> " + o["head300"], ""]
        show = R.get("best") or R.get("closest")
        if show and (R.get("cands") or {}).get(show, {}).get("head300"):
            L += [f"**候选{show}前300字**", "", "> " + R["cands"][show]["head300"], ""]
    open(os.path.join(out_d, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))
    gh = os.getenv("GITHUB_STEP_SUMMARY")
    if gh: open(gh, "a", encoding="utf-8").write("\n".join(L) + "\n")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--book", required=True); ap.add_argument("--chapters", default="1,2,3")
    ap.add_argument("--rewrite", action="store_true"); ap.add_argument("--k", type=int, default=3); ap.add_argument("--judge", type=int, default=2)
    ap.add_argument("--minutes", type=int, default=40); ap.add_argument("--workers", type=int, default=4)
    run(ap.parse_args())
