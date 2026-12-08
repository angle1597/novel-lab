#!/usr/bin/env python3
"""去味通顺修稿试跑（2026-12-08）：每本书挑 N 章，用新提示词（问题单 + tools/deai_guide.md）走一遍各书原有的修稿函数，
只把修后稿写到 results/deai-trial/<书>/，不改正文。前后对比：人味分、AI腔命中数、humanizer 去味指数、通顺规则问题数、
免费模型通顺抽查问题数（同一随机种子抽段）、各书原有收稿门槛是否通过、no_worse 保护是否通过（=流水线会不会采用）。
用法（仓库根目录）：python3 tools/deai_trial.py --book datang|wuye [--n 10] [--chapters 20,74,...] [--minutes 150]"""
import argparse, json, os, re, subprocess, sys, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import deai_metrics as DM, fluency as FL, deai_enqueue as DE

def hz_index(path):
    try:
        r = subprocess.run(["node", os.path.join(REPO, "refs/humanizer-novel/engine/cli.js"), path, "--model", "claude"], capture_output=True, text=True, timeout=120)
        return int(json.loads(r.stdout).get("index") or 0)
    except Exception:
        return -1

def measure(text, n, book, path, llm=True):
    dm = DM.analyze(text); fl = FL.check(text, n, book, use_llm=False)
    out = {"score": dm["score"], "hits": sum(h["n"] for h in dm["hits"]), "hit_kinds": [h["name"] for h in dm["hits"]],
           "hz": hz_index(path), "flu_rules": len(fl["rules"]), "flu_llm": None, "chars": dm["chars"]}
    if llm:
        try: L, m = FL.llm_check(text, n, book, k=2, seed=n); out["flu_llm"] = len(L); out["flu_llm_items"] = L; out["flu_model"] = m
        except Exception as e: out["flu_llm_err"] = str(e)[:200]
    return out

