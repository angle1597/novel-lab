#!/usr/bin/env python3
"""汇总（唯一写 novel/progress.md 和 novel/tracking/volK/summaries.md 的脚本）。在 datang/ 下运行：
python3 work/aggregate.py [--commit] [--before-chapters N --before-outlines M --before-fix K]
读 work/state/（每章状态、重写队列、接缝、fix1）与 novel/outline/*.done，生成进度页与逐卷摘要。
--before-* 给出本轮开始时的计数，用来算“本轮新增”，结果写到 GITHUB_OUTPUT：progress=1 表示本轮有推进。"""
import argparse, os, re, sys, json, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops, orig, cont
from core import rd, wr, N

def counts():
    ch = sum(core.have(n) for n in range(1, cfg.LAST + 1))
    ol = sum(core.outline_done(k) for k in range(2, 9))
    fx = sum(1 for p in glob.glob(N(f"{cfg.STATE}/fix1v2/*.json")) if json.load(open(p)).get("ok") or json.load(open(p)).get("tries", 0) >= 3)
    return ch, ol, fx

def vol1_repairs():
    return [n for n in range(1, 41) if os.path.exists(N(f"{cfg.STATE}/repair/{n:03d}.json"))]

def vol_reviewed(k):
    # 卷1：fix1 完成，且待修队列里没有第1–40章（2026-12-08 第1章碎段进待修，要走一次复核）
    if k == 1: return os.path.exists(N(f"{cfg.STATE}/fix1.done")) and (not vol1_repairs() or os.path.exists(N(f"{cfg.STATE}/review/vol1.done")))
    return os.path.exists(N(f"{cfg.STATE}/review/vol{k}.done"))

def slots():
    """滚动复核：卷写完必须复核完才腾出名额。名额 7 个（2026-12-08 提速，卷2–8 全开），按卷号取“缺章或未复核”的卷。
    返回 (写作卷, 复核卷)。"""
    open_vols = [k for k, (lo, hi) in enumerate(cfg.VOLS, 1) if k > 1 and (any(not core.have(n) for n in range(lo, hi + 1)) or not vol_reviewed(k))][:7]
    w = [k for k in open_vols if any(not core.have(n) for n in range(cfg.VOLS[k - 1][0], cfg.VOLS[k - 1][1] + 1))]
    r = [k for k in open_vols if k not in w]
    if not vol_reviewed(1) and os.path.exists(N(f"{cfg.STATE}/fix1.done")): r = [1] + r   # 卷1只复核待修队列里的章
    return w, r

def queue_vols(qmax=2):
    """2026-12-08：已复核完的卷里，待修队列（state/repair/NNN.json）还有可再修（rq<qmax）的章 → 交给 review.py --queue 消化。"""
    out = []
    for k, (lo, hi) in enumerate(cfg.VOLS, 1):
        if not vol_reviewed(k): continue
        for n in range(lo, hi + 1):
            p = N(f"{cfg.STATE}/repair/{n:03d}.json")
            if core.have(n) and os.path.exists(p):
                try: rq = int(json.load(open(p, encoding="utf-8")).get("rq", 0))
                except Exception: rq = 0
                if rq < qmax: out.append(k); break
    # 原创性待修章：卷还没写完/没复核也先修（只修这几章，见 review.queue_todo）
    for n in sorted(set(orig.pending()) | set(cont.pending())):   # 连贯性问题章同原创性：卷没复核完也先修
        k = core.vol_of(n)
        if k not in out: out.append(k)
    return sorted(out)

def repair_list():
    """待修队列：fix1v2 未过的章 + 写作/复核质检未过的章（work/state/repair/NNN.json）。"""
    out = {}
    for p in sorted(glob.glob(N(f"{cfg.STATE}/fix1v2/*.json"))):
        d = json.load(open(p))
        if not d.get("ok") and d.get("tries", 0) >= 3: out[d["n"]] = f"fix1 试满3次：{d.get('left','')}"
    for p in sorted(glob.glob(N(f"{cfg.STATE}/repair/*.json"))):
        d = json.load(open(p)); out[d["n"]] = d.get("reason", "")
    return dict(sorted(out.items()))

