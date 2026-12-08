#!/usr/bin/env python3
"""全书终审（2026-12-08）：申请番茄完本签约前的最后一道关（Lv0 整书只有 3 次审核机会）。
只读正文，复用各书现有零件，不另造检测规则：
  a 章数/章号连续/空章/字数（各书硬区间）/章首格式
  b 逐章现有质检：datang core.qc（输出门、禁用词、现代词、英文/星号/元信息、引号、结构与套路章末、去味指数）；
    wuye review.gates（check_chapter.sh 六件套 + qc.py 全部项）；两书再加 chapfmt 段落风格与章首格式
  c 修稿队列与待重修清单为空（datang work/state/repair、work/review/待重修.txt；wuye fixq.json、work/repair 草稿、复核未过门槛章）
  d 原创性：调用 originality/scan.py 的文本层+设定层在内存里全书重扫（不写 originality/ 下文件），竞品相关无高风险
  e 连贯性：读 continuity/ 台账与队列，无未解决“严重”问题，且台账覆盖每一章的当前文本（指纹一致）
  f wuye：阳寿账本逐章章后余额 ≥ book.json ledger.income.floor（6 个月），正文阳寿数字与账本一致（qc.ledger_issues/neg_issues）
  g research/精修清单.md 本书未处理（- [ ]）条目
  h 全书跨章重复：13 字片段（originality 同一算法）超阈值章、相邻章互抄、多章复用描写聚类
  i 关键章（前3章、各卷末章、第320章）免费模型按番茄编辑视角打分，低于阈值不通过（--llm 才跑，复用各书 work/llm.py 免费链）
输出 <书>/work/final/report.md 与 status.json（--range 试跑时输出到 <书>/work/final/trial/，永远不会是 READY）。
--enqueue：不通过的章送进各书现有修稿队列（datang work/state/repair/NNN.json，wuye work/review/fixq.json），
  终审送修每章最多 1 次（队列自身每章最多修 2 次，合计不超过 2 次修稿）；已送过的章不再送，列为“需人工决定”。
全部通过且是全书（1–320）才写 READY。脚本自检：跑前跑后正文指纹必须一致，否则退出码 4。
退出码：0 报告已生成；3 有检查项没能跑完（如免费模型全不可用），报告照写；4 正文被改动（不应发生）。
用法：python3 tools/final_review.py --book datang|wuye [--range 1-40] [--llm] [--enqueue]"""
import argparse, collections, datetime, hashlib, importlib, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import chapfmt

TITLES = {"datang": "大唐：陛下别撤军，臣能打到扶桑", "wuye": "诡异小区升级版"}
LAST = 320
SCORE_MIN, DIM_MIN = 8.0, 7      # i：四项均分 <8 或任一项 <7 → 不通过（Hark 12-08 提高：免费模型打分偏松）
ADJ_MIN = 40                     # h：相邻章（±1）非通知引用的重复合计 ≥40 字 → 相邻章互抄
FINAL_ENQ_MAX = 1                # 终审每章最多送修 1 次（队列自身最多修 2 次）

def now(): return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def rd(p, d=""):
    try: return open(p, encoding="utf-8").read()
    except FileNotFoundError: return d

def chapter_files(book):
    d = os.path.join(REPO, book, "novel", "chapters"); out = {}
    for f in os.listdir(d):
        m = re.match(r"第(\d{3})章\.md$", f)
        if m: out[int(m.group(1))] = os.path.join(d, f)
    return out

def snapshot(book):
    return {n: hashlib.md5(open(p, "rb").read()).hexdigest() for n, p in chapter_files(book).items()}

def body(t): return chapfmt.body_of(t)
def nchars(t): return len(re.sub(r"\s", "", body(t)))

