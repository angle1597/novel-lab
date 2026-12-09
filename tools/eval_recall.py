#!/usr/bin/env python3
"""埋错测召回·第二步：对埋错副本跑现有大事账抽取+对账，算召回率与误报（2026-12-10）。
复用 continuity/check.py（不另造抽取）：经环境变量把正文目录换成副本、输出目录换到 datang/eval/state/<轮次>/，
抽取缓存从正书台账 continuity/state_datang.json 起步，所以只有被埋错的章（指纹变了）和正书台账过期的章会重抽。
四个轮次（顺序固定）：
  baseA  正书 + 现有规则          → 基线（正书本来就有的问题，不算误报）
  seedA  埋错副本 + 现有规则       → 召回 A
  baseB  正书 + 升级规则（CONT_EXTRA=1：时间线、称谓官职、全员兵力、已克之地重克、死人开口）
  seedB  埋错副本 + 升级规则       → 召回 B
计分：某轮次比同规则基线“新冒出来”的问题（按 章+类型+原文 去重比较），落在答案 accept 的章且类型对得上 → 抓到；
新问题里对不上任何埋点的 → 误报（通顺类单列，因为重抽的章通顺抽查本来就会变）。
输出 datang/eval/召回报告.md、datang/eval/result.json。--only score 只重算分（不调模型）。
失败显性：任一轮 check.py 非零退出 → 报告照写（标明哪轮没跑完），本脚本退出码 2。"""
import argparse, collections, json, os, re, shutil, subprocess, sys, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EV = os.path.join(ROOT, "datang", "eval")
ST = os.path.join(EV, "state")
SEEDED = "datang/eval/seeded/chapters"
ROUNDS = [("baseA", None, False, None), ("seedA", SEEDED, False, "baseA"), ("baseB", None, True, "baseA"), ("seedB", SEEDED, True, "seedA")]
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")

def now(): return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def norm(s): return PUNCT.sub("", s or "")

def run_round(tag, chdir, extra, src, minutes, confirm_max):
    out = os.path.join(ST, tag); os.makedirs(out, exist_ok=True)
    seed_state = os.path.join(ST, src, "state_datang.json") if src else os.path.join(ROOT, "continuity", "state_datang.json")
    if not os.path.exists(os.path.join(out, "state_datang.json")):   # 断点续跑：本轮已有台账就接着用（抽取缓存/确认缓存都在里面）
        shutil.copy2(seed_state, os.path.join(out, "state_datang.json"))
    env = dict(os.environ, CONT_OUT=os.path.relpath(out, ROOT), CONT_CONFIRM_MAX=str(confirm_max), CONT_EXTRA="1" if extra else "0")
    if chdir: env["CONT_CHDIR"] = chdir
    else: env.pop("CONT_CHDIR", None)
    print(f"===== {tag}：正文={'埋错副本' if chdir else '正书'} 规则={'升级' if extra else '现有'} =====", flush=True)
    r = subprocess.run([sys.executable, "continuity/check.py", "--book", "datang", "--minutes", str(minutes), "--workers", "3"], cwd=ROOT, env=env)
    return r.returncode

def issues(tag):
    p = os.path.join(ST, tag, "state", "queue_datang.json")
    if not os.path.exists(p): return None, 0
    d = json.load(open(p, encoding="utf-8")); return d.get("issues", []), d.get("pending", 0)

def key(x): return (x["n"], x["kind"], norm(x.get("quote", ""))[:24])

