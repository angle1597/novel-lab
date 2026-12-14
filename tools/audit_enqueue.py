#!/usr/bin/env python3
"""把外部核查工单（audit_orders/NNN.json）写进待修队列 datang/work/state/repair/NNN.json（2026-12-14）。
reason 以“通读读者：”开头，逐条“【级·外部核查】…”，review.py 会拆成手术刀问题单；改不动的整章重写。
每章只收：本章为首个章号的高/中条；跨章的“拼接/重复/回滚/两遍/三遍”高条，所涉各章都收（删重复稿要动后一章）。
用法：python3 tools/audit_enqueue.py [--sev 高中] [--range 1-320]"""
import argparse, glob, json, os, re, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OD = os.path.join(ROOT, "datang/work/review/audit_orders"); RQ = os.path.join(ROOT, "datang/work/state/repair")
ap = argparse.ArgumentParser(); ap.add_argument("--sev", default="高中"); ap.add_argument("--range", default="1-320"); a = ap.parse_args()
lo, hi = map(int, a.range.split("-")); os.makedirs(RQ, exist_ok=True)
SPL = re.compile(r"拼接|重复|回滚|两遍|三遍|两稿|重演")
END = ("【高·外部核查·完结】全书最后一章：删掉“扶桑那边出事了”式新钩子和未完成动作，319章密信操盘手、安市粮草秘密两条钩当章收束交代；"
       "婚礼不得倒回重演；结尾写成完本收束（大局已定、人物各有归宿、留余韵），末尾另起一行写“（全书完）”。")
now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
cnt = 0
for n in range(lo, hi + 1):
    p = os.path.join(OD, f"{n:03d}.json")
    if not os.path.exists(p): continue
    its = [x for x in json.load(open(p, encoding="utf-8"))["items"] if x["sev"] in a.sev and (x["primary"] == n or (x["sev"] == "高" and SPL.search(x["text"])))]
    lines = [f"【{x['sev']}·外部核查】" + re.sub(r"\s+", " ", x["text"].replace("**", ""))[:600] for x in its]
    if n == 320: lines.insert(0, END)
    if not lines: continue
    r = "通读读者：外部全书核查工单（只改本章；数字先在本章内自洽并与前文对齐；拼接重复保留一稿、删另一稿并缝好时间线）\n" + "\n".join(lines[:14])
    json.dump({"n": n, "reason": r, "at": now, "src": "audit-2026-12-14"}, open(os.path.join(RQ, f"{n:03d}.json"), "w", encoding="utf-8"), ensure_ascii=False); cnt += 1
print("入队", cnt, "章")
