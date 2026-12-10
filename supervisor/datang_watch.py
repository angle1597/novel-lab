#!/usr/bin/env python3
"""大唐理顺巡查 v2（2026-12-10 10:30 重写，监工第一层的一部分，零模型调用）。每 15 分钟随 supervisor.yml 跑一次。
v1 的毛病（ops/datang_理顺进度.md 04:25–10:12）：按“产出指纹没变”判卡死，把只在结束时提交的健康长 run 杀掉；连续几小时只记“无进展”不处理；
datang-main 的 run 显示 queued（其实是矩阵 job 在等名额）没人看；失败一律盲目重派。
盯 5 条车道：story-walk、cold-reader、eval-recall、full-reader、datang-main。

决策表（有序，每条车道独立）：
  Q  排队：run 状态 queued/pending 且没有任何 job 在跑、已排 ≥30 分钟 →
       同一并发组有别的 run 在跑（被挡住）：多个排队的只留最新一个，其余取消；只有一个就让它等（记一笔，不重复派）；
       没被挡住还排 ≥30 分钟（runner 卡住）：取消并重派一次。run 显示 queued 但已有 job 在跑 = 矩阵在等名额，按在跑处理。
  D1 卡死：只看心跳 ops/heartbeat/<工作流>[.<分片>].json（tools/heartbeat.py，每章一跳、约 10 章推一次）。
       在跑的 run 里有会跳心跳的 job，且 max(本 run 最新心跳, 这些 job 最晚开工时间) 距今 ≥45 分钟 → 取消，换模型族重派。
       没有会跳心跳的 job 在跑（prep/plan/aggregate 等）不判卡死，交给 timeout-minutes。eval-recall 没心跳，不做 D1。
  D2 失败：读失败 job 日志末尾分类处理，不盲目重派：
       超时（exceeded the maximum execution time / timed out）→ 缩小批次（minutes、adjudicate_max 减半，最低 1/4）重派；
       文件/ledger 冲突（CONFLICT、non-fast-forward、push 失败、rebase）→ 本地 pull --rebase 拿最新后重派；
       限流/模型不可用（429、rate limit、quota、熔断、模型不可用）→ 换模型族（prefer 轮换）重派；
       代码错误（Traceback/SyntaxError/KeyError 等，排在限流之后判）→ 派 autofix.yml（OpenCode 修脚本），每工作流每小时最多 1 次，
         同一错误修 2 次仍失败 → 告警停手（2026-12-10 加）；每天一行 autofix 成功率汇总写进进度文件；
       其他 → 换模型族重派。同一类失败连续 3 次 → 告警一次，停止自动重派等人。
       story-walk 的 chain 红灯（召回未达标）不自动重派。
  D3 通读读者没读完、没在跑、上次成功 → 续派。
  D4 同一车道 30 分钟内监工已派过、或已有排队的 run → 不重复派。
进度行只在有变化（产出、各车道状态、心跳章号）或有动作时追加到 ops/datang_理顺进度.md；状态存 supervisor/datang_watch.json。
告警：有 QQ_SMTP_USER/QQ_SMTP_PASS 就发 QQ 邮件，否则追加 watchdog/alerts.md。失败显性：API 出错直接抛。"""
import calendar, glob, hashlib, json, os, re, smtplib, subprocess, sys, time
from email.message import EmailMessage
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, P, now_bj, jload, jsave, api, runs, dispatch, summary, job_log

