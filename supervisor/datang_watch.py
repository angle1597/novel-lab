#!/usr/bin/env python3
"""大唐理顺巡查（2026-12-10，监工第一层的一部分，零模型调用）。每 15 分钟随 supervisor.yml 跑一次。
盯 5 条车道：story-walk（状态账走查）、cold-reader（冷读者）、eval-recall（埋错召回）、full-reader（通读读者）、datang-main（修稿）。
事实：各工作流最近的 run（状态/结论/失败 job+step）、产出（walk 冲突数、待重修条数、已抽/已走章数、通读读到第几章、冷读已审章数、召回率）、
      每条车道“产出指纹”上次变化的时间。
决策表（有序，每条车道独立）：
  D1 在跑且 ≥LANE_STALL 分钟产出指纹没变（只在结束时提交的车道不做 D1，靠 timeout-minutes）、run 也已跑 ≥45 分钟 → 取消该 run，换模型族重派（full-reader 轮换 prefer；其余重派默认参数）
  D2 最近一次结束的 run 失败 → 同一失败点（job+step）连续计数；<3 次：换模型族重派；=3 次：告警一次（不再重派，等人）
  D3 通读读者没读完、没在跑、上次成功 → 续派（接力兜底）
  D4 同一车道 30 分钟内监工已派过 → 不重复派
告警：环境有 QQ_SMTP_USER/QQ_SMTP_PASS（Actions secret）就发 QQ 邮件，否则追加 watchdog/alerts.md。
每轮一行进度追加 ops/datang_理顺进度.md；状态存 supervisor/datang_watch.json。失败显性：API 出错直接抛。"""
import calendar, glob, hashlib, json, os, re, smtplib, subprocess, sys, time
from email.message import EmailMessage
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, P, now_bj, jload, jsave, api, runs, dispatch, summary

STATE = P("supervisor", "datang_watch.json")
PROG = P("ops", "datang_理顺进度.md")
ALERTS = P("watchdog", "alerts.md")
STALL_MIN, COOLDOWN_MIN, FAIL_MAX = 45, 30, 3
# 12-10 06:45 修：story-walk / cold-reader / eval-recall 只在 run 结束时提交，跑中产出指纹不会变，
# 按 45 分钟判卡会把健康的长 run 杀掉（04:19 的走查 eval、冷读者 v2 都被这样误杀过）。
# 这三条车道不做 D1，卡死交给工作流自己的 timeout-minutes（超时=失败，走 D2 重派）；通读读者每卷提交一次，放宽到 120 分钟。
LANE_STALL = {"story-walk": None, "cold-reader": None, "eval-recall": None, "full-reader": 120, "datang-main": STALL_MIN}
PREFERS = ["groq,zai", "zai,groq", "gemini", ""]   # 换模型族轮换（llm.py 的 LLM_PREFER）
LANES = {
    "story-walk": {"wf": "story-walk.yml", "inputs": lambda k: {"book": "datang", "mode": "full", "chain": "true"}},
    "cold-reader": {"wf": "cold-reader.yml", "inputs": lambda k: {}},
    "eval-recall": {"wf": "eval-recall.yml", "inputs": lambda k: {}},
    "full-reader": {"wf": "full-reader.yml", "inputs": lambda k: {"prefer": PREFERS[k % len(PREFERS)]}},
    "datang-main": {"wf": "datang-main.yml", "inputs": lambda k: {"stage": "review", "rounds_left": "6"}},
}

def count_lines(p, rx):
    try: return sum(1 for l in open(p, encoding="utf-8") if re.match(rx, l))
    except FileNotFoundError: return 0

