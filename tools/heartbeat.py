#!/usr/bin/env python3
"""工作流心跳（2026-12-10）：长任务每处理完一章调用 beat()，写 ops/heartbeat/<工作流>[.<分片>].json（章号、时间、run id）。
监工（supervisor/datang_watch.py）只按心跳判卡死：45 分钟没有新心跳才取消重派，不再按“产出指纹没变”误杀健康的长 run。

推送：每约 10 章、或距上次推送 ≥15 分钟推一次（第一章立即推）。在 /tmp 的独立 git worktree 里提交，只动心跳文件，
不碰 run 自己的工作区（不会和本 run 的正文/状态提交互相干扰）；被拒就 pull --rebase 重试，冲突就以远端为底重写心跳文件再提交。
失败显性：重试 6 次仍推不上 → 抛 HeartbeatFailed。只在 GitHub Actions 里推（本地跑不推，HEARTBEAT_FORCE=1 可强制）。"""
import json, os, subprocess, time, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVERY = int(os.getenv("HEARTBEAT_EVERY", "10"))
MAX_GAP = int(os.getenv("HEARTBEAT_MAX_GAP_MIN", "15")) * 60
_S = {"n": 0, "last_push": 0.0}


class HeartbeatFailed(RuntimeError):
    pass


def _bj():
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")


def _git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)


def _must(r, what):
    if r.returncode: raise HeartbeatFailed(f"心跳 {what} 失败：{(r.stderr or r.stdout)[-300:]}")
    return r


def _write(wt, name, rec):
    d = os.path.join(wt, "ops", "heartbeat"); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1); f.write("\n")


def _push(name, rec):
    wt = f"/tmp/hb_wt_{name}"
    if not os.path.isdir(wt):
        _must(_git("worktree", "add", "-q", "--detach", wt, "HEAD", cwd=ROOT), "建 worktree")
    ident = ["-c", "user.name=hark-bot", "-c", "user.email=hark-bot@users.noreply.github.com"]
    last = ""
    for i in range(6):
        # 12-10 18:50：不能 --depth=1。worktree 与 run 工作区共用 .git/shallow，--depth=1 会把 origin/main 截成无父提交，
        # 之后 safe_push 的 rebase 找不到共同祖先，把 job 起点提交当“整棵树快照”重放，JSON 状态和心跳被回退到旧版（d7f81910）。
        _must(_git("fetch", "-q", "origin", "main", cwd=wt), "fetch")
        _must(_git("checkout", "-q", "--detach", "-f", "FETCH_HEAD", cwd=wt), "checkout")
        _write(wt, name, rec)
        _must(_git("add", "-A", "ops/heartbeat", cwd=wt), "add")
        if _git("diff", "--cached", "--quiet", cwd=wt).returncode == 0: return
        _must(_git(*ident, "commit", "-qm", f"心跳 {name} 第{rec['chapter']}章", cwd=wt), "commit")
        for _ in range(2):
            r = _git("push", "-q", "origin", "HEAD:main", cwd=wt)
            if r.returncode == 0: return
            last = r.stderr[-300:]
            # 被拒：pull --rebase 再推；rebase 冲突就放弃这次 rebase，外层以远端最新为底重写
            pr = _git(*ident, "pull", "-q", "--rebase", "origin", "main", cwd=wt)
            if pr.returncode:
                _git("rebase", "--abort", cwd=wt); last = pr.stderr[-300:]; break
        time.sleep(3 + 4 * i)
    raise HeartbeatFailed(f"心跳 {name} 推送重试 6 次仍失败：{last}")


def beat(workflow, chapter, part="", note=""):
    """每处理完一章调用一次。workflow=工作流名（story-walk/full-reader/cold-reader/datang-main），part=分片/卷号（矩阵 job 各写各的文件）。"""
    if os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("HEARTBEAT_FORCE") != "1": return
    _S["n"] += 1
    _S["last"] = (workflow, chapter, part)
    now = time.time()
    if not (_S["last_push"] == 0 or _S["n"] % EVERY == 0 or now - _S["last_push"] >= MAX_GAP): return
    name = workflow + (f".{part}" if str(part) != "" else "")
    rec = {"workflow": workflow, "part": str(part), "chapter": chapter, "done": _S["n"], "note": str(note)[:80],
           "time": _bj(), "ts": int(now), "run_id": os.getenv("GITHUB_RUN_ID", ""), "job": os.getenv("GITHUB_JOB", "")}
    _push(name, rec)
    _S["last_push"] = now


def pulse(note=""):
    """2026-12-10 18:00：单章内部的长步骤（手术刀每收一个补丁、每问一轮）也跳一下，沿用上一次 beat 的工作流/章/分片。
    限流时一章修 6 个问题可超 50 分钟，只在章末跳会被监工按“45 分钟无心跳”误杀，整章补丁跟着丢（16:18/16:35/17:09 三个 run 都这样）。
    只在距上次推送 ≥15 分钟时真推（beat 自带节流）；从没 beat 过就不跳。"""
    last = _S.get("last")
    if not last: return
    workflow, chapter, part = last
    _S["n"] -= 1   # 不算完成一章
    beat(workflow, chapter, part=part, note=note)
