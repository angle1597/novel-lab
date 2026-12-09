#!/usr/bin/env python3
"""wuye 队列状态（2026-12-08 体检加）：wuye.yml 的 prep/next 与 wuye-review.yml 共用，保证三处判断一致。
在仓库根目录或 wuye/ 下运行均可：python3 wuye/work/queue_status.py [--github]
输出：
  write_vols   还有“缺章且不在待精修队列”的卷（交给 wuye.yml 写）
  review_vols  还有活要复核的卷：待修草稿（修稿次数<3，或可重置重写）、未复核的定稿章、未复查的体检漏网章
  drafts       待修草稿总数；stuck 修满 3 次且重置次数用完、只能等人工的草稿数
规则：
  * 待精修.volK.txt 里每出现一次“N 草稿未收”算一次进队；work/repair/第NNN章.reset 记重置次数 r。
    进队次数 > r 才算“在队列里”（重置后 autowrite 会从头重写这一章，重写还不过会再进队一次）。
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # wuye/
N = lambda p: os.path.join(ROOT, p)
CFG = json.load(open(N("book.json"), encoding="utf-8"))
VOLS = CFG["vols"]
DRAFT_MAX, RESET_MAX = 3, 3  # 2026-12-09 Hark：20章卡在去味82-84，再从头重写一次
ORIG_MAX = 2   # 原创性待修章（originality/待修.wuye.md）每章最多按原创性修 2 次
sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "originality")); import prompt_hook as OH

def orig_pending(n, rec):
    """2026-12-08：第 n 章在原创性待修队列、复核记录里这一版还没换写法成功、次数没用完 → 要再复核修稿。"""
    s = OH.sig("wuye", n)
    return bool(s) and rec.get("orig_sig_done") != s and int(rec.get("orig_tries", 0)) < ORIG_MAX

FIXQ = os.path.join(ROOT, "work/review/fixq.json")   # 2026-12-08 修稿队列：账本回填改数字、对白漏引号、段落风格等，定稿章也要再修
FIXQ_MAX = 2

def fixq_load():
    try: return json.load(open(FIXQ, encoding="utf-8"))
    except Exception: return {}

def fixq_add(n, reason, draft=False):
    """把第 n 章加进修稿队列；已在队列里的合并原因、次数清零。draft=True 表示待修草稿（复核脚本据此再给它修稿次数）。"""
    q = fixq_load(); k = str(n); old = q.get(k) or {}
    rs = [r for r in old.get("reasons", []) if r.split("：")[0] != reason.split("：")[0]] + [reason]
    q[k] = {"reasons": rs, "tries": 0, "draft": bool(draft or old.get("draft"))}
    os.makedirs(os.path.dirname(FIXQ), exist_ok=True)
    json.dump(q, open(FIXQ, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def fixq_tick(n, fixed, note=""):
    q = fixq_load(); e = q.get(str(n))
    if not e: return
    e["tries"] = int(e.get("tries", 0)) + 1
    if fixed: e["done"] = True
    if note: e["note"] = note[:200]
    json.dump(q, open(FIXQ, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def fixq_pending(n):
    e = fixq_load().get(str(n))
    return bool(e) and not e.get("done") and int(e.get("tries", 0)) < FIXQ_MAX

sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "continuity")); import hook as CH

def cont_pending(n, rec):
    """2026-12-08：第 n 章在连贯性修稿队列（continuity/check.py 每小时生成，死人复活/重复事件/顺序冲突/读不通，带逐字原文），
    这一版问题单还没修成功、同一版修稿次数没用完 → 要再复核修稿。"""
    s = CH.sig("wuye", n)
    if not s or rec.get("cont_sig_done") == s: return False
    return not (rec.get("cont_sig") == s and int(rec.get("cont_tries", 0)) >= CH.MAX_TRIES)

def have(n): return os.path.exists(N(f"novel/chapters/第{n:03d}章.md"))
def draft(n): return os.path.exists(N(f"work/repair/第{n:03d}章.md"))

def resets(n):
    try: return int(open(N(f"work/repair/第{n:03d}章.reset"), encoding="utf-8").read().split()[0])
    except Exception: return 0

def enq_counts(k):
    c = {}
    try:
        for m in re.finditer(r"^\s*(\d+)\s+草稿未收", open(N(f"work/待精修.vol{k}.txt"), encoding="utf-8").read(), re.M):
            c[int(m.group(1))] = c.get(int(m.group(1)), 0) + 1
    except FileNotFoundError: pass
    return c

def queued(k):
    c = enq_counts(k)
    return {n for n, x in c.items() if x > resets(n)}

def review_state(k):
    try: return json.load(open(N(f"work/review/vol{k}.json"), encoding="utf-8"))
    except Exception: return {}

def leaks():
    try: return {int(x) for x in json.load(open(N("work/review/体检漏网.json"), encoding="utf-8"))}
    except Exception: return set()

def status():
    L = leaks(); out = {"write_vols": [], "review_vols": [], "drafts": 0, "stuck": 0, "accepted": 0, "unreviewed": 0, "leak_pending": 0, "orig_pending": 0}
    for k, (a, b) in enumerate(VOLS, 1):
        q = queued(k); st = review_state(k); need_w = need_r = False
        for n in range(a, b + 1):
            rec = st.get(str(n), {})
            if have(n):
                out["accepted"] += 1
                if orig_pending(n, rec): out["orig_pending"] += 1; need_r = True
                if cont_pending(n, rec): out["cont_pending"] = out.get("cont_pending", 0) + 1; need_r = True
                if fixq_pending(n): out["fixq_pending"] = out.get("fixq_pending", 0) + 1; need_r = True
                if not rec: out["unreviewed"] += 1; need_r = True
                elif n in L and not rec.get("light_rechecked"): out["leak_pending"] += 1; need_r = True
                elif rec.get("gates_after") and rec.get("tries", 1) < 3: need_r = True
            elif n in q and draft(n):
                out["drafts"] += 1
                if fixq_pending(n): need_r = True
                if rec.get("draft_tries", 0) < DRAFT_MAX or resets(n) < RESET_MAX: need_r = True
                else: out["stuck"] += 1
            elif n not in q:
                need_w = True
        if need_w: out["write_vols"].append(k)
        if need_r: out["review_vols"].append(k)
    return out

if __name__ == "__main__":
    s = status()
    if "--github" in sys.argv:
        print("vols=" + json.dumps(s["write_vols"])); print("rvols=" + json.dumps(s["review_vols"]))
        print(f"drafts={s['drafts']}\nstuck={s['stuck']}\naccepted={s['accepted']}\norig_pending={s['orig_pending']}")
    else:
        print(json.dumps(s, ensure_ascii=False))