def parse_nums(s):
    """“第82、89、96–98章”“第37–40章”→ 章号列表。"""
    out = []
    for m in re.finditer(r"第([\d、，,\-–—~至]+)章", s):
        for part in re.split(r"[、，,]", m.group(1)):
            r = re.split(r"[\-–—~至]", part)
            try:
                if len(r) == 2 and r[0] and r[1]: out += list(range(int(r[0]), int(r[1]) + 1))
                elif r[0]: out.append(int(r[0]))
            except ValueError: pass
    return out

# ---------------- 各书适配：只 import 本书模块（两书模块同名，不可同进程混用） ----------------
class Book:
    def __init__(self, book):
        self.book = book; self.root = os.path.join(REPO, book); self.W = os.path.join(self.root, "work")
        sys.path.insert(0, self.W)
        os.chdir(self.root)
        if book == "datang":
            import cfg, core
            core.LOG[0] = "/tmp/final_review_datang.log"   # 不写本书日志文件
            self.cfg, self.core = cfg, core
            self.hard = cfg.HARD; self.vols = [tuple(v) for v in cfg.VOLS]
        else:
            import autowrite as A
            A.LOG = "/tmp/final_review_wuye.log"
            import review as RV, qc, ledger as LG
            self.A, self.RV, self.qc, self.LG = A, RV, qc, LG
            self.hard = (A.CFG["chars_hard_min"], A.CFG["chars_hard_max"]); self.vols = [tuple(v) for v in A.CFG["vols"]]

    def chapter_qc(self, n, path, text):
        """b 项：现有质检，返回问题列表（不改文件）。"""
        P = []
        mid = [l.strip()[:20] for l in body(text).splitlines() if re.match(r"^\s*#*\s*第\s*\d+\s*章", l)]
        if mid: P.append(f"正文中间出现章标题行{len(mid)}处（如：{mid[0]}），多半是两稿拼接或重复稿，删去重复部分")
        if self.book == "datang":
            ok, probs, idx, _ = self.core.qc(text, n); P += probs
            b = body(text)
            if b.count("——") > 3: P.append(f"破折号{b.count('——')}处（旁白不用破折号）")
        else:
            g, idx, c = self.RV.gates(path); P += g
        if chapfmt.normalize(text) != text: P.append("章首/空行格式不规范（tools/chapfmt.py normalize 后不一致）")
        P += ["段落：" + x for x in chapfmt.para_issues(text)]
        return list(dict.fromkeys(P))

    def queues(self, rng):
        """c 项：返回 {章: [原因]}。"""
        out = collections.defaultdict(list); lo, hi = rng
        if self.book == "datang":
            d = os.path.join(self.W, "state", "repair")
            for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                m = re.match(r"(\d{3})\.json$", f)
                if not m or not lo <= int(m.group(1)) <= hi: continue
                try: j = json.load(open(os.path.join(d, f), encoding="utf-8"))
                except Exception: j = {}
                out[int(m.group(1))].append(f"待修队列（已修{j.get('rq', 0)}次）：{str(j.get('reason', ''))[:80]}")
            for l in rd(os.path.join(self.W, "review", "待重修.txt")).splitlines():
                m = re.match(r"第(\d+)章[:：](.*)", l.strip())
                if m and lo <= int(m.group(1)) <= hi: out[int(m.group(1))].append("待重修清单：" + m.group(2)[:80])
        else:
            QS = sys.modules.get("queue_status") or importlib.import_module("queue_status")
            for k, e in QS.fixq_load().items():
                if lo <= int(k) <= hi and not e.get("done"):
                    out[int(k)].append(f"修稿队列 fixq（已修{e.get('tries', 0)}次{'，次数已用完' if int(e.get('tries', 0)) >= QS.FIXQ_MAX else ''}）：{'；'.join(e.get('reasons', []))[:80]}")
            for n in range(lo, hi + 1):
                if os.path.exists(os.path.join(self.W, "repair", f"第{n:03d}章.md")): out[n].append("待修草稿未转正（work/repair）")
            for k in range(1, len(self.vols) + 1):
                for n_, rec in QS.review_state(k).items():
                    if lo <= int(n_) <= hi and rec.get("gates_after") and os.path.exists(os.path.join(self.root, "novel", "chapters", f"第{int(n_):03d}章.md")):
                        out[int(n_)].append("复核后仍未过门槛：" + "；".join(rec["gates_after"])[:80])
        return dict(out)

    def llm_json(self, prompt, tag, deadline):
        if self.book == "datang":
            os.environ["DATANG_DEADLINE"] = str(deadline)
            r = self.core.llm.generate(prompt, role="track", json_mode=True, deadline=deadline, tag=tag)
            return self.core.parse_json(r["text"], need=["总分"]), r["model"]
        import llm as L
        r = L.generate(prompt, role="track", json_mode=True, deadline=deadline, tag=tag)
        return self.RV.parse_json(r["text"]), r["model"]

    def unavailable(self):
        return self.core.llm.LLMUnavailable if self.book == "datang" else sys.modules["llm"].LLMUnavailable

