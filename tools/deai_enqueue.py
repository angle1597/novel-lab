#!/usr/bin/env python3
"""去味+通顺体检入修稿队列（2026-12-08）。只入队，不改字、不设硬门槛；修稿交两书原有的复核流程（免费模型）。
入队条件（满足其一）：
  - 通顺规则有严重问题（章末截断、半句断段、乱码、人名残缺、引号不配对、叠字），或 continuity 缓存里模型抽到 ≥2 条通顺问题；
  - 人味分 < SCORE_MIN；
  - 明显模板句：翻案腔“不是…而是”≥2 处、叙述者点破主题、章末升华、情绪贴签。
每本书每次最多入队 --cap 章（通顺问题优先，再按人味分从低到高）。同一份正文（指纹不变）只入队一次，每章最多入队 MAX_TIMES 次。
wuye → wuye/work/review/fixq.json（wuye-review 消化）；datang → datang/work/state/repair/NNN.json（datang-main 的 review --queue 消化）。
状态（每卷一份，放在书自己目录里，跟着各书的提交走，避免并行 job 互相冲突）：
  datang/work/state/deai/volK.json，wuye/work/review/deai/volK.json。
接入：datang review.py --queue 每卷开跑前、wuye review.py 每卷开跑前调用 sync(book, k, cap)；也可手动全书跑。
用法：python3 tools/deai_enqueue.py [--book datang|wuye|all] [--cap 15] [--dry] [--report]"""
import argparse, datetime, hashlib, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import deai_metrics as DM, fluency as FL

PREFIX = "去味通顺修稿（2026-12-08）："
SCORE_MIN = 90
MAX_TIMES = 2
TEMPLATE = ("翻案腔", "主题点破", "章末升华", "情绪贴签")
def state_path(book, k):
    return os.path.join(REPO, book, "work", "state" if book == "datang" else "review", "deai", f"vol{k}.json")

def vols(book):
    if book == "datang":
        sys.path.insert(0, os.path.join(REPO, "datang", "work")); import cfg; return list(cfg.VOLS)
    return [tuple(v) for v in json.load(open(os.path.join(REPO, "wuye", "book.json"), encoding="utf-8"))["vols"]]
GUIDE = open(os.path.join(HERE, "deai_guide.md"), encoding="utf-8").read().strip()

def now(): return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def sig(t): return hashlib.sha1(t.encode("utf-8")).hexdigest()[:12]

def chapters(book):
    d = os.path.join(REPO, book, "novel", "chapters")
    return d, sorted(f for f in os.listdir(d) if re.fullmatch(r"第\d{3}章\.md", f))

def assess(text, n, book):
    dm = DM.analyze(text); fl = FL.check(text, n, book)
    tmpl = [h for h in dm["hits"] if h["name"] in TEMPLATE and (h["name"] != "翻案腔" or h["n"] >= 2)]
    flu_bad = bool(fl["severe"]) or len(fl["cont"]) >= 2
    why = []
    if flu_bad: why.append("通顺")
    if dm["score"] < SCORE_MIN: why.append(f"人味分{dm['score']}")
    if tmpl: why.append("模板句")
    return {"n": n, "score": dm["score"], "dm": dm, "fl": fl, "why": why, "flu_bad": flu_bad}

def reason_of(a):
    parts = [PREFIX + "通顺第一，再去模板腔。"]
    fb = FL.brief({"rules": a["fl"]["rules"], "llm": a["fl"]["llm"] + a["fl"]["cont"][:4]})
    if fb: parts.append("【通顺问题（逐条改通，最小改动）】\n" + fb)
    db = DM.brief(a["dm"], 1100)
    if db: parts.append("【AI腔清单（人味分" + str(a["score"]) + "，按改法改，别的地方不动）】\n" + db)
    return "\n".join(parts)

def no_worse(old, new, n, book, score=True):
    """修稿收稿前的保护：通顺规则问题不许变多；score=True（去味通顺修稿）时人味分也不许掉超过2分。返回 (ok, 说明)。"""
    o_f = len(FL.rules(old, book)); n_f = len(FL.rules(new, book))
    o_s = DM.analyze(old)["score"]; n_s = DM.analyze(new)["score"]
    ok = n_f <= o_f and (not score or n_s >= o_s - 2)
    return ok, f"通顺规则问题{o_f}→{n_f}，人味分{o_s}→{n_s}"

def enqueue(book, n, reason):
    if book == "wuye":
        sys.path.insert(0, os.path.join(REPO, "wuye", "work")); import queue_status as QS
        QS.fixq_add(n, reason); return
    p = os.path.join(REPO, "datang", "work", "state", "repair", f"{n:03d}.json")
    old = {}
    if os.path.exists(p):
        try: old = json.load(open(p, encoding="utf-8"))
        except Exception: old = {}
    r0 = re.sub(r"(；)?" + re.escape(PREFIX) + r".*$", "", str(old.get("reason", "")), flags=re.S)
    json.dump({"n": n, "reason": (r0 + "；" if r0 else "") + reason, "at": now(), "rq": 0}, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    open(p, "a", encoding="utf-8").write("\n")

def sync(book, k, cap=6, dry=False, report=False):
    """第 k 卷：体检、挑出最该修的 cap 章入队、记状态。返回 (入队章号, 本卷体检结果)。"""
    lo, hi = vols(book)[k - 1]; sp = state_path(book, k)
    S = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    d, fs = chapters(book); cand = []; allr = []
    for f in fs:
        n = int(f[1:4])
        if not lo <= n <= hi: continue
        t = open(os.path.join(d, f), encoding="utf-8").read(); r = assess(t, n, book); allr.append(r)
        e = S.get(str(n), {})
        if not r["why"] or e.get("sig") == sig(t) or int(e.get("times", 0)) >= MAX_TIMES: continue
        cand.append((r, t))
    cand.sort(key=lambda x: (not x[0]["flu_bad"], x[0]["score"]))
    pick = cand[:cap]
    if report or dry:
        sc = [r["score"] for r in allr] or [0]
        print(f"{book} 卷{k}：{len(allr)}章 人味分均值{sum(sc)/len(sc):.1f} 最低{min(sc)}；通顺严重{sum(1 for r in allr if r['fl']['severe'])}章；"
              f"符合入队{len(cand)}章，本次入队{len(pick)}章：" + " ".join(f"{r['n']}({'/'.join(r['why'])})" for r, _ in pick))
    if dry: return [r["n"] for r, _ in pick], allr
    for r, t in pick:
        enqueue(book, r["n"], reason_of(r))
        e = S.setdefault(str(r["n"]), {}); e.update(sig=sig(t), times=int(e.get("times", 0)) + 1, at=now(), why=r["why"], score=r["score"])
    os.makedirs(os.path.dirname(sp), exist_ok=True)
    json.dump(S, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return [r["n"] for r, _ in pick], allr

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--book", default="all"); ap.add_argument("--cap", type=int, default=6)
    ap.add_argument("--dry", action="store_true"); ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    for book in (["datang", "wuye"] if a.book == "all" else [a.book]):
        for k in range(1, len(vols(book)) + 1): sync(book, k, a.cap, a.dry, a.report)

if __name__ == "__main__":
    main()
