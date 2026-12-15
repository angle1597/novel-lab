#!/usr/bin/env python3
"""自动监工·第一层（2026-12-09）：确定性决策表，主循环零模型调用。设计见 research/自动监工设计.md。
借 voocel/ainovel-cli 的“事实层确定”：每轮 ① 只读收集事实 → ② 按决策表（RULES，有序、可穷举）推导动作 → ③ 执行 →
④ 每条决策写 supervisor/decisions.jsonl（可回放），章节状态机写 supervisor/checkpoint.json（崩溃后按步续跑）。

用法（仓库根目录，需 GH_TOKEN）：
  python3 supervisor/supervisor.py              # 完整一轮：收事实→决策→执行→写状态.md；GITHUB_OUTPUT 输出 alt=[...] 给换模型族 job
  python3 supervisor/supervisor.py --settle     # 只结算换模型族重写的结果（alt job 之后跑）：过了就清，没过就放行
  python3 supervisor/supervisor.py --dry-run    # 只打印决策，不改文件、不 dispatch

章节状态机（每本书每章）：
  （无记录）─卡住─▶ alt_requested ─alt 过门槛─▶ passed
                        │ alt 仍不过 / 申请超过 ALT_TIMEOUT_H 小时没人做
                        ▼
                     released（写进 research/精修清单.d/监工放行.<书>.md，下一章继续；诡异小区缺章的草稿转正占位）
“卡住”的事实定义（沿用各书自己的上限，不另设）：
  datang  work/state/repair/NNN.json 的 rq ≥ 2（复核 + 待修队列 2 次都没过，review.py QMAX）
  wuye    缺章的待修草稿 draft_tries ≥ 3 且重置重写次数 ≥ 3（queue_status 的 stuck）
  wuye    fixq.json 修稿队列 tries ≥ 2 仍未 done 的定稿章（修满上限）
"""
import argparse, ast, calendar, glob, json, os, re, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, SUP, P, now_bj, jload, jsave, api, runs, active, dispatch, job_log, summary

ALT_TIMEOUT_H = 3            # 申请换模型族重写后最多等 3 小时（前进优先于完美）
ALT_PREFER = "groq,zai,modelscope"
ALT_GROUPS, ALT_PER_GROUP = 2, 4   # 每轮最多 2 个（书,卷）× 4 章去换族重写（alt job 2 路并行、每路 45 分钟）   # 各书默认链以 Gemini/Gemma 打头，换族就把这三家提前
DISPATCH_COOLDOWN_MIN = 40   # 同一工作流监工最多 40 分钟派一次
LOG_SCAN_MAX = 12            # 每轮最多读 12 个 job 日志（找额度用尽）
WATCH = ["datang-main.yml", "wuye.yml", "wuye-review.yml", "qiusheng.yml", "continuity.yml", "originality.yml", "watchdog.yml", "supervisor.yml"]
QUOTA_SCAN = ["datang-main.yml", "wuye.yml", "wuye-review.yml", "qiusheng.yml", "continuity.yml", "originality.yml", "outline-revise.yml"]

CK = os.path.join(SUP, "checkpoint.json"); DEC = os.path.join(SUP, "decisions.jsonl")
GRANTS = os.path.join(SUP, "alt_grants.json"); DONE = os.path.join(SUP, "alt_done.json")
QUOTA = os.path.join(SUP, "quota.json"); REPORTS = os.path.join(SUP, "reports.json"); STATUS = os.path.join(SUP, "状态.md")
RELEASE_MD = lambda b: P("research", "精修清单.d", f"监工放行.{b}.md")

A = None   # argparse 结果
DECISIONS = []


def decide(rule, fact, action, result=""):
    d = {"at": now_bj(), "rule": rule, "fact": fact, "action": action, "result": result}
    DECISIONS.append(d); print(f"[{rule}] {fact} → {action} {result}")
    return d


# ───────────────────────── ① 事实（只读） ─────────────────────────
def datang_vols():
    src = open(P("datang/work/cfg.py"), encoding="utf-8").read()
    return ast.literal_eval(re.search(r"^VOLS\s*=\s*(\[.*?\])\s*$", src, re.M).group(1))


def wuye_vols():
    return [tuple(x) for x in json.load(open(P("wuye/book.json"), encoding="utf-8"))["vols"]]