STATE = P("supervisor", "datang_watch.json")
PROG = P("ops", "datang_理顺进度.md")
ALERTS = P("watchdog", "alerts.md")
HB_DIR = P("ops", "heartbeat")
STALL_MIN, QUEUE_MIN, COOLDOWN_MIN, FAIL_MAX = 45, 30, 30, 3
PREFERS = ["modelscope,groq", "groq,modelscope", "gemini", "zai,groq"]   # 12-10 15:30 魔搭接通后进轮换；Z.ai 并发1，不再放首位   # 换模型族轮换（llm.py 的 LLM_PREFER）
ACTIVE = ("queued", "in_progress", "waiting", "pending", "requested")
# hb_jobs：会跳心跳的 job 名前缀；base：重派参数；scale：超时缩批时按比例缩的数值参数
LANES = {
    "story-walk": {"wf": "story-walk.yml", "hb_jobs": ("extract", "ledger"), "prefer": True,
                   "base": {"book": "datang", "mode": "full", "chain": "true", "minutes": "150", "adjudicate_max": "250"},
                   "scale": ("minutes", "adjudicate_max")},
    "cold-reader": {"wf": "cold-reader.yml", "hb_jobs": ("read",), "prefer": True, "base": {"minutes": "150"}, "scale": ("minutes",)},
    "eval-recall": {"wf": "eval-recall.yml", "hb_jobs": (), "prefer": False, "base": {"minutes": "50"}, "scale": ("minutes",)},
    "full-reader": {"wf": "full-reader.yml", "hb_jobs": ("read",), "prefer": True, "base": {"minutes": "330"}, "scale": ("minutes",)},
    "datang-main": {"wf": "datang-main.yml", "hb_jobs": ("write", "review", "queue"), "prefer": True,
                    "base": {"stage": "review", "rounds_left": "6", "minutes": "90"}, "scale": ("minutes",)},
}
FAIL_KINDS = [  # （类别, 日志正则），按顺序取第一个命中的
    ("超时", re.compile(r"exceeded the maximum execution time|has timed out|timed out after|The job running on runner .* has exceeded", re.I)),
    ("冲突", re.compile(r"CONFLICT \(|could not apply|non-fast-forward|\[rejected\]|failed to push|push 失败|PushFailed|rebase.*(failed|冲突)|Merge conflict", re.I)),
    ("限流", re.compile(r"\b429\b|rate.?limit|quota|RESOURCE_EXHAUSTED|Too Many Requests|熔断|模型不可用|LLMUnavailable|不可用：|限流", re.I)),
    ("代码错误", re.compile(r"Traceback \(most recent call last\)|\b(SyntaxError|IndentationError|NameError|KeyError|TypeError|AttributeError|"
                         r"ImportError|ModuleNotFoundError|IndexError|UnboundLocalError|ZeroDivisionError)\b")),
]
AUTOFIX_LOG = P("ops", "autofix_log.md")
AUTOFIX_GAP_MIN, AUTOFIX_SAME_MAX = 60, 2   # 每工作流每小时最多派 1 次；同一错误修 2 次仍失败就停手告警


def autofix(st, name, cfg, r, where, ev, dry, acts):
    """代码错误 → 派 autofix.yml（OpenCode 修脚本）。返回 True 表示已处理（派了或停手告警），不再走换模型族重派。"""
    A = st.setdefault("autofix", {}).setdefault(name, {"last": 0, "sig": "", "n": 0, "alerted": ""})
    sig = hashlib.md5(re.sub(r"\d+", "#", ev).encode()).hexdigest()[:10]
    if sig != A["sig"]: A["sig"], A["n"], A["alerted"] = sig, 0, ""
    if A["n"] >= AUTOFIX_SAME_MAX:
        if A["alerted"] != sig:
            w = alert(f"{name} 同一代码错误自动修了 {A['n']} 次仍失败（{where}：{ev[:80]}），最近 run {r['html_url']}；autofix 停手，需要人看")
            A["alerted"] = sig; acts.append(f"{name}：同一代码错误修 {A['n']} 次仍失败 → 告警（{w}），autofix 停手")
        return True
    if (time.time() - A["last"]) / 60 < AUTOFIX_GAP_MIN:
        acts.append(f"{name}：代码错误（{where}），本小时已派过 autofix，先不派"); return True
    if not os.path.exists(P(".github", "workflows", "autofix.yml")): return False
    if not dry: dispatch("autofix.yml", {"workflow": cfg["wf"], "run_id": str(r["id"]), "note": f"监工判定代码错误：{where}：{ev[:120]}"})
    A["last"], A["n"] = time.time(), A["n"] + 1
    acts.append(f"{name}：代码错误（{where}：{ev[:60]}）→ 派 autofix 第 {A['n']} 次"); return True


def autofix_daily(st):
    """每天一次：把昨天（北京）autofix 成功率汇总成一行，返回行文本或空。"""
    today = now_bj()[:10]
    if st.get("autofix_day") == today: return ""
    st["autofix_day"] = today
    y = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600 - 86400))
    try: ls = [l for l in open(AUTOFIX_LOG, encoding="utf-8") if l.startswith(f"- {y}")]
    except FileNotFoundError: return ""
    ls = [l for l in ls if "无需修复" not in l]
    if not ls: return ""
    ok = sum("｜成功" in l for l in ls); oob = sum("越界" in l for l in ls)
    return f"- {now_bj()}｜autofix 日汇总 {y}：{len(ls)} 次，成功 {ok}（{100 * ok // len(ls)}%），越界 {oob}"


def ts(s):
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ")) if s else 0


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


