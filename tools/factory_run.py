#!/usr/bin/env python3
"""小说工厂 v3 总入口（2026-12-10 16:10）。一条命令按“书目录 + 阶段”派对应工作流或在本地跑，流程见 research/小说工厂v3流程.md。

用法：
  python3 tools/factory_run.py --book datang --stage status          # 本地读进度：走查/待重修/通读/冷读/召回/补丁
  python3 tools/factory_run.py --book datang --stage walk [--set minutes=150 prefer=groq]
  python3 tools/factory_run.py --book datang --stage export          # 本地导出（要求 work/final/status.json READY；--draft 试跑）
阶段：write（写章/细纲）· review（复核+待修队列手术刀修稿）· walk（story_walk 全书对账，两遍零冲突）· recall（埋错测召回）
      · read（full_reader 通读）· cold（冷读者）· status · export
派工作流要环境变量 GH_TOKEN（或在 Actions 里用 GITHUB_TOKEN）；--dry 只打印不派。
失败显性：书或阶段还没通用化（工作流不收 book 参数）直接报错退出，不悄悄派到别的书。"""
import argparse, glob, json, os, subprocess, sys, urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GH = os.getenv("GITHUB_REPOSITORY", "angle1597/novel-lab")

# 阶段 → {书: (工作流文件, 默认参数)}。只有收 book 参数的工作流才对所有书开放（"*"）。
STAGES = {
    "write":  {"datang": ("datang-main.yml", {"stage": "auto"}), "wuye": ("wuye.yml", {}), "qiusheng": ("qiusheng.yml", {})},
    "review": {"datang": ("datang-main.yml", {"stage": "review"}), "wuye": ("wuye-review.yml", {})},
    "walk":   {"*": ("story-walk.yml", {"mode": "full", "chain": "true"})},
    "recall": {"*": ("story-walk.yml", {"mode": "eval", "chain": "false"}), "datang": ("eval-recall.yml", {})},
    "read":   {"datang": ("full-reader.yml", {})},
    "cold":   {"datang": ("cold-reader.yml", {})},
}


def pick(stage, book):
    m = STAGES[stage]
    if book in m: wf, base = m[book]; return wf, dict(base)
    if "*" in m: wf, base = m["*"]; d = dict(base); d["book"] = book; return wf, d
    sys.exit(f"阶段 {stage} 还没给《{book}》通用化（现有：{', '.join(m)}），见 research/小说工厂v3流程.md“套到诡异小区的步骤”")


def dispatch(wf, inputs, dry):
    tok = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
    print(f"派 {wf} 参数 {inputs}")
    if dry: return
    if not tok: sys.exit("没有 GH_TOKEN/GITHUB_TOKEN，派不了工作流（--dry 可只看参数）")
    req = urllib.request.Request(f"https://api.github.com/repos/{GH}/actions/workflows/{wf}/dispatches", method="POST",
                                 data=json.dumps({"ref": "main", "inputs": inputs}).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status != 204: sys.exit(f"派发失败 HTTP {r.status}")
    print("已派")


def jl(p, d=None):
    try: return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError): return d


def status(book):
    b = os.path.join(REPO, book)
    if not os.path.isdir(b): sys.exit(f"没有书目录 {book}/")
    rep = os.path.join(b, "continuity", "walk_report.md")
    head = [l.strip() for l in open(rep, encoding="utf-8").read().splitlines()[2:6]] if os.path.exists(rep) else ["（还没走查）"]
    q = os.path.join(b, "work", "review", "待重修.txt")
    nq = max(0, len(open(q, encoding="utf-8").read().splitlines()) - 1) if os.path.exists(q) else 0
    rd = jl(os.path.join(b, "work", "final", "reader", "state.json"), {}) or {}
    print(f"《{book}》")
    print("走查：" + "；".join(head))
    print(f"待重修.txt：{nq} 行；修稿补丁：{len(glob.glob(os.path.join(b, 'work', 'review', 'patches', '*.diff')))} 个")
    print(f"通读：{ {k: rd[k] for k in rd if k in ('upto', 'pass', 'calls')} or '（无状态）'}")
    print(f"冷读：{len(glob.glob(os.path.join(b, 'work', 'final', 'cold', '*.json')))} 章")
    print(f"两遍零冲突标记：{'有' if os.path.exists(os.path.join(b, 'continuity', 'walk', 'DONE')) else '无'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True); ap.add_argument("--stage", required=True, choices=list(STAGES) + ["status", "export"])
    ap.add_argument("--set", nargs="*", default=[], help="覆盖工作流参数 k=v"); ap.add_argument("--dry", action="store_true")
    ap.add_argument("--draft", action="store_true", help="export 试跑")
    a = ap.parse_args()
    if a.stage == "status": return status(a.book)
    if a.stage == "export":
        cmd = [sys.executable, os.path.join(REPO, "tools", "export_book.py"), "--book", a.book] + (["--draft"] if a.draft else [])
        sys.exit(subprocess.run(cmd).returncode)
    wf, inp = pick(a.stage, a.book)
    for kv in a.set:
        k, _, v = kv.partition("=")
        if not _: sys.exit(f"--set 要写成 k=v：{kv}")
        inp[k] = v
    dispatch(wf, inp, a.dry)


if __name__ == "__main__":
    main()