def vol_of(vols, n):
    return next(k for k, (a, b) in enumerate(vols, 1) if a <= n <= b)


def read_json_line(path):
    s = open(path, encoding="utf-8").read().strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return json.loads(s.splitlines()[-1])


def facts_datang():
    vols = datang_vols(); stuck = {}; queue_live = 0
    for f in sorted(glob.glob(P("datang/work/state/repair/*.json"))):
        d = read_json_line(f); n = int(d.get("n") or os.path.basename(f)[:3])
        if int(d.get("rq") or 0) >= 2: stuck[n] = {"kind": "repair", "vol": vol_of(vols, n), "reason": str(d.get("reason", ""))[:160]}
        else: queue_live += 1
    have = {int(m.group(1)) for x in os.listdir(P("datang/novel/chapters")) if (m := re.match(r"第(\d{3})章\.md$", x))}
    missing = [n for n in range(1, vols[-1][1] + 1) if n not in have]
    unreviewed = [k for k in range(2, len(vols) + 1) if not os.path.exists(P(f"datang/work/state/review/vol{k}.done"))]
    return {"stop": os.path.exists(P("datang/STOP")), "stuck": stuck, "missing": missing, "queue_live": queue_live,
            "unreviewed_vols": unreviewed, "has_work": bool(missing or queue_live or unreviewed)}


def facts_wuye():
    sys.path.insert(0, P("wuye/work")); import queue_status as QS
    vols = wuye_vols(); stuck = {}
    for k, (a, b) in enumerate(vols, 1):
        q = QS.queued(k); st = QS.review_state(k)
        for n in range(a, b + 1):
            rec = st.get(str(n), {})
            if not QS.have(n) and n in q and QS.draft(n) and rec.get("draft_tries", 0) >= QS.DRAFT_MAX and QS.resets(n) >= QS.RESET_MAX:
                stuck[n] = {"kind": "draft", "vol": k, "reason": "待修草稿修满3轮且从头重写3次仍未过门槛"}
    for k, e in QS.fixq_load().items():
        n = int(k)
        if n in stuck or not QS.have(n): continue
        if not e.get("done") and int(e.get("tries", 0)) >= QS.FIXQ_MAX:
            stuck[n] = {"kind": "fixq", "vol": vol_of(vols, n), "reason": "修稿队列修满上限：" + "；".join(r[:60] for r in e.get("reasons", []))[:160]}
    s = QS.status()
    return {"stop": os.path.exists(P("wuye/STOP")), "stuck": stuck, "write_vols": s["write_vols"], "review_vols": s["review_vols"],
            "has_work": bool(s["write_vols"] or s["review_vols"])}


def facts_qiusheng():
    import subprocess
    out = subprocess.run([sys.executable, P("qiusheng/work/status.py")], capture_output=True, text=True, check=True).stdout
    kv = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    return {"stop": os.path.exists(P("qiusheng/STOP")), "ovols": json.loads(kv.get("ovols", "[]")), "wvols": json.loads(kv.get("wvols", "[]")),
            "hold": int(kv.get("hold", 0) or 0),
            "write_enabled": os.path.exists(P("qiusheng/WRITE_ENABLED")), "chapters": int(kv.get("chapters", 0))}


def facts_lanes():
    out = {wf: [{"id": r["id"], "status": r["status"]} for r in active(wf)] for wf in ["datang-main.yml", "wuye.yml", "wuye-review.yml"]}
    # 2026-12-09 v2：qiusheng 各模式各排各的队（run-name “qiusheng <mode>”），按模式分车道
    qa = active("qiusheng.yml")
    for m in ("outline", "repair", "write", "bible"):
        out[f"qiusheng.yml#{m}"] = [{"id": r["id"], "status": r["status"]} for r in qa if (r.get("display_title") or "").endswith(" " + m)]
    return out


def failed_sig(run):
    jobs = api(f"/actions/runs/{run['id']}/jobs?per_page=50").get("jobs", [])
    bad = []
    for j in jobs:
        if j.get("conclusion") == "failure":
            st = [s["name"] for s in j.get("steps", []) if s.get("conclusion") == "failure"]
            bad.append(re.sub(r"\s*\(.*\)$", "", j["name"]) + ":" + ",".join(st))   # matrix 的 (5) 去掉，同一 job 不同卷算同一种错
    return "|".join(sorted(set(bad))) or "run 失败但没有失败 job（多半是取消/超时）", [j["id"] for j in jobs if j.get("conclusion") == "failure"]


