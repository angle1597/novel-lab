#!/usr/bin/env python3
"""2026-12-08：两书定稿章做格式体检，漏引号/段落风格不合的进各自修稿队列（交免费模型修，不由脚本改字）。
wuye → wuye/work/review/fixq.json（wuye-review 消化）；datang → datang/work/state/repair/NNN.json（datang-main 的 review/queue 消化）。
用法：python3 tools/fmt_enqueue.py [--dry]   打印每本入队章数。"""
import json, os, re, sys, datetime
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE); import chapfmt
sys.path.insert(0, os.path.join(REPO, "wuye", "work")); import queue_status as QS

def main(dry=False):
    now = (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
    res = {}
    for book in ("wuye", "datang"):
        d, fs = chapfmt.chapters(book); hit = []
        for f in fs:
            n = int(f[1:4]); t = open(os.path.join(d, f), encoding="utf-8").read()
            qi, pi = chapfmt.quote_issues(t), chapfmt.para_issues(t)
            if not (qi or pi): continue
            reason = "格式修稿（2026-12-08 用户反馈）：" + "；".join(qi + pi)
            hit.append((n, bool(qi), bool(pi)))
            if dry: continue
            if book == "wuye": QS.fixq_add(n, reason)
            else:
                p = os.path.join(REPO, "datang", "work", "state", "repair", f"{n:03d}.json")
                old = {}
                if os.path.exists(p):
                    try: old = json.load(open(p, encoding="utf-8"))
                    except Exception: old = {}
                r0 = str(old.get("reason", ""))
                r0 = re.sub(r"(；)?格式修稿（2026-12-08 用户反馈）：.*$", "", r0)
                json.dump({"n": n, "reason": (r0 + "；" if r0 else "") + reason, "at": now, "rq": 0}, open(p, "w", encoding="utf-8"), ensure_ascii=False)
                open(p, "a", encoding="utf-8").write("\n")
        res[book] = {"total": len(hit), "quote": sum(1 for x in hit if x[1]), "para": sum(1 for x in hit if x[2]), "chapters": [x[0] for x in hit]}
    return res

if __name__ == "__main__":
    r = main("--dry" in sys.argv)
    for b, v in r.items(): print(b, f"入队{v['total']}章（漏引号{v['quote']}、段落风格{v['para']}）：", " ".join(map(str, v["chapters"])))
