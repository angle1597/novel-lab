#!/usr/bin/env python3
"""卡死探测器（2026-12-08）：watchdog.yml 每轮调用。只用 Actions API，不发邮件，结果只写文件：
  ops/stall_log.md   每次处置一行（北京时间、工作流、run id、症状、动作、结果）
  ops/status.json    每条流水线：最后成功时间、当前状态、是否卡住（Hark 每小时巡检读）
  ops/restarts.json  自动重启记账（同一工作流 2 小时内最多自动重启 2 次，超过只告警）
规则：
  a) run 处于排队（queued/pending/waiting/requested）超过 30 分钟，且它名下没有任何 job 在跑
     （matrix 受 max-parallel 限制、部分 job 在跑部分在等，不算卡；那时 run 级状态也会显示 queued）
     - 同组已有本工作流的 run 在跑：这是排在健康长 run 后面的冗余排队，取消，不重派（在跑的那条会自己续链）
     - 同组没人在跑：取消并按默认参数重新 dispatch
  b) 有 job in_progress 超过该工作流 yml 里最大的 timeout-minutes（没写按 360）+15 分钟 → 取消并重新 dispatch
  d) 最近两次已结束的 run 都是 failure → 只告警（同一对 run 只记一次）
  （c：书没写满但没人在干活，由 watchdog.yml 的 check books 步骤处理，它重启时也写 stall_log）
"""
import json, os, re, sys, time, urllib.request, urllib.error, datetime as dt

REPO = os.environ.get("GITHUB_REPOSITORY", "angle1597/novel-lab")
TOKEN = os.environ["GH_TOKEN"]
API = f"https://api.github.com/repos/{REPO}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPS = os.path.join(ROOT, "ops")
BJ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime.now(dt.timezone.utc)
DRY = "--dry-run" in sys.argv

PIPES = ["datang-main.yml", "wuye.yml", "wuye-review.yml", "wuye-ledger.yml", "continuity.yml",
         "originality.yml", "outline-revise.yml", "final-review.yml", "watchdog.yml", "supervisor.yml", "factory-ainovel.yml"]
# 不自动重派（输入决定干什么，默认参数可能做错事）：只取消+告警
NO_REDISPATCH = {"final-review.yml", "outline-revise.yml"}
QUEUED = {"queued", "pending", "waiting", "requested"}
QUEUE_LIMIT_MIN = 30
RESTART_WINDOW_H, RESTART_MAX = 2, 2


def api(path, method="GET", body=None):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code in (500, 502, 503, 504) and i < 2:
                time.sleep(5); continue
            raise RuntimeError(f"{method} {url} -> HTTP {e.code}: {e.read()[:300]!r}")
        except urllib.error.URLError as e:
            if i < 2: time.sleep(5); continue
            raise


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def bj(t):
    return t.astimezone(BJ).strftime("%Y-%m-%d %H:%M") if t else None