def outputs():
    o = {}
    cj = jload(P("datang", "continuity", "walk", "conflicts.json"), {}) or {}
    cs = cj.get("conflicts", [])
    o["walk_suspects"] = len(cs); o["walk_real"] = sum(c.get("verdict") in ("真", "存疑") for c in cs)
    o["walk_pending"] = sum(c.get("verdict") == "待裁决" for c in cs)
    o["walk_extracted"] = len(glob.glob(P("datang", "continuity", "walk", "cache", "*.json")))
    hist = jload(P("datang", "continuity", "walk", "passes.json"), []) or []
    o["walk_passes"] = len(hist); o["walk_done"] = os.path.exists(P("datang", "continuity", "walk", "DONE"))
    o["待重修"] = count_lines(P("datang", "work", "review", "待重修.txt"), r"^第\d+章")
    o["repair_json"] = len(glob.glob(P("datang", "work", "state", "repair", "*.json")))
    rs = jload(P("datang", "work", "final", "reader", "state.json"), {}) or {}
    o["reader_upto"] = rs.get("upto", 0); o["reader_pass"] = rs.get("pass_no", 0)
    o["cold_done"] = len(glob.glob(P("datang", "work", "final", "cold", "[0-9]*.json")))
    o["recall"] = ""
    for f in (P("datang", "eval", "走查召回报告.md"), P("datang", "eval", "召回报告.md")):
        if os.path.exists(f):
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", open(f, encoding="utf-8").read())
            if m: o["recall"] = m.group(1) + "%"; break
    o["patches"] = len(glob.glob(P("datang", "work", "review", "patches", "*.diff")))
    return o

def last_commit_age_min(rx):
    r = subprocess.run(["git", "log", "-50", "--format=%ct %s"], cwd=ROOT, capture_output=True, text=True, check=True)
    for line in r.stdout.splitlines():
        ts, msg = line.split(" ", 1)
        if re.search(rx, msg): return (time.time() - int(ts)) / 60
    return 1e9

def lane_sig(name, o):
    """每条车道的产出指纹：变了=有进展。"""
    pick = {"story-walk": ["walk_extracted", "walk_suspects", "walk_real", "walk_passes"], "cold-reader": ["cold_done"],
            "eval-recall": ["recall"], "full-reader": ["reader_upto", "reader_pass"], "datang-main": ["repair_json", "待重修", "patches"]}[name]
    s = json.dumps([o.get(k) for k in pick], ensure_ascii=False)
    if name == "datang-main": s += f"|{int(last_commit_age_min(r'^datang ') // STALL_MIN)}"   # 修稿车道看提交
    if name == "cold-reader": s += f"|{int(last_commit_age_min(r'冷读者') // STALL_MIN)}"
    return hashlib.md5(s.encode()).hexdigest()[:10]

def failed_sig(run):
    jobs = api(f"/actions/runs/{run['id']}/jobs?per_page=50").get("jobs", [])
    for j in jobs:
        if j.get("conclusion") == "failure":
            st = next((s["name"] for s in j.get("steps", []) if s.get("conclusion") == "failure"), "?")
            return re.sub(r"\s*\(.*?\)$", "", j["name"]) + "/" + st
    return run.get("conclusion") or "?"

def alert(msg):
    u, pw = os.environ.get("QQ_SMTP_USER", ""), os.environ.get("QQ_SMTP_PASS", "")
    if u and pw:
        m = EmailMessage(); m["From"] = u; m["To"] = u; m["Subject"] = "监工告警：大唐理顺"; m.set_content(msg)
        s = smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=60); s.login(u, pw); s.send_message(m); s.quit()
        return "QQ 邮件"
    os.makedirs(os.path.dirname(ALERTS), exist_ok=True)
    with open(ALERTS, "a", encoding="utf-8") as f: f.write(f"\n- {now_bj()} 北京 {msg}\n")
    return "watchdog/alerts.md"