def heartbeats(lane, run_id):
    """本 run 的心跳：[(ts, 章号, 分片)]，新的在前。"""
    out = []
    for f in glob.glob(os.path.join(HB_DIR, f"{lane}.json")) + glob.glob(os.path.join(HB_DIR, f"{lane}.*.json")):
        h = jload(f, {}) or {}
        if str(h.get("run_id")) == str(run_id): out.append((int(h.get("ts", 0)), h.get("chapter"), h.get("part", "")))
    return sorted(out, reverse=True)


def has_hb(st, sha):
    """这个 run 的代码版本有没有心跳（tools/heartbeat.py）。没有的旧 run 不按心跳判卡死，交给 timeout-minutes。"""
    c = st.setdefault("hb_sha", {})
    if sha not in c:
        try: api(f"/contents/tools/heartbeat.py?ref={sha}"); c[sha] = True
        except RuntimeError as e:
            if "HTTP 404" not in str(e): raise
            c[sha] = False
        if len(c) > 60: c.pop(next(iter(c)))
    return c[sha]


def jobs_of(run_id):
    return api(f"/actions/runs/{run_id}/jobs?per_page=100").get("jobs", [])


def failed_info(run):
    """失败点（job/step）+ 按失败 job 日志末尾分类。"""
    jobs = jobs_of(run["id"])
    bad = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out")]
    if not bad: return run.get("conclusion") or "?", "其他", ""
    j = bad[0]
    st = next((s["name"] for s in j.get("steps", []) if s.get("conclusion") in ("failure", "timed_out")), "?")
    where = re.sub(r"\s*\(.*?\)$", "", j["name"]) + "/" + st
    if j.get("conclusion") == "timed_out": return where, "超时", "job timed_out"
    tail = ""
    for b in bad[:3]:   # 矩阵多个分片失败：都看，任一命中即按它处理
        tail += "\n".join(job_log(b["id"]).splitlines()[-250:]) + "\n"
    for kind, rx in FAIL_KINDS:
        m = rx.search(tail)
        if m: return where, kind, tail[max(0, m.start() - 60):m.end() + 60].replace("\n", " ")[-160:]
    return where, "其他", ""


def spin_check(st, rs, cfg, name, dry, acts):
    """空转体检（12-10 18:20 加）：心跳正常≠在干活。看本工作流最近已结束的 job 日志，
    模型回复大量被当空丢、评委全不可用、调用很多却 0 成功 → 判“逻辑 bug”，派 autofix 并告警。
    今天两个真 bug（短回复被丢、评委落回同族）都是这种：不报错、有心跳、额度白烧。"""
    seen = st.setdefault("spin_seen", [])
    for r in rs[:4]:
        if r.get("conclusion") == "cancelled": continue   # 12-10 18:50：已取消的旧 run 跑的是旧代码，体检它只会重复报已修的 bug
        for j in jobs_of(r["id"]):
            if j.get("status") != "completed" or j["id"] in seen or not j["name"].split(" ")[0] in ("queue", "review", "write"): continue
            seen.append(j["id"]); del seen[:-300]
            log = job_log(j["id"])
            ok, empty, fail = (len(re.findall(rf"\[llm\] {k} ", log)) for k in ("ok", "empty", "fail"))
            nojudge = log.count("评委都不可用")
            why = ""
            if ok + empty >= 10 and empty > ok: why = f"模型回复 {empty} 次被当空丢、只有 {ok} 次成功"
            elif ok == 0 and empty + fail >= 20: why = f"调用 {empty + fail} 次 0 成功"
            elif nojudge >= 3: why = f"“评委都不可用” {nojudge} 次（投票没生效）"
            if not why: continue
            msg = f"{name} job {j['name']}（run {r['id']}）空转：{why}"
            A = st.setdefault("spin_alerted", {})
            if A.get(name) == why.split(" ")[0]: acts.append(msg + "（已告警过，等人修）"); continue
            A[name] = why.split(" ")[0]
            if not dry and os.path.exists(P(".github", "workflows", "autofix.yml")):
                dispatch("autofix.yml", {"workflow": cfg["wf"], "run_id": str(r["id"]), "note": "监工空转体检：" + why + "。不是限流，是逻辑 bug（例：短回复被当空丢、评委选不到），查 datang/work/llm.py 与 tools/ 里的调用方"})
            acts.append(msg + f" → 派 autofix + 告警（{alert(msg) if not dry else 'dry'}）")


def alert(msg):
    u, pw = os.environ.get("QQ_SMTP_USER", ""), os.environ.get("QQ_SMTP_PASS", "")
    if u and pw:
        m = EmailMessage(); m["From"] = u; m["To"] = u; m["Subject"] = "监工告警：大唐理顺"; m.set_content(msg)
        s = smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=60); s.login(u, pw); s.send_message(m); s.quit()
        return "QQ 邮件"
    os.makedirs(os.path.dirname(ALERTS), exist_ok=True)
    with open(ALERTS, "a", encoding="utf-8") as f: f.write(f"\n- {now_bj()} 北京 {msg}\n")
    return "watchdog/alerts.md"