# ───────────────────────── ② 决策表 + ③ 执行 ─────────────────────────
def release(book, n, info, ck):
    """放行：确定性搬动，不调模型。返回 (ok, 说明)。"""
    line = f"- [ ] 第{n}章｜监工放行（{now_bj()}）：{' '.join(str(info.get('reason','')).split())}｜精修时按原因修；"
    if book == "datang":
        src = P(f"datang/work/state/repair/{n:03d}.json")
        if not os.path.exists(src): return False, "待修记录已不在（可能被书自己的流程修好/移走）"
        os.makedirs(P("datang/work/state/repair_released"), exist_ok=True)
        shutil.move(src, P(f"datang/work/state/repair_released/{n:03d}.json"))
        line += "原待修记录移到 datang/work/state/repair_released/"
    elif info["kind"] == "draft":
        d, c = P(f"wuye/work/repair/第{n:03d}章.md"), P(f"wuye/novel/chapters/第{n:03d}章.md")
        if os.path.exists(c): return False, "正文已存在，不覆盖"
        if not os.path.exists(d): return False, "草稿不见了"
        txt = open(d, encoding="utf-8").read()
        if len(re.sub(r"\s", "", txt)) < 1200: return False, f"草稿只有{len(txt)}字，太短，不能占位，上报第二层"
        shutil.copyfile(d, c); os.makedirs(P("wuye/work/repair/released"), exist_ok=True)
        shutil.move(d, P(f"wuye/work/repair/released/第{n:03d}章.md"))
        cc = len(re.sub(r"\s", "", txt))
        line += f"未过门槛的草稿已转正占位（约{cc}字）" + ("，字数不足，精修时用 tools/beat_extend.py 补节拍" if cc < 2800 else "")
        if re.match(r"#\s*第\d+章\s*(章名|标题)?\s*$", txt.split("\n", 1)[0]): line += "；标题是占位“章名”，精修时按细纲补章名"
    else:   # wuye fixq 修满：正文不动，只记精修清单
        line += "正文保持当前版本，修稿队列不再空转"
    md = RELEASE_MD(book); os.makedirs(os.path.dirname(md), exist_ok=True)
    if not os.path.exists(md):
        open(md, "w", encoding="utf-8").write(f"# 监工放行清单·{book}\n\n自动监工第一层生成：重试满上限 + 换模型族重写 1 次仍不过的章，先放行让全书往前走，完本后精修阶段逐条处理。\n格式同 research/精修清单.md。\n\n")
    open(md, "a", encoding="utf-8").write(line + "\n")
    return True, line


def chapter_rules(book, F, ck, grants, done, alt_out, cand):
    """R2–R5：卡章状态机（R1 批换族在 grant_rules）。"""
    cks = ck.setdefault("chapters", {}).setdefault(book, {})
    for n, info in sorted(F["stuck"].items()):
        key = f"{book}:{n}"; c = cks.get(str(n))
        if c and c["stage"] == "released": continue
        if not c or c["stage"] in ("passed", "waiting"):
            if not A.settle: cand.append((book, n, info))   # 本轮由 grant_rules 统一挑批次
            continue
        r = done.get(key)
        # 换族重写过了门槛的章下一轮就不在 stuck 里（走 R2）；还在 stuck 里说明仍没过，放行
        if r or time.time() - c["at"] > ALT_TIMEOUT_H * 3600:
            why = "换族重写仍未过：" + str(r.get("note", ""))[:80] if r else f"申请换族后 {ALT_TIMEOUT_H} 小时没人做"
            if A.dry: decide("R3 放行", f"{book} 第{n}章 {why}", "（dry-run 不执行）"); continue
            ok, msg = release(book, n, info, ck)
            if ok:
                c.update(stage="released", released_at=now_bj(), why=why); grants.pop(key, None)
                decide("R3 换族仍不过→放行", f"{book} 第{n}章 {why}", "写入监工放行清单，下一章继续", "已放行")
            else:
                c.update(stage="release_failed", why=msg)
                report(f"release:{book}:{n}", "放行失败", f"{book} 第{n}章：{msg}", [])
                decide("R5 放行失败→上报", f"{book} 第{n}章", "上报第二层", msg)
        elif not A.settle:
            alt_out.add((book, info["vol"]))   # 还没做：本轮继续派 alt job
    # 已经不卡了的章（书自己修好了）：状态机收尾
    for k, c in cks.items():
        if c["stage"] in ("alt_requested", "waiting") and int(k) not in F["stuck"]:
            c["stage"] = "passed"; grants.pop(f"{book}:{k}", None)
            decide("R2 已不卡", f"{book} 第{k}章", "清掉换族申请", "通过")