def mins(t):
    return int((NOW - t).total_seconds() // 60)


def wf_timeout(wf):
    try:
        txt = open(os.path.join(ROOT, ".github/workflows", wf), encoding="utf-8").read()
    except FileNotFoundError:
        return 360
    v = [int(x) for x in re.findall(r"timeout-minutes:\s*(\d+)", txt)]
    return max(v) if v else 360


def load(name, default):
    try: return json.load(open(os.path.join(OPS, name), encoding="utf-8"))
    except FileNotFoundError: return default


log_lines = []
def log(wf, rid, symptom, action, result):
    line = f"| {bj(NOW)} | {wf} | {rid} | {symptom} | {action} | {result} |"
    print(line); log_lines.append(line)


restarts = load("restarts.json", {})
alerted = load("alerted.json", {})

def budget_ok(wf):
    cut = NOW - dt.timedelta(hours=RESTART_WINDOW_H)
    restarts[wf] = [x for x in restarts.get(wf, []) if ts(x) > cut]
    return len(restarts[wf]) < RESTART_MAX


def dispatch_inputs(wf):
    if wf == "wuye-review.yml":
        import subprocess
        out = subprocess.run([sys.executable, os.path.join(ROOT, "wuye/work/queue_status.py"), "--github"],
                             capture_output=True, text=True, check=True).stdout
        rv = re.search(r"^rvols=(.*)$", out, re.M).group(1).strip()
        if rv == "[]": return None
        return {"vols": rv}
    return {}


def cancel_and_redispatch(wf, run, symptom, redispatch=True):
    rid = run["id"]
    if not budget_ok(wf):
        key = f"budget:{wf}:{rid}"
        if key not in alerted:
            alerted[key] = bj(NOW)
            log(wf, rid, symptom, "仅告警（2小时内已自动重启2次）", "需人工处理")
        return
    if DRY:
        log(wf, rid, symptom, "（演习）将取消" + ("并重派" if redispatch else ""), "未执行"); return
    api(f"/actions/runs/{rid}/cancel", "POST")
    res = "已取消"
    if redispatch and wf not in NO_REDISPATCH:
        inp = dispatch_inputs(wf)
        if inp is None:
            res += "；无待办，不重派"
        else:
            api(f"/actions/workflows/{wf}/dispatches", "POST", {"ref": "main", "inputs": inp})
            res += "；已重新 dispatch" + (f" {json.dumps(inp, ensure_ascii=False)}" if inp else "")
    elif wf in NO_REDISPATCH:
        res += "；该流水线参数敏感，不自动重派，需人工"
    restarts.setdefault(wf, []).append(NOW.isoformat())
    log(wf, rid, symptom, "取消" + ("+重派" if redispatch else ""), res)


# ---------- 拉数据 ----------
runs = []
for st in ["queued", "in_progress", "pending", "waiting", "requested"]:
    runs += api(f"/actions/runs?status={st}&per_page=100")["workflow_runs"]
seen = set(); active = []
for r in runs:
    if r["id"] in seen: continue
    seen.add(r["id"]); active.append(r)
wfname = lambda r: r["path"].split("/")[-1]

status = {"updated_bj": bj(NOW), "pipelines": {}}
stuck = {}
has_running_jobs = set()

# ---------- a / b ----------
for r in sorted(active, key=lambda r: r["created_at"]):
    wf = wfname(r)
    if wf not in PIPES or wf == "watchdog.yml": continue
    jobs = api(f"/actions/runs/{r['id']}/jobs?per_page=100")["jobs"]
    running_jobs = [j for j in jobs if j["status"] == "in_progress"]
    if running_jobs: has_running_jobs.add(r["id"])
    age = mins(ts(r["created_at"]))
    if r["status"] in QUEUED and not running_jobs and age >= QUEUE_LIMIT_MIN:
        # 同一工作流是否有别的 run 在跑（同 concurrency 组）
        busy = [x for x in active if wfname(x) == wf and x["id"] != r["id"] and x["status"] == "in_progress"]
        if busy:
            stuck[wf] = f"排队 {age} 分钟（排在 run {busy[0]['id']} 后面）"
            cancel_and_redispatch(wf, r, f"排队 {age} 分钟，同组 run {busy[0]['id']} 在跑", redispatch=False)
        else:
            stuck[wf] = f"排队 {age} 分钟且无 job 在跑"
            cancel_and_redispatch(wf, r, f"排队 {age} 分钟且无 job 在跑")
        continue
    lim = wf_timeout(wf) + 15
    over = [j for j in running_jobs if j.get("started_at") and mins(ts(j["started_at"])) > lim]
    if over:
        j = over[0]
        stuck[wf] = f"job {j['name']} 已跑 {mins(ts(j['started_at']))} 分钟，超上限 {lim}"
        cancel_and_redispatch(wf, r, stuck[wf])

# ---------- d + status ----------
for wf in PIPES:
    rs = api(f"/actions/workflows/{wf}/runs?per_page=20")["workflow_runs"]
    done = [x for x in rs if x["status"] == "completed" and x["conclusion"] != "cancelled"]
    succ = next((x for x in rs if x["conclusion"] == "success"), None)
    cur = [x for x in active if wfname(x) == wf]
    if any(x["status"] == "in_progress" or x["id"] in has_running_jobs for x in cur): state = "running"
    elif cur: state = "queued"
    else: state = "idle"
    fail2 = len(done) >= 2 and done[0]["conclusion"] == "failure" and done[1]["conclusion"] == "failure"
    if fail2:
        key = f"fail2:{wf}:{done[0]['id']}"
        if key not in alerted:
            alerted[key] = bj(NOW)
            log(wf, done[0]["id"], f"连续2次失败（{done[1]['id']}、{done[0]['id']}）", "仅告警", "需人工排查")
    status["pipelines"][wf.replace(".yml", "")] = {
        "last_success_bj": bj(ts(succ["updated_at"])) if succ else None,
        "last_run_bj": bj(ts(rs[0]["created_at"])) if rs else None,
        "state": state,
        "active_runs": [x["id"] for x in cur],
        "stuck": wf in stuck,
        "stuck_reason": stuck.get(wf),
        "consecutive_failures_2": fail2,
    }

# 只保留最近 7 天的告警去重记录
cut = (NOW - dt.timedelta(days=7)).astimezone(BJ).strftime("%Y-%m-%d %H:%M")
alerted = {k: v for k, v in alerted.items() if v >= cut}

os.makedirs(OPS, exist_ok=True)
json.dump(status, open(os.path.join(OPS, "status.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump(restarts, open(os.path.join(OPS, "restarts.json"), "w", encoding="utf-8"), indent=1)
json.dump(alerted, open(os.path.join(OPS, "alerted.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
lp = os.path.join(OPS, "stall_log.md")
if not os.path.exists(lp):
    open(lp, "w", encoding="utf-8").write("# 卡死处置日志（北京时间）\n\n| 时间 | 工作流 | run id | 症状 | 动作 | 结果 |\n|---|---|---|---|---|---|\n")
if log_lines:
    open(lp, "a", encoding="utf-8").write("\n".join(log_lines) + "\n")
print(json.dumps(status, ensure_ascii=False, indent=1))