# ---------------- 各检查项 ----------------
def item(name, ok, chapters=None, detail=None, done=True, note=""):
    return {"name": name, "pass": bool(ok) and done, "done": done, "chapters": sorted(set(chapters or [])), "detail": detail or {}, "note": note}

def check_a(B, files, texts, rng):
    lo, hi = rng; want = list(range(lo, hi + 1))
    missing = [n for n in want if n not in files]
    extra = sorted(n for n in files if n > LAST)
    empty = [n for n in want if n in texts and nchars(texts[n]) < 200]
    chars = {n: nchars(texts[n]) for n in want if n in texts}
    bad_len = [n for n, c in chars.items() if not B.hard[0] <= c <= B.hard[1] and n not in empty]
    bad_head = [n for n in want if n in texts and not re.match(rf"#\s*第{n}章\s+\S", texts[n])]
    full = rng == (1, LAST)
    cnt_ok = (len(files) == LAST and not extra) if full else True
    det = {"章数": len(files), "缺章": missing, "空章": empty, "字数越界": {n: chars[n] for n in bad_len}, "章首标题不符": bad_head,
           "多出的章": extra, "字数区间": list(B.hard), "总字数": sum(chars.values())}
    ok = cnt_ok and not (missing or empty or bad_len or bad_head)
    return item("a 章数/章号/空章/字数", ok, missing + empty + bad_len + bad_head, det,
                note=f"全书 {len(files)} 章" + ("" if full else f"（试跑范围 {lo}–{hi}，章数=320 不判）"))

def check_b(B, files, texts, rng):
    lo, hi = rng; bad = {}; cat = collections.Counter()
    for n in range(lo, hi + 1):
        if n not in texts: continue
        P = B.chapter_qc(n, files[n], texts[n])
        if P:
            bad[n] = P
            for x in P: cat[re.split(r"[：:（(0-9「“]", x, 1)[0][:14]] += 1
    return item("b 逐章质检", not bad, list(bad), {"问题章": bad, "问题分类计数": dict(cat.most_common())})

def check_c(B, rng):
    q = B.queues(rng)
    return item("c 修稿队列/待重修清单为空", not q, list(q), {"在队章": q})

_ORIG = {}
def orig_scan(book, files, texts, rng):
    if "tr" in _ORIG: return _ORIG
    sys.path.insert(0, os.path.join(REPO, "originality"))
    import scan as OS
    comp, refs = OS.load_refs(); pd = OS.public_domain()
    lo, hi = rng
    chs = [(n, files[n], texts[n]) for n in sorted(texts) if lo <= n <= hi]
    tr = OS.text_layer(book, chs, refs, pd); reuse = tr.pop("_reused")
    st = OS.setting_layer(book, chs, comp)
    _ORIG.update(OS=OS, refs=refs, tr=tr, reuse=reuse, st=st); return _ORIG

