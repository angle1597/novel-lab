"""2026-12-09 Hark：诡异修稿队列分拣（只动标点与队列，不动文字内容）。
1 定稿章里成对半角双引号 → 全角“”（同 export_book.fullwidth 的引号部分，逐行配对，单行奇数个不动）
2 删除已作废的旧排版理由（叙事段过长/对话没有独段：12-08 起改标准番茄排版，导出时 relayout 处理）
3 剩余未完成且 tries>=2 的，tries 重置为 1，再给一次修稿（换模型）"""
import json, re, os, sys
ROOT = "wuye"; FQ = f"{ROOT}/work/review/fixq.json"
q = json.load(open(FQ, encoding="utf-8")); quotes = dropped = retry = closed = 0
def fixq_line(l):
    if l.count('"') % 2: return l
    out, o = [], True
    for ch in l:
        if ch == '"': out.append("“" if o else "”"); o = not o
        else: out.append(ch)
    return "".join(out)
for k, e in q.items():
    if e.get("done"): continue
    p = f"{ROOT}/novel/chapters/第{int(k):03d}章.md"
    if os.path.exists(p):
        t = open(p, encoding="utf-8").read(); t2 = "\n".join(fixq_line(l) for l in t.split("\n"))
        if t2 != t: open(p, "w", encoding="utf-8").write(t2); quotes += 1
    rs = []
    for r in e["reasons"]:
        if r.startswith("格式修稿") and ("叙事段过长" in r or "对话没有独段" in r) and "引号" not in r: dropped += 1; continue
        rs.append(r)
    e["reasons"] = rs
    if not rs: e["done"] = True; e["note"] = "旧排版理由作废，关闭"; closed += 1; continue
    if int(e.get("tries", 0)) >= 2: e["tries"] = 1; retry += 1
json.dump(q, open(FQ, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"引号修{quotes}章；删旧排版理由{dropped}条；关闭{closed}；重给一次{retry}")
