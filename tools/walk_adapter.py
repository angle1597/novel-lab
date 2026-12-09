#!/usr/bin/env python3
"""story_walk 适配层（2026-12-10）：给手术刀修稿（tools/surgical_fix.py）和通读读者（tools/full_reader.py）用的两个小接口，
不改 tools/story_walk.py 本体（那边由“大唐理顺”车道维护），只调用它公开的 Book / extract_one / walk / load_recs。
  local_conflicts(texts)：texts={章号: 正文}（本章及前后 2 章，可含改过的候选正文）。改过的章按指纹缓存重抽状态（1 次模型调用/章，缓存命中不花钱），
      其余章用已有抽取缓存，整书顺序记账（纯脚本），返回涉及这几章的冲突 [{key, chs, type, desc}]。
  confirm(c_old, n, q_old, q_new, desc)：通读读者报的跨章矛盾，查 story_walk 最近一次对账（datang/continuity/walk/conflicts.json）：
      同一对章有冲突且裁决真/存疑 → (True, ...)；裁决假 → (False, ...)；账里没有 → (None, ...)（账覆盖不到的类型，调用方只认文本核实）。"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import story_walk as SW

_BK = {}
def _book():
    if "b" not in _BK: _BK["b"] = SW.Book("datang")
    return _BK["b"]

def local_conflicts(texts, deadline=None):
    bk = _book(); deadline = deadline or float(os.getenv("DATANG_DEADLINE") or (time.time() + 1800))
    recs, _missing = SW.load_recs(bk, real=True)
    win = set(texts)
    for n, t in texts.items():
        if not t: continue
        rec, _ = SW.extract_one(bk, n, t, deadline)   # 指纹缓存；没变的章不调模型
        recs[n] = rec
    conf, _ = SW.walk(bk, dict(sorted(recs.items())))
    out = []
    for c in conf:
        if c.get("n") in win or c.get("ref_n") in win:
            out.append({"key": f"{c['type']}|{c['n']}|{c['ref_n']}|{SW.QM.norm(c.get('quote', ''))[:16]}", "chs": [c["n"], c["ref_n"]],
                        "type": c["type"], "desc": c.get("desc", "")})
    return out

def confirm(c_old, n, q_old, q_new, desc):
    p = os.path.join(ROOT, "datang", "continuity", "walk", "conflicts.json")
    d = SW.jload(p, {}) or {}
    hits = [c for c in d.get("conflicts", []) if {c.get("n"), c.get("ref_n")} == {c_old, n} or (c.get("n") == n and abs(int(c.get("ref_n") or 0) - c_old) <= 2)]
    if not hits: return None, "状态账里无此冲突（仅文本核实）"
    v = [c.get("verdict") for c in hits]
    if any(x in ("真", "存疑") for x in v): return True, f"状态账核实：{hits[0]['type']}"
    if all(x == "假" for x in v): return False, "状态账裁决为假"
    return None, "状态账待裁决（仅文本核实）"