def check_d(B, files, texts, rng):
    o = orig_scan(B.book, files, texts, rng); OS = o["OS"]; bad = {}
    for n, r in o["tr"].items():
        why = []
        big = [x for x in r["exact"] if x["len"] >= OS.EXACT_SPAN_HIGH]
        if big or r["exact_total"] >= OS.EXACT_TOTAL_MID:
            why.append(f"与竞品相同片段合计{r['exact_total']}字（最长{max([x['len'] for x in r['exact']] or [0])}字）：" + "｜".join(x["ours"][:30] for x in r["exact"][:2]))
        hs = [x for x in r["sent"] if x["dice"] >= OS.SENT_DICE_HIGH]
        if hs or len(r["sent"]) >= 3: why.append(f"与竞品高相似句{len(r['sent'])}句：" + "｜".join(x["ours"][:30] for x in r["sent"][:2]))
        if why: bad[n] = why
    for s in o["st"]:
        if s["sev"] == "高":
            for n in s["chapters"]: bad.setdefault(n, []).append(f"出现竞品{s['ref_title']}的{s['kind']}“{s['word']}”")
    soft = sorted({(s["sev"], s["word"], s["ref_title"]) for s in o["st"] if s["sev"] != "高" and s["chapters"]})
    det = {"高风险章": bad, "竞品相同片段总字数": sum(r["exact_total"] for r in o["tr"].values()),
           "中/提示级设定词命中（不判不通过）": [f"{a}｜{b}｜{c}" for a, b, c in soft][:20],
           "已有原创性待修队列（originality/待修.*.md，含本书自重复）": [int(k) for k in json.load(open(os.path.join(REPO, "originality", "state", f"queue_{B.book}.json"), encoding="utf-8")).get("chapters", {}) if rng[0] <= int(k) <= rng[1]] if os.path.exists(os.path.join(REPO, "originality", "state", f"queue_{B.book}.json")) else []}
    return item("d 原创性（竞品）无高风险", not bad, list(bad), det, note="文本层+设定层在内存里按 originality/scan.py 同一算法与阈值重扫本次范围；结构层（细纲 vs 竞品，需模型）沿用 originality 每日扫描结果")

def check_e(B, texts, rng):
    sys.path.insert(0, os.path.join(REPO, "continuity"))
    CK = importlib.import_module("check")
    sp = os.path.join(REPO, "continuity", f"state_{B.book}.json"); qp = os.path.join(REPO, "continuity", "state", f"queue_{B.book}.json")
    if not os.path.exists(sp) or not os.path.exists(qp):
        return item("e 连贯性无未解决严重问题", False, [], {}, done=False, note="continuity 台账/队列不存在，先跑 continuity.yml")
    st = json.load(open(sp, encoding="utf-8")); q = json.load(open(qp, encoding="utf-8"))
    lo, hi = rng
    stale = [n for n in sorted(texts) if lo <= n <= hi and (st["chapters"].get(str(n), {}).get("fp") != CK.fp(texts[n]) or st["chapters"].get(str(n), {}).get("v") != CK.VERSION)]
    iss = [x for x in q.get("issues", []) if lo <= int(x["n"]) <= hi]
    sev = [x for x in iss if x["sev"] >= 3]; mid = [x for x in iss if x["sev"] == 2]
    det = {"严重": [f"第{x['n']}章 {x['kind']}：{x['desc'][:90]}" for x in sev], "中（进修稿队列，不判不通过）": [f"第{x['n']}章 {x['kind']}：{x['desc'][:60]}" for x in mid],
           "通顺类轻问题数": sum(1 for x in iss if x["kind"] == "通顺"), "台账未覆盖当前文本的章（需重抽）": stale,
           "待模型确认候选": q.get("pending", 0), "台账时间": q.get("at")}
    ok = not sev and not stale and not q.get("pending")
    return item("e 连贯性无未解决严重问题", ok, [x["n"] for x in sev] + stale, det,
                note="读 continuity/check.py 生成的台账与队列；全书终审的工作流会先跑一次 check.py 补抽新/被改章")

