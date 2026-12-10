#!/usr/bin/env python3
"""自动监工·换模型族重写 1 次（2026-12-09）。supervisor.yml 的 alt job 调用，每个 job 一本书一卷：
  python3 supervisor/alt.py --book datang|wuye --vol K --minutes 45
只处理第一层在 supervisor/alt_grants.json 里批了、supervisor/alt_done.json 里还没结果的章。
LLM_PREFER（workflow 里设成 groq,zai,modelscope）让本次调用先走非 Gemini 族；门槛不降，过了才转正/替换。
每章结果写 alt_done.json（fixed、note、模型），下一步由 supervisor.py --settle 按决策表放行或清掉。
各书改稿全部复用书自己的函数（datang review.review_one；wuye review.repair/gates），这里不写任何改稿逻辑。"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, SUP, P, now_bj, jload, jsave

DONE = os.path.join(SUP, "alt_done.json")


def record(book, n, fixed, note):
    d = jload(DONE, {}); d[f"{book}:{n}"] = {"fixed": bool(fixed), "note": note[:300], "at": now_bj(), "prefer": os.getenv("LLM_PREFER", "")}
    jsave(DONE, d)
    print(f"[alt] {book} 第{n}章 {'通过' if fixed else '仍未过'}：{note[:120]}", flush=True)


def todo(book, vol):
    g = jload(os.path.join(SUP, "alt_grants.json"), {}); d = jload(DONE, {})
    return sorted((int(v["n"]), v) for k, v in g.items() if v["book"] == book and int(v["vol"]) == vol and k not in d)


def run_datang(vol, items, t_end):
    os.chdir(P("datang")); sys.path.insert(0, P("datang/work"))
    import cfg, core, review as R
    core.LOG[0] = P(f"datang/work/logs/review.vol{vol}.log")
    os.environ["DATANG_DEADLINE"] = str(t_end)
    sp, rp = f"{cfg.STATE}/review/vol{vol}.json", f"{cfg.STATE}/review/vol{vol}.md"
    st = json.loads(R.rd(sp) or "{}")
    for n, g in items:
        if time.time() > t_end - 8 * 60: print("[alt] 时间不够再做一章，留给下一轮"); break
        rpath = P(f"datang/work/state/repair/{n:03d}.json")
        if not os.path.exists(rpath): record("datang", n, True, "待修记录已不在（书自己修好了）"); continue
        d = json.loads(open(rpath, encoding="utf-8").read().strip().splitlines()[-1])
        rq = int(d.get("rq", 0)) + 1
        d["rq"] = rq; R.wr(f"{cfg.STATE}/repair/{n:03d}.json", json.dumps(d, ensure_ascii=False) + "\n")   # 先记次数，崩了也不会无限重来
        R.log(f"===== 监工换族重写 第{n}章（第{rq}次，LLM_PREFER={os.getenv('LLM_PREFER')}）：{str(d.get('reason',''))[:80]}")
        try:
            ok = R.review_one(n, vol, st, sp, rp, light=False, rq=rq, reason=str(d.get("reason", "")))
        except core.llm.LLMUnavailable as e:
            if "deadline" in str(e) and time.time() >= t_end - 60:   # 时间预算正常用完，不算失败；rq 已记，下一轮接着做
                print(f"[alt] 第{n}章做到 deadline 收工：{e}"); break
            raise
        fixed = ok and not os.path.exists(rpath)
        left = json.loads(open(rpath, encoding="utf-8").read().strip().splitlines()[-1]).get("reason", "") if os.path.exists(rpath) else ""
        record("datang", n, fixed, "换族重写后过质检" if fixed else ("审稿 JSON 失败" if not ok else left))


def run_wuye(vol, items, t_end):
    sys.path.insert(0, P("wuye/work"))
    import autowrite as A, queue_status as QS, review as R
    A.VOL = vol; A.LOG = A.N(f"work/review/review.vol{vol}.log"); os.environ["WUYE_DEADLINE"] = str(t_end)
    sp = A.N(f"work/review/vol{vol}.json")
    for n, g in items:
        if time.time() > t_end - 8 * 60: print("[alt] 时间不够再做一章，留给下一轮"); break
        st = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
        path, draft = A.N(f"novel/chapters/第{n:03d}章.md"), A.N(f"work/repair/第{n:03d}章.md")
        A.log(f"===== 监工换族重写 第{n}章（{g['kind']}，LLM_PREFER={os.getenv('LLM_PREFER')}）")
        if g["kind"] == "draft":
            if os.path.exists(path): record("wuye", n, True, "正文已存在（书自己转正了）"); continue
            if not os.path.exists(draft): record("wuye", n, False, "草稿不见了"); continue
            gg, idx, c = R.gates(draft)
            fixed, c, idx = R.repair(n, draft, [{"type": "门槛", "desc": x, "how": ""} for x in gg], c, adopt_better=True)
            left = R.gates(draft)[0]
            rec = st.get(str(n), {}); rec["alt_tried"] = now_bj(); st[str(n)] = rec
            if fixed and not left:
                os.replace(draft, path); line = f"第{n}章 监工换族重写后过门槛，转正（去味{idx}，{c}字）"
            else:
                line = f"第{n}章 监工换族重写仍未过：{'；'.join(left)[:120]}"
            json.dump(st, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            open(A.N(f"work/review/vol{vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章 监工换族")
            record("wuye", n, fixed and not left, line)
        else:   # fixq 修满上限的定稿章：按队列原因 + 门槛再修一次，新稿过全部门槛才替换（repair 内部保证）
            if not os.path.exists(path): record("wuye", n, False, "正文不见了"); continue
            fq = QS.fixq_load().get(str(n)) or {}
            if fq.get("done"): record("wuye", n, True, "修稿队列已标记完成"); continue
            gg, idx0, chars = R.gates(path)
            issues = [{"type": "修稿队列", "desc": x[:2000], "how": "按这条改，剧情、人物、章末不变"} for x in fq.get("reasons", [])] + \
                     [{"type": "门槛", "desc": x, "how": ""} for x in gg]
            fixed, c2, idx = R.repair(n, path, issues, chars)
            if fixed: QS.fixq_tick(n, True, "监工换族重写通过")
            line = f"第{n}章 监工换族重写修稿队列：{'已修' if fixed else '新稿未过门槛，原稿保留'}"
            open(A.N(f"work/review/vol{vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章 监工换族")
            record("wuye", n, fixed, line)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--book", required=True, choices=["datang", "wuye"])
    ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=45)
    a = ap.parse_args()
    if os.path.exists(P(a.book, "STOP")): print(f"{a.book}/STOP 存在，不做"); return
    items = todo(a.book, a.vol)
    print(f"[alt] {a.book} 卷{a.vol} 待换族重写：{[n for n, _ in items]}（LLM_PREFER={os.getenv('LLM_PREFER')}）")
    if not os.getenv("LLM_PREFER"): raise SystemExit("LLM_PREFER 没设，换族重写没有意义")
    t_end = time.time() + a.minutes * 60
    (run_datang if a.book == "datang" else run_wuye)(a.vol, items, t_end)


if __name__ == "__main__":
    main()
