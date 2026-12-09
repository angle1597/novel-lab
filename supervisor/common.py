#!/usr/bin/env python3
"""自动监工公共件（2026-12-09）：路径、北京时间、GitHub API（只用 GH_TOKEN/GITHUB_TOKEN，不打印）、JSON 读写、脱敏。
第一层 supervisor.py、换模型族重写 alt.py、第二层 agent.py 共用。"""
import datetime as dt, json, os, re, sys, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUP = os.path.join(ROOT, "supervisor")
REPO = os.environ.get("GITHUB_REPOSITORY", "angle1597/novel-lab")
API = f"https://api.github.com/repos/{REPO}"
BJ = dt.timezone(dt.timedelta(hours=8))
P = lambda *a: os.path.join(ROOT, *a)

# 保护路径（第二层永远不改；第一层只按决策表做“放行”这一种确定性搬动）
PROTECTED = [r"^[^/]+/novel/", r"(^|/)STOP$", r"(^|/)WRITE_ENABLED$", r"\.env", r"secret", r"token", r"(^|/)key",
             r"^datang/史料/", r"^research/(设定|总编|原创性)", r"^[^/]+/book\.json$", r"^\.github/"]


def now_bj(ts=None):
    return (dt.datetime.fromtimestamp(ts, BJ) if ts else dt.datetime.now(BJ)).strftime("%Y-%m-%d %H:%M")


def jload(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError:
        return default


def jsave(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1); f.write("\n")
    os.replace(tmp, path)


def token():
    t = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not t: raise SystemExit("缺 GH_TOKEN：监工要读 Actions 状态")
    return t


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None


def api(path, method="GET", body=None, raw=False):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token()}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "novel-lab-supervisor"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                return b.decode("utf-8", "ignore") if raw else (json.loads(b) if b else {})
        except urllib.error.HTTPError as e:
            if e.code in (500, 502, 503, 504) and i < 2: time.sleep(5 * (i + 1)); continue
            raise RuntimeError(f"GitHub API {method} {url.replace(API, '')} → HTTP {e.code}: {e.read()[:300]!r}")


def job_log(job_id):
    """job 日志：API 302 到签名地址，签名地址不能带 Authorization，手动跟一次。"""
    op = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(f"{API}/actions/jobs/{job_id}/logs", headers={
        "Authorization": f"Bearer {token()}", "Accept": "application/vnd.github+json", "User-Agent": "novel-lab-supervisor"})
    try:
        with op.open(req, timeout=60) as r: return r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            loc = e.headers.get("Location")
            try:
                with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "novel-lab-supervisor"}), timeout=120) as r:
                    return r.read().decode("utf-8", "ignore")
            except urllib.error.HTTPError as e2:
                if e2.code in (403, 404, 410): return ""   # 日志 blob 过期/还没写好：这次读不到，不算错
                raise RuntimeError(f"取 job {job_id} 日志 blob HTTP {e2.code}")
        if e.code in (404, 410): return ""   # 日志过期/还没生成
        raise RuntimeError(f"取 job {job_id} 日志 HTTP {e.code}")


def runs(wf, n=10):
    return api(f"/actions/workflows/{wf}/runs?per_page={n}").get("workflow_runs", [])


def active(wf):
    return [r for r in runs(wf, 15) if r["status"] in ("queued", "in_progress", "waiting", "pending", "requested")]


def dispatch(wf, inputs=None):
    api(f"/actions/workflows/{wf}/dispatches", "POST", {"ref": "main", "inputs": inputs or {}})


_RED = [(re.compile(r"(?i)(api[_-]?key|token|secret|authorization|bearer)\s*[:=]\s*\S+"), r"\1=***"),
        (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "***"), (re.compile(r"gsk_[0-9A-Za-z]{20,}"), "***"),
        (re.compile(r"sk-[0-9A-Za-z\-_]{16,}"), "***"), (re.compile(r"gh[pousr]_[0-9A-Za-z]{20,}"), "***"),
        (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<邮箱>")]


def redact(s):
    for rx, rep in _RED: s = rx.sub(rep, s)
    return s


def summary(md):
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f: f.write(md.rstrip() + "\n")
    print(md)