def check_f(B, texts, rng):
    if B.book != "wuye": return None
    L = B.LG.load(B.A.FACTS); C = B.A.CFG["ledger"]; floor = C["income"]["floor"]; start = C["start_lifespan_months"]
    lo, hi = rng; low, nole, txt = {}, [], {}
    for n in range(lo, hi + 1):
        if str(n) not in L["chapters"]: nole.append(n); continue
        b = start - B.LG.totals(L, n)
        if b < floor: low[n] = round(b, 1)
        if n in texts:
            P = B.qc.ledger_issues(texts[n], n, L) + B.qc.neg_issues(texts[n])
            if P: txt[n] = P
    ist = json.loads(rd(os.path.join(B.W, "income_state.json"), "{}"))
    bal = {n: round(start - B.LG.totals(L, n), 1) for n in (lo, hi) if str(n) in L["chapters"]}
    det = {"余额底线（月）": floor, "余额低于底线的章": low, "账本缺章": nole, "正文阳寿数字与账本不符": txt,
           "区间首尾章后余额": bal, "全书最低余额": round(min(start - B.LG.totals(L, int(k)) for k in L["chapters"]), 1) if L["chapters"] else None,
           "账本回填进度": {k: ist.get(k) for k in ("ledger_upto", "outline_upto", "done")}}
    ok = not (low or nole or txt) and (rng != (1, LAST) or ist.get("done"))
    return item("f 阳寿账本余额≥6且与正文一致", ok, list(low) + nole + list(txt), det)

def check_g(B, rng):
    t = rd(os.path.join(REPO, "research", "精修清单.md")); sec = None; items = []
    key = "大唐" if B.book == "datang" else "诡异小区"
    for l in t.splitlines():
        if l.startswith("### "): sec = l[4:]
        elif l.startswith("- [ ]") and sec and sec.startswith(key): items.append(l[6:].strip())
    lo, hi = rng
    inr = [x for x in items if any(lo <= n <= hi for n in parse_nums(x.split("｜")[0]))]
    nos = [x for x in items if not parse_nums(x.split("｜")[0])]
    ch = sorted({n for x in inr for n in parse_nums(x.split("｜")[0]) if lo <= n <= hi})
    full = rng == (1, LAST)
    bad = items if full else inr
    return item("g 精修清单未处理条目", not bad, ch, {"本书未处理总数": len(items), "本次范围内": len(inr), "不带章号（整卷类）": len(nos), "范围内条目（前15）": inr[:15]},
                note="以 research/精修清单.md 的“- [ ]”为准，做完改“- [x]”")

def check_h(B, files, texts, rng):
    o = orig_scan(B.book, files, texts, rng); OS = o["OS"]; bad, adj = {}, {}
    for n, r in o["tr"].items():
        own = [x for x in r["self"] if not x["notice"]]
        if any(x["len"] >= OS.SELF_SPAN_HIGH for x in own) or r["self_total"] >= OS.SELF_TOTAL_MID:
            bad[n] = f"与第{','.join(str(m) for m in list(dict.fromkeys(x['other'] for x in own))[:4])}章重复合计{r['self_total']}字（最长{max([x['len'] for x in own] or [0])}字）：{own[0]['ours'][:40] if own else ''}"
        near = collections.Counter()
        for x in own:
            if abs(x["other"] - n) == 1: near[x["other"]] += x["len"]
        for m, s in near.items():
            if s >= ADJ_MIN and (min(n, m), max(n, m)) not in adj: adj[(min(n, m), max(n, m))] = s
    clusters = [{"片段": x["text"][:40], "章数": len(x["chapters"]), "章": x["chapters"][:15]} for x in o["reuse"]][:20]
    ch = list(bad) + [b for _, b in adj]
    det = {"超阈值章（单段≥30字或合计≥250字，不含通知原文）": bad, "相邻章互抄（合计≥40字）": {f"{a}-{b}": s for (a, b), s in sorted(adj.items())},
           "多章复用描写聚类（≥16字、≥4章）": clusters}
    return item("h 全书跨章重复段落", not bad and not adj, ch, det, note="13 字片段比对（originality/fingerprint.py 同一算法）；相邻章互抄的送修后一章")