def write_queue():
    q = repair_list()
    L = [f"# 待重修（{ops.now()} 北京时间，脚本生成；质检标准：去味≥{cfg.MIN_INDEX}、零禁用词、无现代物、字数{cfg.HARD[0]}–{cfg.HARD[1]}）"]
    L += [f"第{n}章：{why}" for n, why in q.items()] or ["（空）"]
    wr("work/review/待重修.txt", "\n".join(L) + "\n")
    return q

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--commit", action="store_true")
    ap.add_argument("--before-chapters", type=int, default=-1); ap.add_argument("--before-outlines", type=int, default=-1); ap.add_argument("--before-fix", type=int, default=-1)
    ap.add_argument("--print-counts", action="store_true")
    a = ap.parse_args()
    synced = orig.sync() + cont.sync() + [cont.SHARD, orig.SHARD]   # 2026-12-08 状态按章分片   # 2026-12-08 原创性待修章并入待修队列（work/state/repair/NNN.json），prep 判 qvols 与 queue job 都看得到
    ch, ol, fx = counts()
    if a.print_counts:
        w, r = slots()
        q = queue_vols()
        print(f"chapters={ch}\noutlines={ol}\nfix={fx}\nvols={json.dumps(w)}\nrvols={json.dumps(r)}\nqvols={json.dumps(q)}\nqueue={len(repair_list())}\nall_done={1 if ch == cfg.LAST and all(vol_reviewed(k) for k in range(1, 9)) and not q else 0}"); return
    now = ops.now()
    L = [f"# 《大唐》进度（汇总脚本生成，{now} 北京时间）", ""]
    fix_done = os.path.exists(N(f"{cfg.STATE}/fix1.done"))
    L.append(f"- 第1–40章清理（fix1）：{'完成' if fix_done else f'{fx}/40'}")
    L.append(f"- 设定集 v2 / 总纲 v3：{'完成' if os.path.exists(N('novel/outline/bible.done')) else '未完成'}")
    L.append(f"- 已写：{ch}/{cfg.LAST} 章；细纲定稿：卷1 + {ol}/7 卷")
    L.append("")
    L.append("| 卷 | 章 | 细纲 | 已写 | 平均字数 | 体检通过 | 接缝审查 |")
    L.append("|---|---|---|---|---|---|---|")
    stamps = []
    for k, (lo, hi) in enumerate(cfg.VOLS, 1):
        sts = [ops.ch_state(n) for n in range(lo, hi + 1) if core.have(n)]
        cs = [s.get("chars") or core.count_chars(rd(core.ch_path(s.get("n") or 0))) for s in sts if s]
        okc = sum(1 for s in sts if s.get("check_ok") and s.get("final", True))
        sm = json.loads(rd(f"{cfg.STATE}/seam/vol{k}.json") or "null")
        seam = "—" if not sm else ("通过" if sm.get("ok") else "%d处，改%s" % (len(sm.get("problems") or []), sm.get("fixed")))
        avg = int(sum(cs) / len(cs)) if cs else "—"
        L.append(f"| {k} | {lo}–{hi} | {'定稿' if core.outline_done(k) else '—'} | {len(sts)}/{hi-lo+1} | {avg} | {okc} | {seam} |")
        stamps += [s["at"] for s in sts if s.get("at") and k > 1]
        if sts:
            S = [f"# 卷{k}逐章摘要（汇总脚本生成）", ""] + [f"## 第{s.get('n')}章 {s.get('title','')}\n{s.get('summary','')}\n" for s in sts]
            wr(f"novel/tracking/vol{k}/summaries.md", "\n".join(S))
    q = write_queue()
    L += ["", f"## 待修队列（不算定稿）：{len(q)} 章", "见 work/review/待重修.txt"]
    redo = [json.loads(open(p).read()) for p in sorted(glob.glob(N(f"{cfg.STATE}/redo/*.json")))]
    if redo:
        L += ["", "## 重写队列"] + [f"- 第{r['n']}章：{r.get('reason','')}（第{r.get('tries')}次）" for r in redo]
    stamps.sort()
    if len(stamps) >= 2:
        t0 = datetime.datetime.strptime(stamps[0], "%Y-%m-%d %H:%M"); t1 = datetime.datetime.strptime(stamps[-1], "%Y-%m-%d %H:%M")
        hrs = max((t1 - t0).total_seconds() / 3600, 0.1); rate = (len(stamps) - 1) / hrs
        left = cfg.LAST - ch
        eta = t1 + datetime.timedelta(hours=left / rate) if rate > 0 else None
        L += ["", f"## 速度\n- 第41章起实测 {rate:.2f} 章/小时（{stamps[0]} → {stamps[-1]}，{len(stamps)} 章）" + (f"；按此速度剩余 {left} 章约 {eta:%m-%d %H:%M} 写完（北京时间）" if eta else "")]
    wr("novel/progress.md", "\n".join(L) + "\n")
    import ledger   # 活账本（伏笔/人物/数字，脚本累加）
    wr("novel/tracking/ledger.md", ledger.render_md(max([n for n in range(1, cfg.LAST + 1) if core.have(n)] or [1])))
    out = os.getenv("GITHUB_OUTPUT")
    prog = (a.before_chapters >= 0 and ch > a.before_chapters) or (a.before_outlines >= 0 and ol > a.before_outlines) or (a.before_fix >= 0 and fx > a.before_fix)
    if out:
        open(out, "a").write(f"chapters={ch}\noutlines={ol}\nfix={fx}\nprogress={1 if prog else 0}\n")
    core.summary("\n".join(L[:5]) + f"\n- 本轮新增：章 {ch - max(a.before_chapters, 0) if a.before_chapters >= 0 else '?'}，细纲卷 {ol - max(a.before_outlines, 0) if a.before_outlines >= 0 else '?'}，fix1 章 {fx - max(a.before_fix, 0) if a.before_fix >= 0 else '?'}")
    if a.commit:
        core.commit(f"datang 汇总：{ch}/{cfg.LAST} 章，细纲 {ol}/7 卷", ["novel/progress.md", "work/review/待重修.txt", "novel/tracking/ledger.md"] + synced + [f"novel/tracking/vol{k}/summaries.md" for k in range(1, 9)])

if __name__ == "__main__":
    main()