def git_pull():
    r = subprocess.run(["git", "pull", "-q", "--rebase", "--autostash"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f"监工 pull --rebase 失败：{r.stderr[-300:]}")


def main(dry=False):
    st = jload(STATE, {}); st.setdefault("lanes", {})
    o = outputs(); acts, cells, sigparts = [], [], []
    now = time.time()
    # 产出停滞（12-10 18:20 加）：有活（待重修>0）但补丁数和待重修 2 小时都没动 → 告警一次
    PH = st.setdefault("prod", {"val": "", "since": now, "alerted": 0})
    v = f"{o['patches']}|{o['待重修']}"
    if v != PH["val"]: PH.update(val=v, since=now, alerted=0)
    elif o["待重修"] and now - PH["since"] > 7200 and not PH["alerted"]:
        PH["alerted"] = 1; acts.append(f"产出停滞：补丁{o['patches']}、待重修{o['待重修']}已 {int((now - PH['since']) / 60)} 分钟没动 → 告警（{alert('大唐修稿产出停滞 2 小时：车道在跑但补丁和待修都不变，多半是逻辑 bug，需要看日志') if not dry else 'dry'}）")
    for name, cfg in LANES.items():
        L = st["lanes"].setdefault(name, {})
        for k, v in {"fail_kind": "", "fails": 0, "seen_fail": 0, "k": 0, "dispatched": 0, "alerted": "", "scale": 1.0}.items(): L.setdefault(k, v)
        if not os.path.exists(P(".github", "workflows", cfg["wf"])): cells.append(f"{name}=未部署"); continue
        rs = runs(cfg["wf"], 10)
        cool = (now - L.get("dispatched", 0)) / 60 < COOLDOWN_MIN

        def redispatch(why, switch=False):
            if switch: L["k"] = L.get("k", 0) + 1
            inp = dict(cfg["base"])
            for key in cfg["scale"]:
                if key in inp: inp[key] = str(max(1, int(int(inp[key]) * L.get("scale", 1.0))))
            if cfg["prefer"] and L["k"]: inp["prefer"] = PREFERS[L["k"] % len(PREFERS)]
            if not dry: dispatch(cfg["wf"], inp)
            L["dispatched"] = time.time(); acts.append(f"{name}：{why} → 重派 {inp}")

        # 区分：真在跑（有 job 在跑）/ 真排队（没 job 在跑）
        running, queued = [], []
        for r in rs:
            if r["status"] not in ACTIVE: continue
            if r["status"] == "in_progress": running.append((r, None)); continue
            js = jobs_of(r["id"])
            (running if any(j["status"] == "in_progress" for j in js) else queued).append((r, js))
        done = [r for r in rs if r["status"] == "completed" and r.get("conclusion") not in ("cancelled", "skipped")]
        hbcell = ""
        # Q 排队
        for i, (r, _) in enumerate(sorted(queued, key=lambda x: x[0]["created_at"], reverse=True)):
            qmin = (now - ts(r["created_at"])) / 60
            if qmin < QUEUE_MIN: continue
            if running:
                if i > 0:
                    if not dry: api(f"/actions/runs/{r['id']}/cancel", "POST")
                    acts.append(f"{name}：run {r['id']} 排队 {int(qmin)} 分钟，被并发组里在跑的 run {running[0][0]['id']} 挡住，且有更新的排队 run → 取消这个重复的")
            elif not cool:
                if not dry: api(f"/actions/runs/{r['id']}/cancel", "POST")
                redispatch(f"run {r['id']} 排队 {int(qmin)} 分钟、并发组里没有别的 run 在跑（runner 卡住），已取消")
                cool = True
        # D1 卡死（只看心跳）
        if running:
            r, js = running[0]
            js = js if js is not None else jobs_of(r["id"])
            hbj = [j for j in js if j["status"] == "in_progress" and j["name"].split(" ")[0] in cfg["hb_jobs"]]
            hb = heartbeats(name, r["id"])
            if hb: hbcell = f"(心跳{int((now - hb[0][0]) / 60)}分前·第{hb[0][1]}章)"; sigparts.append(f"{name}:{hb[0][1]}")
            if hbj and not has_hb(st, r["head_sha"]):
                hbcell = "(旧版无心跳，交给超时)"
            elif hbj:
                ref = max([hb[0][0] if hb else 0] + [ts(j.get("started_at")) for j in hbj])
                quiet = (now - ref) / 60
                if quiet >= STALL_MIN and not cool:
                    if not dry: api(f"/actions/runs/{r['id']}/cancel", "POST")
                    redispatch(f"run {r['id']} {int(quiet)} 分钟没有心跳（{'最后第%s章' % hb[0][1] if hb else '一跳都没有'}），已取消，换模型族", switch=True)
            state = "在跑"
        elif queued:
            state = "排队"
        elif done:
            r = done[0]; state = r["conclusion"]
            if r["conclusion"] == "failure" and r["id"] != L.get("seen_fail"):
                where, kind, ev = failed_info(r); L["seen_fail"] = r["id"]
                L["fails"] = L["fails"] + 1 if kind == L.get("fail_kind") else 1; L["fail_kind"] = kind
                if L["fails"] >= FAIL_MAX:
                    if L.get("alerted") != kind:
                        where_a = alert(f"{name} 连续 {L['fails']} 次同类失败（{kind}，{where}），最近 run {r['html_url']}；监工已停止自动重派，需要看日志")
                        L["alerted"] = kind; acts.append(f"{name}：连续 {L['fails']} 次{kind}失败 → 告警（{where_a}），停派")
                elif name == "story-walk" and where.endswith("/chain"):
                    acts.append("story-walk：埋错召回未达标（chain 红灯），不自动接正书，等改规则后重跑 eval")
                elif not cool:
                    if kind == "超时":
                        L["scale"] = max(0.25, L.get("scale", 1.0) / 2); redispatch(f"失败={kind}（{where}）→ 缩小批次到 {L['scale']:g}")
                    elif kind == "代码错误" and autofix(st, name, cfg, r, where, ev, dry, acts):
                        L["dispatched"] = time.time()
                    elif kind == "冲突":
                        if not dry: git_pull()
                        redispatch(f"失败={kind}（{where}：{ev[:60]}）→ 已 pull --rebase 拿最新")
                    else:
                        redispatch(f"失败={kind}（{where}{'：' + ev[:60] if ev else ''}，第 {L['fails']} 次）→ 换模型族", switch=True)
            elif r["conclusion"] == "success":
                L["fails"], L["fail_kind"], L["alerted"], L["scale"] = 0, "", "", 1.0
                if name in st.get("autofix", {}): st["autofix"][name].update(sig="", n=0, alerted="")
                if name == "full-reader" and o["reader_upto"] < 320 and not cool:   # D3 接力兜底
                    redispatch(f"读到第 {o['reader_upto']} 章未读完且没在跑")
        else:
            state = "无记录"
        if name == "datang-main": spin_check(st, rs, cfg, name, dry, acts)
        cells.append(f"{name}={state}{hbcell}{('(连败%d' % L['fails'] + ('·' + L['fail_kind'] if L['fail_kind'] else '') + ')') if L['fails'] else ''}")
        sigparts.append(f"{name}={state}|{L['fails']}")
    body = (f"walk 疑点{o['walk_suspects']}/真{o['walk_real']}/待裁{o['walk_pending']}｜已抽{o['walk_extracted']}章 走查{o['walk_passes']}遍"
            f"{'·DONE' if o['walk_done'] else ''}｜待重修{o['待重修']}条(repair {o['repair_json']})｜通读读到{o['reader_upto']}/320(第{o['reader_pass']}遍)"
            f"｜冷读{o['cold_done']}章｜召回{o['recall'] or '-'}｜补丁{o['patches']}")
    line = f"- {now_bj()}｜{body}｜" + " ".join(cells) + ("｜动作：" + "；".join(acts) if acts else "")
    sig = hashlib.md5((body + "|" + " ".join(sigparts)).encode()).hexdigest()[:12]
    daily = autofix_daily(st)
    changed = acts or sig != st.get("line_sig") or daily
    if dry: print(line if changed else "（无变化，不写进度行）" + line); return
    if changed:
        if not os.path.exists(PROG):
            os.makedirs(os.path.dirname(PROG), exist_ok=True)
            open(PROG, "w", encoding="utf-8").write("# 大唐理顺进度（supervisor/datang_watch.py 生成；只在有变化或有动作时写一行）\n\n")
        with open(PROG, "a", encoding="utf-8") as f: f.write(line + "\n" + (daily + "\n" if daily else ""))
        st["line_sig"] = sig
    jsave(STATE, st)
    summary("### 大唐理顺巡查\n" + line + ("" if changed else "\n（与上一行相比无变化、无动作：不写进度行）"))


if __name__ == "__main__":
    main(dry="--dry-run" in sys.argv)