def key_chapters(B, rng):
    ks = {1, 2, 3, LAST} | {b for _, b in B.vols}
    return sorted(n for n in ks if rng[0] <= n <= rng[1])

def judge_prompt(B, n, text, prev_tail):
    vol = next((k for k, (a, b) in enumerate(B.vols, 1) if a <= n <= b), 0)
    role = "开篇章（读者决定追不追）" if n <= 3 else ("全书最终章（收束与满足感）" if n == LAST else f"第{vol}卷卷末章（卷高潮与下卷钩子）")
    return f"""你是番茄小说男频签约编辑，正在审《{TITLES[B.book]}》的完本签约稿。这是{role}：第{n}章。严格按番茄男频读者口味打分，只输出一个 JSON。
打分（1–10 整数，7=能签，8=好，9+=头部水平；有硬伤就给低分，不客气）：
- 开篇吸引力：前300字有没有钩子、冲突或悬念，读者会不会划走（非开篇章按“本章开头抓不抓人”打）
- 节奏：推进是否干脆，有无注水、原地打转、解释过多
- 爽点：有没有让读者爽的兑现（打脸、反转、收获、名场面），兑现是否到位
- 语言：通顺、口语化、画面感，有无 AI 腔（总结升华、排比空话、仿佛/不禁/一丝）
JSON 格式：{{"开篇吸引力":整数,"节奏":整数,"爽点":整数,"语言":整数,"总分":四项平均保留一位小数,"一句话评价":"…",
"修改意见":[{{"位置":"逐字引用原文一句","问题":"具体问题","改法":"具体怎么改"}}]}}  修改意见 3–6 条，必须具体到原句。
【上一章结尾】{prev_tail or '（无）'}
【本章正文】
{text}"""

def check_i(B, texts, rng, use_llm, minutes):
    ks = [n for n in key_chapters(B, rng) if n in texts]
    if not use_llm:
        return item("i 关键章编辑打分", False, [], {"关键章": ks}, done=False, note="未加 --llm，本项未跑（需免费模型密钥，在 Actions 里跑）")
    deadline = time.time() + minutes * 60; res, bad, fail = {}, {}, []
    for n in ks:
        prev = body(texts.get(n - 1, ""))[-600:]
        try:
            o, model = B.llm_json(judge_prompt(B, n, texts[n], prev), f"final_judge_{n}", deadline)
        except B.unavailable() as e:
            fail.append(n); res[n] = {"error": f"模型不可用：{e}"[:200]}; continue
        if not isinstance(o, dict):
            fail.append(n); res[n] = {"error": "JSON 解析失败"}; continue
        dims = {k: int(o.get(k) or 0) for k in ("开篇吸引力", "节奏", "爽点", "语言")}
        avg = round(sum(dims.values()) / 4, 1)
        adv = [x for x in (o.get("修改意见") or []) if isinstance(x, dict)][:6]
        res[n] = {"model": model, **dims, "均分": avg, "评价": str(o.get("一句话评价", ""))[:120], "修改意见": adv}
        if avg < SCORE_MIN or min(dims.values()) < DIM_MIN: bad[n] = res[n]
    return item("i 关键章编辑打分", not bad and not fail, list(bad), {"阈值": f"均分≥{SCORE_MIN} 且单项≥{DIM_MIN}", "关键章": ks, "结果": res, "未打出分的章": fail},
                done=not fail, note="复用本书 work/llm.py 免费模型链（role=track）")