def score(seeds, base, run):
    bk = {key(x) for x in base}
    new = [x for x in run if key(x) not in bk]
    hit = {}; used = set()
    for s in seeds:
        for i, x in enumerate(new):
            if any(x["n"] == a["n"] and x["kind"] in a["kinds"] for a in s["accept"]):
                hit.setdefault(s["id"], []).append(x); used.add(i)
    fp_ = [x for i, x in enumerate(new) if i not in used and x["kind"] != "通顺"]
    flu = [x for i, x in enumerate(new) if i not in used and x["kind"] == "通顺"]
    return hit, fp_, flu

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--only", default="", help="score=只重算分")
    ap.add_argument("--minutes", type=int, default=50); ap.add_argument("--confirm-max", type=int, default=300)
    a = ap.parse_args()
    ans = json.load(open(os.path.join(EV, "answers.json"), encoding="utf-8")); seeds = ans["seeds"]
    rc = {}
    if a.only != "score":
        if not os.path.isdir(os.path.join(ROOT, SEEDED)): sys.exit("埋错副本不存在，先跑 python3 tools/seed_errors.py")
        for tag, chdir, extra, src in ROUNDS:
            rc[tag] = run_round(tag, chdir, extra, src, a.minutes, a.confirm_max)
    res = {"at": now(), "exit_codes": rc, "rounds": {}}
    L = [f"# 埋错测召回报告 · 《大唐》（{now()} 北京时间，tools/eval_recall.py 生成）", "",
         "- 埋错：20 个（人死又活、官职倒退、时间倒流、事件重演、兵力对不上各 4），答案 datang/eval/answers.json；副本由 tools/seed_errors.py 生成，正书未动。",
         "- 计分：只看比同规则正书基线新冒出来的问题；落在埋点章且类型对上算抓到。误报＝新冒出且对不上埋点的（通顺类单列）。",
         "- 达标线：召回 ≥80%（16/20）。", ""]
    for tag_base, tag_run, lab in (("baseA", "seedA", "A 现有规则"), ("baseB", "seedB", "B 升级规则（CONT_EXTRA=1）")):
        base, _ = issues(tag_base); run, pend = issues(tag_run)
        if base is None or run is None:
            L += [f"## {lab}", "", f"- **没跑完**（{tag_base if base is None else tag_run} 无结果，退出码 {rc}）", ""]; continue
        hit, fp_, flu = score(seeds, base, run)
        n = len(hit); by = collections.Counter(s["type"] for s in seeds if s["id"] in hit)
        miss = [s for s in seeds if s["id"] not in hit]
        res["rounds"][lab] = {"recall": n / len(seeds), "hit": sorted(hit), "miss": [s["id"] for s in miss], "false_pos": len(fp_), "fluency_new": len(flu), "pending_confirm": pend}
        L += [f"## {lab}：召回 {n}/{len(seeds)} = {n * 100 // len(seeds)}%　误报 {len(fp_)} 条（另通顺变动 {len(flu)} 条）　待确认未完 {pend} 条", ""]
        L += ["| 类型 | 抓到 |", "|---|---|"] + [f"| {t} | {by.get(t, 0)}/4 |" for t in ans["by_type"]] + [""]
        L += ["漏抓："] + [f"- {s['id']} 第{s['chapter']}章 {s['type']}：{s['why']}｜埋的句子：“{s['text']}”" for s in miss] or ["- 无"]
        L += ["", "误报（新冒出、对不上埋点）："] + [f"- 第{x['n']}章 {x['kind']}：{x['desc'][:60]}｜“{x['quote'][:40]}”" for x in fp_[:30]] or ["- 无"]
        L += [""]
    bA, _ = issues("baseA"); bB, _ = issues("baseB")
    if bA is not None and bB is not None:
        ka = {key(x) for x in bA}; newreal = [x for x in bB if key(x) not in ka]
        res["real_book_new_by_B"] = len(newreal)
        L += [f"## 升级规则在正书上新查出的问题：{len(newreal)} 条（尚未送修；召回达标后再接进正书连贯性审查）", ""]
        L += [f"- 第{x['n']}章 {x['kind']}：{x['desc'][:60]}｜“{x['quote'][:40]}”" for x in sorted(newreal, key=lambda y: y["n"])[:60]] or ["- 无"]
    rb = res["rounds"].get("B 升级规则（CONT_EXTRA=1）", {}).get("recall")
    L += ["", "## 结论", "", ("- 升级规则召回达标（≥80%），可在 continuity.yml 打开 CONT_EXTRA=1。" if rb is not None and rb >= 0.8 else
                             "- 召回未达标：按上面漏抓类型再改抽取提示/对账规则，重跑 eval-recall 工作流。" if rb is not None else "- 本轮未出结果，见退出码。")]
    if any(v != 0 for v in rc.values()): L += [f"- **有轮次非零退出：{rc}**（模型不可用或抽取失败，见运行日志）"]
    open(os.path.join(EV, "召回报告.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    json.dump(res, open(os.path.join(EV, "result.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(L[:40]))
    if any(v != 0 for v in rc.values()): sys.exit(2)

if __name__ == "__main__":
    main()