def pick(book, k):
    allr = []
    for v in range(1, len(DE.vols(book)) + 1):
        _, rs = DE.sync(book, v, 0, dry=True)
        allr += [r for r in rs if r["why"]]
    allr.sort(key=lambda r: (not r["flu_bad"], r["score"]))
    flu = [r for r in allr if r["flu_bad"]][: k // 2]
    rest = [r for r in allr if not r["flu_bad"]][: k - len(flu)]
    return [r["n"] for r in flu + rest]

def gen_datang(n, text, reason):
    os.chdir(os.path.join(REPO, "datang")); sys.path.insert(0, os.path.join(REPO, "datang", "work"))
    import cfg, core, ops
    title = core.title_of(n); ol = core.outline_of(n) or ""
    issues = [{"type": "去味通顺", "desc": reason, "how": "通顺问题逐条改通；AI腔按清单里的改法改；剧情、人物、对白内容不变"}]
    t2 = ops.edit_full(n, text, title, "按问题单修改：\n" + json.dumps(issues, ensure_ascii=False, indent=1)[:5000], f"trial{n}", ol)
    if not t2: return None, ["修稿输出被输出门拦下或缩水"]
    if core.count_chars(t2) < cfg.TARGET[0]: t2 = ops.extend(n, t2, title, ol, f"trial{n}")
    if core.count_chars(t2) > cfg.TARGET[1]: t2 = ops.compress(n, t2, title, f"trial{n}")
    ok, probs, idx, hz = core.qc(t2, n)
    return t2, probs

def gen_wuye(n, text, reason):
    os.chdir(os.path.join(REPO, "wuye")); sys.path.insert(0, os.path.join(REPO, "wuye", "work"))
    import autowrite as A, review as RV
    A.VOL = next(i for i, (a, b) in enumerate(A.VOLS, 1) if a <= n <= b); A.LOG = A.N("work/tmp/deai_trial.log")
    os.makedirs(A.N("work/tmp"), exist_ok=True)
    tmp = A.N(f"work/tmp/trial第{n:03d}章.md"); open(tmp, "w", encoding="utf-8").write(text)
    chars = A.count_chars(tmp)
    fixed, c2, idx = RV.repair(n, tmp, [{"type": "修稿队列", "desc": reason, "how": "按这条改，剧情、人物、章末不变"}], chars)
    cand = tmp if fixed else A.N(f"work/drafts/rv第{n:03d}章.md")
    if not os.path.exists(cand): return None, ["修稿输出被输出门拦下"]
    t2 = open(cand, encoding="utf-8").read()
    return t2, RV.gates(cand)[0]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--book", required=True); ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--chapters", default=""); ap.add_argument("--minutes", type=int, default=150); ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args(); book = a.book; t0 = time.time()
    dl = str(t0 + a.minutes * 60); os.environ.setdefault("DATANG_DEADLINE", dl); os.environ.setdefault("WUYE_DEADLINE", dl)
    out_d = os.path.join(REPO, "results", "deai-trial", book); os.makedirs(out_d, exist_ok=True)
    chs = [int(x) for x in a.chapters.split(",") if x.strip()] or pick(book, a.n)
    print(f"{book} 试跑章节：{chs}", flush=True)
    data_p = os.path.join(out_d, "data.json")
    data = json.load(open(data_p, encoding="utf-8")) if os.path.exists(data_p) else {}
    for n in chs:
        if time.time() - t0 > a.minutes * 60 - 600: print("到时间"); break
        if str(n) in data and data[str(n)].get("after"): continue
        src = os.path.join(REPO, book, "novel", "chapters", f"第{n:03d}章.md"); text = open(src, encoding="utf-8").read()
        a_ = DE.assess(text, n, book); reason = DE.reason_of(a_)
        rec = {"why": a_["why"], "before": measure(text, n, book, src, not a.no_llm)}
        try:
            t2, gates = (gen_datang if book == "datang" else gen_wuye)(n, text, reason)
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"[:300]; traceback.print_exc(); t2, gates = None, []
        os.chdir(REPO)
        if t2:
            ap_ = os.path.join(out_d, f"第{n:03d}章.after.md"); open(ap_, "w", encoding="utf-8").write(t2)
            rec["after"] = measure(t2, n, book, ap_, not a.no_llm)
            nw, why = DE.no_worse(text, t2, n, book, score=True)
            rec.update(gates_after=gates, no_worse=nw, no_worse_why=why, would_adopt=(not gates) and nw)
        data[str(n)] = rec
        json.dump(data, open(data_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"第{n}章：{json.dumps({k: rec.get(k) for k in ('why','would_adopt','error')}, ensure_ascii=False)} "
              f"前 {rec['before']} 后 {rec.get('after')}", flush=True)
    report(book, data, out_d)

def report(book, data, out_d):
    L = [f"# 去味通顺修稿试跑：{book}", "", "只写修后稿到本目录，正文未动。人味分/命中数为 tools/deai_metrics.py；去味指数为 humanizer-novel；"
         "通顺规则为 tools/fluency.py；模型抽查为免费模型病句抽查 2 段（同种子）。会采用=过本书原有收稿门槛且通顺不变差、人味分不掉。", "",
         "| 章 | 入队原因 | 人味分 前→后 | AI腔命中 前→后 | 去味指数 前→后 | 通顺规则 前→后 | 模型抽查病句 前→后 | 会采用 | 未过门槛项 |", "|---|---|---|---|---|---|---|---|---|"]
    S = {"n": 0, "adopt": 0}
    for k in sorted(data, key=int):
        r = data[k]; b = r["before"]; f = r.get("after") or {}
        def ar(x): return f"{b.get(x)}→{f.get(x, '—')}"
        L.append(f"| {k} | {'/'.join(r['why'])} | {ar('score')} | {ar('hits')} | {ar('hz')} | {ar('flu_rules')} | {ar('flu_llm')} | "
                 f"{'是' if r.get('would_adopt') else '否'} | {'；'.join(r.get('gates_after') or [])[:80] or r.get('error', '')[:80]} |")
        S["n"] += 1; S["adopt"] += bool(r.get("would_adopt"))
        if f:
            for x in ("score", "hits", "hz", "flu_rules", "flu_llm"):
                if isinstance(b.get(x), int) and isinstance(f.get(x), int):
                    S.setdefault(x, [0, 0, 0]); S[x][0] += b[x]; S[x][1] += f[x]; S[x][2] += 1
    L += ["", f"合计 {S['n']} 章，会被流水线采用 {S['adopt']} 章。"]
    for x, nm in (("score", "人味分"), ("hits", "AI腔命中"), ("hz", "去味指数"), ("flu_rules", "通顺规则问题"), ("flu_llm", "模型抽查病句")):
        if x in S: L.append(f"- {nm}：前 {S[x][0]} → 后 {S[x][1]}（{S[x][2]} 章有修后稿，{'均值' if x in ('score','hz') else '合计'} {S[x][0]/S[x][2] if x in ('score','hz') else S[x][0]:.1f} → {S[x][1]/S[x][2] if x in ('score','hz') else S[x][1]:.1f}）")
    open(os.path.join(out_d, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))

if __name__ == "__main__":
    main()