# ---------------- 送修 ----------------
def enqueue(B, items, fdir):
    """不通过的章送进本书现有修稿队列。每章终审最多送 1 次，已在队列里且未修完的只追加原因、不重置次数。"""
    reasons = collections.defaultdict(list)
    for it in items:
        if not it or it["pass"] or not it["done"]: continue
        k = it["name"][0]
        if k == "b":
            for n, P in it["detail"]["问题章"].items(): reasons[int(n)].append("终审·质检：" + "；".join(P)[:600])
        elif k == "h":
            for n, s in it["detail"]["超阈值章（单段≥30字或合计≥250字，不含通知原文）"].items(): reasons[int(n)].append("终审·跨章重复：" + s + "（重复处换写法）")
            for ab, s in it["detail"]["相邻章互抄（合计≥40字）"].items(): reasons[int(ab.split("-")[1])].append(f"终审·相邻章互抄：与第{ab.split('-')[0]}章重复{s}字，本章重复处整段换写法")
        elif k == "i":
            for n in it["chapters"]:
                r = it["detail"]["结果"][n]
                reasons[n].append(f"终审·编辑打分（均分{r['均分']}，开篇{r['开篇吸引力']}/节奏{r['节奏']}/爽点{r['爽点']}/语言{r['语言']}）：" +
                                  "；".join(f"“{x.get('位置','')[:30]}”{x.get('问题','')}→{x.get('改法','')}" for x in r["修改意见"])[:900])
        elif k == "f":
            for n, P in it["detail"]["正文阳寿数字与账本不符"].items(): reasons[int(n)].append("终审·阳寿账：" + "；".join(P)[:400])
    lp = os.path.join(fdir, "enqueued.json"); log = json.loads(rd(lp, "{}"))
    sent, skipped, merged = [], [], []
    for n, rs in sorted(reasons.items()):
        reason = "；".join(rs)
        if int(log.get(str(n), {}).get("times", 0)) >= FINAL_ENQ_MAX:
            skipped.append(n); continue
        if B.book == "wuye":
            QS = sys.modules["queue_status"]; q = QS.fixq_load(); e = q.get(str(n))
            if e and not e.get("done") and int(e.get("tries", 0)) < QS.FIXQ_MAX:
                e["reasons"] = [r for r in e.get("reasons", []) if not r.startswith("终审")] + [reason]
                json.dump(q, open(QS.FIXQ, "w", encoding="utf-8"), ensure_ascii=False, indent=1); merged.append(n); continue
            QS.fixq_add(n, reason, draft=not os.path.exists(os.path.join(B.root, "novel", "chapters", f"第{n:03d}章.md")))
        else:
            p = os.path.join(B.W, "state", "repair", f"{n:03d}.json")
            if os.path.exists(p):
                d = json.load(open(p, encoding="utf-8"))
                if int(d.get("rq", 0)) < 2:
                    d["reason"] = re.sub(r"；?终审.*$", "", str(d.get("reason", ""))) + "；" + reason
                    open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False) + "\n"); merged.append(n); continue
            open(p, "w", encoding="utf-8").write(json.dumps({"n": n, "reason": reason, "at": now(), "rq": 0}, ensure_ascii=False) + "\n")
        log[str(n)] = {"times": int(log.get(str(n), {}).get("times", 0)) + 1, "at": now()}; sent.append(n)
    json.dump(log, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"送修": sent, "并入已在队列的章": merged, "终审送修次数已用完（需人工/Hark 决定）": skipped}

