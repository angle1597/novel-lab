#!/usr/bin/env python3
"""汇总（唯一写 novel/progress.md 和 novel/tracking/volK/summaries.md 的脚本）。在 datang/ 下运行：
python3 work/aggregate.py [--commit] [--before-chapters N --before-outlines M --before-fix K]
读 work/state/（每章状态、重写队列、接缝、fix1）与 novel/outline/*.done，生成进度页与逐卷摘要。
--before-* 给出本轮开始时的计数，用来算“本轮新增”，结果写到 GITHUB_OUTPUT：progress=1 表示本轮有推进。"""
import argparse, os, re, sys, json, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops
from core import rd, wr, N

def counts():
    ch = sum(core.have(n) for n in range(1, cfg.LAST + 1))
    ol = sum(core.outline_done(k) for k in range(2, 9))
    fx = sum(1 for p in glob.glob(N(f"{cfg.STATE}/fix1/*.json")) if json.load(open(p)).get("ok") or json.load(open(p)).get("tries", 0) >= 3)
    return ch, ol, fx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--commit", action="store_true")
    ap.add_argument("--before-chapters", type=int, default=-1); ap.add_argument("--before-outlines", type=int, default=-1); ap.add_argument("--before-fix", type=int, default=-1)
    ap.add_argument("--print-counts", action="store_true")
    a = ap.parse_args()
    ch, ol, fx = counts()
    if a.print_counts:
        print(f"chapters={ch}\noutlines={ol}\nfix={fx}"); return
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
        okc = sum(1 for s in sts if s.get("check_ok"))
        sm = json.loads(rd(f"{cfg.STATE}/seam/vol{k}.json") or "null")
        seam = "—" if not sm else ("通过" if sm.get("ok") else "%d处，改%s" % (len(sm.get("problems") or []), sm.get("fixed")))
        avg = int(sum(cs) / len(cs)) if cs else "—"
        L.append(f"| {k} | {lo}–{hi} | {'定稿' if core.outline_done(k) else '—'} | {len(sts)}/{hi-lo+1} | {avg} | {okc} | {seam} |")
        stamps += [s["at"] for s in sts if s.get("at") and k > 1]
        if sts:
            S = [f"# 卷{k}逐章摘要（汇总脚本生成）", ""] + [f"## 第{s.get('n')}章 {s.get('title','')}\n{s.get('summary','')}\n" for s in sts]
            wr(f"novel/tracking/vol{k}/summaries.md", "\n".join(S))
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
    out = os.getenv("GITHUB_OUTPUT")
    prog = (a.before_chapters >= 0 and ch > a.before_chapters) or (a.before_outlines >= 0 and ol > a.before_outlines) or (a.before_fix >= 0 and fx > a.before_fix)
    if out:
        open(out, "a").write(f"chapters={ch}\noutlines={ol}\nfix={fx}\nprogress={1 if prog else 0}\n")
    core.summary("\n".join(L[:5]) + f"\n- 本轮新增：章 {ch - max(a.before_chapters, 0) if a.before_chapters >= 0 else '?'}，细纲卷 {ol - max(a.before_outlines, 0) if a.before_outlines >= 0 else '?'}，fix1 章 {fx - max(a.before_fix, 0) if a.before_fix >= 0 else '?'}")
    if a.commit:
        core.commit(f"datang 汇总：{ch}/{cfg.LAST} 章，细纲 {ol}/7 卷", ["novel/progress.md"] + [f"novel/tracking/vol{k}/summaries.md" for k in range(1, 9)])

if __name__ == "__main__":
    main()
