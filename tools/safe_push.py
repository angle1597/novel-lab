#!/usr/bin/env python3
"""多 job 并行写同一仓库时的安全推送（2026-12-08，修 datang-main 待修队列 run 48047445635 卷2–5 rebase 冲突）。
用法（通常经 tools/safe_push.sh 调用；路径相对当前目录）：
  safe_push.sh [-m 提交说明] [-o 本job自己的路径]... [-- 要 add 的路径...]
  - 给了 -m 和路径：先 git add -A 这些路径，有改动就提交；然后推送本地所有未推提交。
  - 没给 -m：只推送已有的本地提交。
推送：最多 SAFE_PUSH_TRIES（默认5）次 fetch + rebase --autostash + push。rebase 冲突按文件自动解：
  1. 日志类（*.log、*.jsonl、logs/ 下、复核报告 vol*.md、告警流水）→ 两边行合并（union）。
  2. 两边都是 JSON 对象/数组 → 按键三方合并（对方新增/改的键保留，本 job 改的键用本 job 的；数组按元素合并）。
  3. -o 列出的本 job 自己的文件（前缀匹配）→ 用本 job 的版本。
  4. 其他（别的 job 的章节、汇总报告等）→ 保持远端（对方）版本，本 job 对它的改动丢弃并在日志里写明。
任何一步解不了就 rebase --abort 重来；5 次都不行退出码 1，错误写到 stderr（::error::），绝不静默吞掉。"""
import argparse, fnmatch, json, os, random, subprocess, sys, tempfile, time

TRIES = int(os.getenv("SAFE_PUSH_TRIES", "5"))
UNION_GLOBS = ["*.log", "*.jsonl", "*/logs/*", "*/work/state/review/vol*.md", "*/work/review/vol*.md",
               "watchdog/alerts.md", "ops/stall_log.md"]
# 12-10 19:20 待重修.txt 是脚本生成的快照，不能行合并（会叠表头、留下已修好的旧章），冲突时取表头时间较新的整份
SNAPSHOT_GLOBS = ["*/work/review/待重修.txt"]
MISSING = object()


def say(m):
    print(f"[safe_push] {m}", file=sys.stderr, flush=True)


def git(*a, cwd, check=False, env=None):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(a)} 失败：{(r.stderr or r.stdout)[-400:]}")
    return r


def stage(top, n, p):
    r = subprocess.run(["git", "show", f":{n}:{p}"], cwd=top, capture_output=True)
    return r.stdout.decode("utf-8", "surrogateescape") if r.returncode == 0 else None


def in_rebase(top):
    for d in ("rebase-merge", "rebase-apply"):
        if os.path.isdir(os.path.join(top, git("rev-parse", "--git-path", d, cwd=top).stdout.strip())): return True
    return False


# ---------------- 三方合并 ----------------
def union(base, up, ours):
    with tempfile.TemporaryDirectory() as d:
        fs = []
        for name, s in (("up", up), ("base", base), ("ours", ours)):
            f = os.path.join(d, name); open(f, "w", encoding="utf-8", errors="surrogateescape").write(s or ""); fs.append(f)
        r = subprocess.run(["git", "merge-file", "-p", "--union", *fs], capture_output=True)
        return r.stdout.decode("utf-8", "surrogateescape")


def jmerge(b, u, o):
    """u=远端，o=本 job，b=共同祖先。"""
    if isinstance(u, dict) and isinstance(o, dict):
        b = b if isinstance(b, dict) else {}
        out = dict(u)
        for k in set(b) | set(o):
            bv, uv, ov = b.get(k, MISSING), u.get(k, MISSING), o.get(k, MISSING)
            if ov == bv: continue                      # 本 job 没动这个键
            if ov is MISSING:                          # 本 job 删了：远端也没改才删
                if uv == bv: out.pop(k, None)
                continue
            if uv is MISSING or uv == bv or uv == ov: out[k] = ov; continue
            out[k] = jmerge(bv if bv is not MISSING else None, uv, ov)   # 两边都改：能递归就递归，否则本 job 的
        return out
    if isinstance(u, list) and isinstance(o, list):
        b = b if isinstance(b, list) else []
        out = [x for x in u if not (x in b and x not in o)]
        out += [x for x in o if x not in out and x not in b]
        return out
    return o