PRIO = {"draft": 0, "repair": 1, "fixq": 2}   # 缺章的草稿最要紧（决定能不能完本），其次大唐待修，最后诡异修稿队列


def grant_rules(cand, ck, grants, alt_out):
    """R1：卡章 → 换模型族重写 1 次。每轮最多 ALT_GROUPS 个（书,卷）、每组 ALT_PER_GROUP 章，其余记 waiting 下轮再批（等待不计时）。"""
    groups = {}
    for book, n, info in sorted(cand, key=lambda x: (PRIO[x[2]["kind"]], x[0], x[1])):
        groups.setdefault((book, info["vol"]), []).append((n, info))
    busy = set(alt_out)   # 已批未做的组本轮继续做，占名额
    for (book, vol), items in groups.items():
        take = (book, vol) in busy or len(busy) < ALT_GROUPS
        if take: busy.add((book, vol))
        cks = ck["chapters"].setdefault(book, {})
        for i, (n, info) in enumerate(items):
            if take and i < ALT_PER_GROUP:
                cks[str(n)] = {"stage": "alt_requested", "at": time.time(), "kind": info["kind"], "vol": vol, "prefer": ALT_PREFER}
                grants[f"{book}:{n}"] = {"book": book, "n": n, "kind": info["kind"], "vol": vol, "prefer": ALT_PREFER, "at": now_bj()}
                decide("R1 卡章→换模型族重写1次", f"{book} 第{n}章 {info['kind']}：{info['reason'][:60]}", f"批换族（{ALT_PREFER}）")
                alt_out.add((book, vol))
            elif str(n) not in cks or cks[str(n)]["stage"] != "waiting":
                cks[str(n)] = {"stage": "waiting", "kind": info["kind"], "vol": vol, "why": "排队等换族名额"}
                decide("R1 卡章排队", f"{book} 第{n}章 {info['kind']}", "本轮名额满，下轮批")


def lane_rules(F, ck):
    """R6：车道空闲但有活就派；STOP 跳过。"""
    last = ck.setdefault("dispatched", {}); L = F["lanes"]
    plan = []
    if F["datang"]["stop"]: decide("R0 STOP", "datang/STOP 存在", "跳过")
    elif F["datang"]["has_work"]: plan.append(("datang-main.yml", {}, f"缺章{len(F['datang']['missing'])}、待修可修{F['datang']['queue_live']}、未复核卷{F['datang']['unreviewed_vols']}"))
    if F["wuye"]["stop"]: decide("R0 STOP", "wuye/STOP 存在", "跳过")
    else:
        if F["wuye"]["write_vols"]: plan.append(("wuye.yml", {}, f"缺章卷{F['wuye']['write_vols']}"))
        if F["wuye"]["review_vols"]: plan.append(("wuye-review.yml", {"vols": json.dumps(F["wuye"]["review_vols"])}, f"待复核卷{F['wuye']['review_vols']}"))
    q = F["qiusheng"]
    if q["stop"]: decide("R0 STOP", "qiusheng/STOP 存在", "跳过")
    else:
        if q["ovols"]: plan.append(("qiusheng.yml#outline", {"mode": "outline"}, f"细纲未齐卷{q['ovols']}"))
        if q["hold"]: plan.append(("qiusheng.yml#repair", {"mode": "repair"}, f"细纲 hold {q['hold']} 章待重做"))
        if q["write_enabled"] and q["wvols"]: plan.append(("qiusheng.yml#write", {"mode": "write"}, f"正文未齐卷{q['wvols']}"))
        elif not q["write_enabled"]: decide("R9 闸门", "qiusheng/WRITE_ENABLED 不存在", "不写正文")
    for key, inputs, why in plan:
        wf = key.split("#")[0]
        if L.get(key):
            decide("R6 车道忙", f"{wf} 有 {len(L[key])} 个 run 在跑/排队", "不派", why); continue
        if time.time() - last.get(key, 0) < DISPATCH_COOLDOWN_MIN * 60:
            decide("R6 冷却", f"{wf} 空闲有活（{why}）", f"{DISPATCH_COOLDOWN_MIN} 分钟内已派过，等下一轮"); continue
        if A.dry or A.settle: decide("R6 空闲有活", f"{wf}：{why}", "（本轮不派）"); continue
        dispatch(wf, inputs); last[key] = time.time()
        decide("R6 车道空闲但有活→派", f"{key}：{why}", f"dispatch {inputs or '默认参数'}", "已触发")