def main(dry=False):
    st = jload(STATE, {}); st.setdefault("lanes", {})
    o = outputs(); acts, cells = [], []
    for name, cfg in LANES.items():
        L = st["lanes"].setdefault(name, {"sig": "", "since": time.time(), "fail_sig": "", "fails": 0, "seen_fail": 0, "k": 0, "dispatched": 0, "alerted": ""})
        if not os.path.exists(P(".github", "workflows", cfg["wf"])): cells.append(f"{name}=未部署"); continue
        rs = runs(cfg["wf"], 8)
        act = [r for r in rs if r["status"] in ("queued", "in_progress", "waiting", "pending", "requested")]
        done = [r for r in rs if r["status"] == "completed" and r.get("conclusion") not in ("cancelled", "skipped")]
        sig = lane_sig(name, o)
        if sig != L["sig"]: L["sig"], L["since"] = sig, time.time()
        idle_min = (time.time() - L["since"]) / 60
        cool = (time.time() - L.get("dispatched", 0)) / 60 < COOLDOWN_MIN
        state = "在跑" if act else (done[0]["conclusion"] if done else "无记录")
        def redispatch(why, switch=True):
            if switch: L["k"] = L.get("k", 0) + 1
            inp = cfg["inputs"](L["k"])
            if not dry: dispatch(cfg["wf"], inp)
            L["dispatched"] = time.time(); acts.append(f"{name}：{why} → 重派 {inp or '默认参数'}")
        # D1 卡住
        if act:
            r = act[0]
            started = calendar.timegm(time.strptime(r.get("run_started_at") or r["created_at"], "%Y-%m-%dT%H:%M:%SZ"))
            run_min = (time.time() - started) / 60
            lim = LANE_STALL.get(name, STALL_MIN)
            if lim is not None and r["status"] == "in_progress" and idle_min >= lim and run_min >= lim and not cool:
                if not dry: api(f"/actions/runs/{r['id']}/cancel", "POST")
                redispatch(f"run {r['id']} 在跑 {int(run_min)} 分钟、{int(idle_min)} 分钟无新产出，已取消")
        elif done:
            r = done[0]
            if r["conclusion"] == "failure" and r["id"] != L.get("seen_fail"):
                fs = failed_sig(r); L["seen_fail"] = r["id"]
                L["fails"] = L["fails"] + 1 if fs == L.get("fail_sig") else 1; L["fail_sig"] = fs
                if L["fails"] >= FAIL_MAX:
                    if L.get("alerted") != fs:
                        where = alert(f"{name} 同一步连续失败 {L['fails']} 次（{fs}），最近 run {r['html_url']}；监工已停止自动重派，需要看日志")
                        L["alerted"] = fs; acts.append(f"{name}：同一步连续失败 {L['fails']} 次 → 告警（{where}）")
                elif name == "story-walk" and fs.endswith("/chain"):
                    acts.append("story-walk：埋错召回未达标（chain 红灯），不自动接正书，等改规则后重跑 eval")
                elif not cool:
                    redispatch(f"失败（{fs}，第 {L['fails']} 次），换模型族")
            elif r["conclusion"] == "success":
                L["fails"], L["fail_sig"] = 0, ""
                # D3 通读读者接力兜底
                if name == "full-reader" and o["reader_upto"] < 320 and not cool:
                    redispatch(f"读到第 {o['reader_upto']} 章未读完且没在跑", switch=False)
        cells.append(f"{name}={state}{'(无进展%d分)' % idle_min if idle_min >= 15 else ''}{'(连败%d)' % L['fails'] if L['fails'] else ''}")
    line = (f"- {now_bj()}｜walk 疑点{o['walk_suspects']}/真{o['walk_real']}/待裁{o['walk_pending']}｜已抽{o['walk_extracted']}章 走查{o['walk_passes']}遍"
            f"{'·DONE' if o['walk_done'] else ''}｜待重修{o['待重修']}条(repair {o['repair_json']})｜通读读到{o['reader_upto']}/320(第{o['reader_pass']}遍)"
            f"｜冷读{o['cold_done']}章｜召回{o['recall'] or '-'}｜补丁{o['patches']}｜" + " ".join(cells) + ("｜动作：" + "；".join(acts) if acts else ""))
    if dry: print(line); return
    if not os.path.exists(PROG):
        os.makedirs(os.path.dirname(PROG), exist_ok=True)
        open(PROG, "w", encoding="utf-8").write("# 大唐理顺进度（监工每 15 分钟一行，supervisor/datang_watch.py 生成）\n\n")
    with open(PROG, "a", encoding="utf-8") as f: f.write(line + "\n")
    jsave(STATE, st)
    summary("### 大唐理顺巡查\n" + line)

if __name__ == "__main__":
    main(dry="--dry-run" in sys.argv)