def dump_like(obj, sample):
    s = sample.lstrip("\ufeff")
    indent = None
    if s[:1] in "{[" and "\n" in s.strip():
        line2 = s.split("\n", 1)[1]
        indent = len(line2) - len(line2.lstrip(" ")) or 1
    txt = json.dumps(obj, ensure_ascii=False, indent=indent)
    return txt + ("\n" if sample.endswith("\n") else "")


def is_own(p, own):
    """own 项：精确路径、目录（其下所有文件）或 glob（如 work/review/vol3.*）。"""
    return any(p == o or p.startswith(o.rstrip("/") + "/") or fnmatch.fnmatch(p, o) for o in own)


def resolve(top, p, own):
    base, up, ours = stage(top, 1, p), stage(top, 2, p), stage(top, 3, p)   # rebase 中：2=远端（上游），3=本 job 正在重放的提交
    how = None
    if up is not None and ours is not None and any(fnmatch.fnmatch(p, g) for g in SNAPSHOT_GLOBS):
        res, how = max((up, ours), key=lambda t: t.split("\n", 1)[0]), "快照取较新"
    elif up is not None and ours is not None and any(fnmatch.fnmatch(p, g) for g in UNION_GLOBS):
        res, how = union(base, up, ours), "日志行合并"
    elif up is not None and ours is not None and p.endswith(".json"):
        try:
            res = dump_like(jmerge(json.loads(base) if base else None, json.loads(up), json.loads(ours)), up); how = "JSON按键合并"
        except Exception as e:
            say(f"{p} JSON 合并不了（{type(e).__name__}），按归属处理")
    if how is None:
        res, how = (ours, "用本job版本") if is_own(p, own) else (up, "保留远端版本（非本job文件，本job改动丢弃）")
    full = os.path.join(top, p)
    if res is None:
        r = git("rm", "-q", "--cached", "--ignore-unmatch", "--", p, cwd=top)
        if os.path.exists(full): os.remove(full)
        how += "（该版本已删除）"
    else:
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        open(full, "w", encoding="utf-8", errors="surrogateescape").write(res)
        r = git("add", "--", p, cwd=top)
    say(f"冲突 {p} → {how}")
    return r.returncode == 0


def connected(top, br):
    if git("merge-base", f"origin/{br}", "HEAD", cwd=top).returncode: return False
    rl = git("rev-list", "--parents", f"origin/{br}..HEAD", cwd=top).stdout.split("\n")
    return all(len(l.split()) >= 2 for l in rl if l.strip())