# ---------------- 报告 ----------------
def write_report(B, rng, items, fdir, enq, trial, t0):
    full = rng == (1, LAST)
    all_ok = all(it["pass"] for it in items if it)
    status = "READY" if (all_ok and full and not trial) else ("TRIAL" if trial else "NOT_READY")
    js = {"book": B.book, "title": TITLES[B.book], "at": now(), "range": list(rng), "status": status,
          "items": {it["name"][0]: {"name": it["name"], "pass": it["pass"], "done": it["done"], "chapters": it["chapters"], "count": len(it["chapters"]), "note": it["note"]} for it in items if it},
          "enqueue": enq, "seconds": int(time.time() - t0)}
    json.dump(js, open(os.path.join(fdir, "status.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    L = [f"# 全书终审 · 《{TITLES[B.book]}》（{now()} 北京时间，tools/final_review.py 生成）", "",
         f"- 范围：第{rng[0]}–{rng[1]}章{'（试跑，不判 READY，不送修）' if trial else ''}；结论：**{status}**；用时 {js['seconds']} 秒", "",
         "| 项 | 结果 | 不通过章数 | 章号（前30） | 说明 |", "|---|---|---|---|---|"]
    for it in items:
        if not it: continue
        r = "通过" if it["pass"] else ("未跑完" if not it["done"] else "不通过")
        L.append(f"| {it['name']} | {r} | {len(it['chapters'])} | {' '.join(map(str, it['chapters'][:30]))}{' …' if len(it['chapters']) > 30 else ''} | {it['note']} |")
    if enq: L += ["", "## 送修", "", "```", json.dumps(enq, ensure_ascii=False), "```"]
    for it in items:
        if not it: continue
        L += ["", f"## {it['name']}", ""]
        for k, v in it["detail"].items():
            if isinstance(v, dict) and v and all(isinstance(x, (list, dict)) for x in v.values()):
                L.append(f"- {k}：")
                for kk, vv in list(v.items())[:60]:
                    L.append(f"  - {kk}：{json.dumps(vv, ensure_ascii=False)[:700]}")
            else:
                L.append(f"- {k}：{json.dumps(v, ensure_ascii=False)[:1500]}")
    open(os.path.join(fdir, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    return status

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True, choices=["datang", "wuye"])
    ap.add_argument("--range", default="", help="试跑范围，如 1-40；留空=全书 1-320")
    ap.add_argument("--llm", action="store_true"); ap.add_argument("--enqueue", action="store_true")
    ap.add_argument("--minutes", type=int, default=40, help="i 项模型打分最多用几分钟")
    a = ap.parse_args(); t0 = time.time()
    rng = tuple(int(x) for x in a.range.split("-")) if a.range else (1, LAST)
    trial = rng != (1, LAST)
    if trial and a.enqueue: sys.exit("试跑（--range）不允许 --enqueue")
    before = snapshot(a.book)
    B = Book(a.book)
    fdir = os.path.join(B.W, "final", "trial") if trial else os.path.join(B.W, "final"); os.makedirs(fdir, exist_ok=True)
    files = chapter_files(a.book); texts = {n: rd(p) for n, p in files.items()}
    items = []
    for f in (lambda: check_a(B, files, texts, rng), lambda: check_b(B, files, texts, rng), lambda: check_c(B, rng),
              lambda: check_d(B, files, texts, rng), lambda: check_e(B, texts, rng), lambda: check_f(B, texts, rng),
              lambda: check_g(B, rng), lambda: check_h(B, files, texts, rng), lambda: check_i(B, texts, rng, a.llm, a.minutes)):
        it = f(); items.append(it)
        if it: print(f"[{a.book}] {it['name']}：{'通过' if it['pass'] else ('未跑完' if not it['done'] else '不通过')} {len(it['chapters'])}章 {it['chapters'][:20]}", flush=True)
    if snapshot(a.book) != before:
        print("正文在终审过程中被改动（不应发生），中止", file=sys.stderr); sys.exit(4)
    enq = enqueue(B, items, fdir) if a.enqueue else None
    status = write_report(B, rng, items, fdir, enq, trial, t0)
    print(f"[{a.book}] 结论 {status} → {os.path.relpath(os.path.join(fdir, 'report.md'), REPO)}")
    gh = os.getenv("GITHUB_STEP_SUMMARY")
    if gh: open(gh, "a", encoding="utf-8").write(rd(os.path.join(fdir, "report.md")).split("\n## ")[0] + "\n")
    if any(it and not it["done"] for it in items): sys.exit(3)

if __name__ == "__main__":
    main()