def quota_rules(ck):
    """R7：读最近结束的 job 日志，把“日额度用完”的熔断记到 quota.json（各书 llm.py 开局就跳过）。"""
    q = jload(QUOTA, {}); now = time.time(); scanned = ck.setdefault("scanned_jobs", []); n = 0
    q = {k: v for k, v in q.items() if float(v.get("until", 0)) > now}
    for wf in QUOTA_SCAN:
        for r in runs(wf, 4):
            if n >= LOG_SCAN_MAX: break
            if now - calendar.timegm(time.strptime(r["updated_at"], "%Y-%m-%dT%H:%M:%SZ")) > 6 * 3600: continue   # 只看 6 小时内动过的 run
            for j in api(f"/actions/runs/{r['id']}/jobs?per_page=30").get("jobs", []):
                if j.get("status") != "completed" or j["id"] in scanned or n >= LOG_SCAN_MAX: continue
                n += 1; scanned.append(j["id"])
                for m in re.finditer(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\S*\s.*?\[llm\] 熔断 (\S+) (\d+)秒：(.*)$", job_log(j["id"]), re.M):
                    ts = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
                    key, secs, why = m.group(2), int(m.group(3)), m.group(4).strip()
                    if not re.search(r"日额度|余额", why): continue   # 每分钟限流、超时不跨 run 记
                    until = min(ts + secs, ts + 86400)
                    if until > now and float(q.get(key, {}).get("until", 0)) < until:
                        q[key] = {"until": until, "why": why, "seen_bj": now_bj(ts), "until_bj": now_bj(until), "wf": wf, "run": r["id"]}
                        decide("R7 额度用尽→切下一个免费源", f"{key} {why}（{wf} run {r['id']}）", f"记 quota.json，到 {now_bj(until)} 前所有 run 跳过")
    ck["scanned_jobs"] = scanned[-400:]
    if not A.dry: jsave(QUOTA, q)
    return q


def report(rid, title, detail, run_ids, wf=""):
    R = jload(REPORTS, {})
    if rid in R: return False
    R[rid] = {"title": title, "detail": detail, "runs": run_ids, "wf": wf, "at": now_bj(), "status": "open"}
    if not A.dry: jsave(REPORTS, R)
    return True


def failure_rules(ck):
    """R8：同一工作流最近 2 次结束的 run 都失败且失败点相同（自愈 2 次没好）→ 上报第二层。"""
    for wf in WATCH:
        done_runs = [r for r in runs(wf, 8) if r["status"] == "completed" and r.get("conclusion") not in ("cancelled", "skipped")][:2]
        if len(done_runs) < 2 or any(r["conclusion"] != "failure" for r in done_runs): continue
        (s1, j1), (s2, j2) = failed_sig(done_runs[0]), failed_sig(done_runs[1])
        if s1 != s2: decide("R8 连续失败但错误不同", f"{wf}：{s1} / {s2}", "不上报，下轮再看"); continue
        rid = f"{wf}:{done_runs[1]['id']}:{done_runs[0]['id']}"
        if report(rid, f"{wf} 连续2次同一处失败", s1, [done_runs[0]["id"], done_runs[1]["id"]], wf):
            decide("R8 同一错误连续2次→上报第二层", f"{wf}：{s1}", f"reports.json 新增 {rid}")


# ───────────────────────── ④ 状态 ─────────────────────────
def write_status(F, ck, q):
    L = [f"# 自动监工状态（{now_bj()} 北京时间，第一层 supervisor.py 生成，每轮覆盖）", ""]
    L += ["## 车道", "| 工作流 | 在跑/排队 |", "|---|---|"] + [f"| {wf} | {len(v)} |" for wf, v in F["lanes"].items()] + [""]
    L += ["## 书", f"- 大唐：缺章 {len(F['datang']['missing'])}，可修待修 {F['datang']['queue_live']}，卡章 {sorted(F['datang']['stuck'])}，未复核卷 {F['datang']['unreviewed_vols']}{'，STOP' if F['datang']['stop'] else ''}",
          f"- 诡异小区：待写卷 {F['wuye']['write_vols']}，待复核卷 {F['wuye']['review_vols']}，卡章 {len(F['wuye']['stuck'])} 章{'，STOP' if F['wuye']['stop'] else ''}",
          f"- 游乐园：细纲未齐卷 {F['qiusheng']['ovols']}，正文 {F['qiusheng']['chapters']} 章，正文闸门 {'已开' if F['qiusheng']['write_enabled'] else '关（等用户确认）'}", ""]
    L += ["## 卡章状态机", "| 书 | 章 | 类型 | 阶段 | 说明 |", "|---|---|---|---|---|"]
    for b, m in ck.get("chapters", {}).items():
        for n, c in sorted(m.items(), key=lambda x: int(x[0])):
            if c["stage"] != "passed": L.append(f"| {b} | {n} | {c.get('kind','')} | {c['stage']} | {c.get('why', c.get('prefer',''))[:60]} |")
    L += ["", "## 免费源额度（日额度用尽的模型）", "| 模型（熔断名） | 用尽时间 | 预计恢复 | 原因 |", "|---|---|---|---|"]
    L += [f"| {k} | {v.get('seen_bj','')} | {v.get('until_bj','')} | {v.get('why','')[:40]} |" for k, v in sorted(q.items())] or ["| （本轮没发现日额度用尽） | | | |"]
    R = jload(REPORTS, {}); op = {k: v for k, v in R.items() if v.get("status") == "open"}
    L += ["", f"## 上报第二层（未诊断 {len(op)}）"] + [f"- {k}：{v['title']}｜{v['detail'][:100]}" for k, v in op.items()]
    L += ["", "## 本轮决策"] + [f"- [{d['rule']}] {d['fact'][:90]} → {d['action']} {d['result']}" for d in DECISIONS]
    open(STATUS, "w", encoding="utf-8").write("\n".join(L) + "\n")
    summary("\n".join(L))


def main():
    global A
    ap = argparse.ArgumentParser(); ap.add_argument("--settle", action="store_true"); ap.add_argument("--dry-run", dest="dry", action="store_true")
    A = ap.parse_args()
    ck = jload(CK, {}); grants = jload(GRANTS, {}); done = jload(DONE, {})
    F = {"datang": facts_datang(), "wuye": facts_wuye(), "qiusheng": facts_qiusheng(), "lanes": facts_lanes()}
    alt_out = set(); cand = []; ck.setdefault("chapters", {})
    for b in ("datang", "wuye"):
        if F[b]["stop"]: decide("R0 STOP", f"{b}/STOP 存在", "卡章也不处理"); continue
        chapter_rules(b, F[b], ck, grants, done, alt_out, cand)
    if not A.settle: grant_rules(cand, ck, grants, alt_out)
    if F["datang"]["stuck"] == {} and F["wuye"]["stuck"] == {}: decide("R1 卡章", "两本书都没有重试满上限的章", "无事")
    lane_rules(F, ck)
    q = quota_rules(ck) if not A.settle else jload(QUOTA, {})
    if not A.settle: failure_rules(ck)
    if A.dry: print(json.dumps(sorted(alt_out))); return
    ck["updated_bj"] = now_bj(); jsave(CK, ck); jsave(GRANTS, grants)
    with open(DEC, "a", encoding="utf-8") as f:
        for d in DECISIONS: f.write(json.dumps(d, ensure_ascii=False) + "\n")
    write_status(F, ck, q)
    alt = [{"book": b, "vol": v} for b, v in sorted(alt_out)]
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f: f.write(f"alt={json.dumps(alt)}\n")
    print("alt=" + json.dumps(alt))


if __name__ == "__main__":
    main()