def rebase_onto(top, ref, own):
    env = {"GIT_EDITOR": "true"}
    r = git("rebase", "--autostash", ref, cwd=top, env=env)
    for _ in range(300):
        if not in_rebase(top): break
        bad = [x for x in git("diff", "--name-only", "--diff-filter=U", "-z", cwd=top).stdout.split("\0") if x]
        for p in bad:
            if not resolve(top, p, own):
                git("rebase", "--abort", cwd=top); return False, f"解不开冲突文件 {p}"
        if git("diff", "--cached", "--quiet", cwd=top).returncode == 0 and not bad:
            r = git("rebase", "--skip", cwd=top, env=env)          # 本提交合并后已无改动
        else:
            r = git("rebase", "--continue", cwd=top, env=env)
        if r.returncode and in_rebase(top) and not git("diff", "--name-only", "--diff-filter=U", cwd=top).stdout.strip() \
                and git("diff", "--cached", "--quiet", cwd=top).returncode == 0:
            r = git("rebase", "--skip", cwd=top, env=env)
    if in_rebase(top):
        git("rebase", "--abort", cwd=top); return False, "rebase 步数超限：" + (r.stderr or r.stdout)[-300:]
    if r.returncode and "autostash" not in (r.stderr + r.stdout).lower():
        return False, (r.stderr or r.stdout)[-400:]
    if "Applying autostash resulted in conflicts" in (r.stderr + r.stdout):
        say("工作区未提交改动与远端冲突，已留在 git stash（不影响本次推送）")
    return True, ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-m", "--msg"); ap.add_argument("-o", "--own", action="append", default=[])
    ap.add_argument("paths", nargs="*")
    a = ap.parse_args(argv)
    cwd = os.getcwd()
    top = git("rev-parse", "--show-toplevel", cwd=cwd, check=True).stdout.strip()
    rel = lambda p: os.path.relpath(os.path.abspath(os.path.join(cwd, p)), top).replace(os.sep, "/") + ("/" if p.endswith("/") else "")
    own = [rel(o) for o in a.own]
    if in_rebase(top): say("发现上次遗留的 rebase，先 abort"); git("rebase", "--abort", cwd=top)
    if a.msg and a.paths:
        ps = [p for p in a.paths if os.path.exists(os.path.join(cwd, p)) or git("ls-files", "--error-unmatch", "--", p, cwd=cwd).returncode == 0]
        if ps:
            git("add", "-A", "--", *ps, cwd=cwd, check=True)
            if git("diff", "--cached", "--quiet", cwd=cwd).returncode:
                git("commit", "-qm", a.msg, cwd=cwd, check=True)
    if os.getenv("SAFE_PUSH_DRY") == "1" or os.getenv("DATANG_NO_PUSH") == "1": return 0
    br = git("rev-parse", "--abbrev-ref", "HEAD", cwd=top).stdout.strip()
    if br in ("", "HEAD"): br = os.getenv("SAFE_PUSH_BRANCH", "main")
    err = ""
    for i in range(1, TRIES + 1):
        f = git("fetch", "-q", "origin", br, cwd=top)
        if f.returncode: err = "fetch：" + f.stderr[-300:]
        else:
            ahead = git("rev-list", "--count", f"origin/{br}..HEAD", cwd=top).stdout.strip()
            if ahead == "0": return 0
            # 12-10 18:50：浅克隆被截断时（origin/main 与 HEAD 无共同祖先，或待重放提交里有无父提交），rebase 会把整棵树当一个提交重放，
            # 把别的 job 已推的 JSON 状态回退成旧快照（d7f81910/8862d802）。先加深历史；仍接不上就显性失败，绝不推。
            if not connected(top, br):
                git("fetch", "-q", "--deepen=500", "origin", br, cwd=top)
                if not connected(top, br):
                    print(f"::error::safe_push：本地提交与 origin/{br} 接不上（浅克隆截断），拒绝重放整棵树", file=sys.stderr); return 1
            # 12-11 16:10：job 里新生成的未跟踪缓存（walk/cache/*.json）与远端已跟踪的同名文件撞车，rebase 报 "untracked working tree files would be overwritten"，
            # datang-main 13:42 run 5次推送全失败，补丁全丢。缓存可再生，撞名的未跟踪缓存直接删，用远端版本。
            unt = git("ls-files", "-o", "--exclude-standard", "-z", cwd=top).stdout.split("\0")
            unt = [x for x in unt if x and "/cache/" in x]
            if unt:
                remote = set(git("ls-tree", "-r", "--name-only", "-z", f"origin/{br}", cwd=top).stdout.split("\0"))
                for x in unt:
                    if x in remote:
                        try: os.remove(os.path.join(top, x))
                        except OSError: pass
            ok, why = rebase_onto(top, f"origin/{br}", own)
            if not ok: err = "rebase：" + why
            elif git("grep", "-lE", "^(<<<<<<<|>>>>>>>) (Updated upstream|Stashed changes|HEAD)", "HEAD", "--", "*.json", "*.md", "*.py", "*.txt", cwd=top).stdout.strip():
                # 2026-12-09：autostash 冲突标记曾被提交进 supervisor/alt_done.json，监工连挂4次。带冲突标记的提交一律不推。
                say("提交里有冲突标记，拒绝推送：" + git("grep", "-lE", "^(<<<<<<<|>>>>>>>) ", "HEAD", cwd=top).stdout[:300]); return 1
            else:
                p = git("push", "-q", "origin", f"HEAD:{br}", cwd=top)
                if p.returncode == 0:
                    say(f"推送成功（第{i}次），{git('rev-parse', '--short', 'HEAD', cwd=top).stdout.strip()}"); return 0
                err = "push：" + p.stderr[-300:]
        say(f"第{i}/{TRIES}次失败：{err.strip()}")
        if i < TRIES: time.sleep(random.randint(3, 8) * i)
    print(f"::error::safe_push 推送失败（{TRIES}次）：{err.strip()}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
