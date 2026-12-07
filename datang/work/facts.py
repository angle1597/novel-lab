#!/usr/bin/env python3
"""事实账本 novel/facts.json（机器真源）→ novel/facts.md（给模型看）。按卷/章截断，写作与细纲只看得到“已经发生”的事实。"""
import os, re, json, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core

FJ = "novel/facts.json"
CN = {"元": 1, "正": 1, "腊": 12, "冬": 11, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

def cn_num(s):
    s = s.strip()
    if s.isdigit(): return int(s)
    if s in ("元", "正"): return 1
    if s in ("腊",): return 12
    if s in ("冬",): return 11
    if "十" in s:
        a, _, b = s.partition("十")
        return (CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0)
    return CN.get(s, 0)

def parse_time(t):
    """'贞观十九年十一月' → (0,19,11)；'永徽元年三月' → (1,1,3)；闰月 +0.5。解析不了返回 None。"""
    m = re.search(r"(贞观|永徽)([元一二三四五六七八九十\d]+)年(闰)?([正腊冬元一二三四五六七八九十\d]+)月", t or "")
    if not m: return None
    return (0 if m[1] == "贞观" else 1, cn_num(m[2]), cn_num(m[4]) + (0.5 if m[3] else 0))

def load():
    d = json.loads(core.rd(FJ) or "{}")
    for k in ("dead", "cities", "once", "marriages", "ranges"): d.setdefault(k, [])
    d.setdefault("status", {})
    if not any(x.get("hist") for x in d["dead"]):
        for name, when, how in cfg.HIST_DEAD:
            d["dead"].append({"name": name, "when": when, "chapter": 0, "vol": 0, "how": how + "（史实）", "hist": True})
    return d

def save(d):
    core.wr(FJ, json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    core.wr("novel/facts.md", render(d, 10 ** 6))

def _upto(x, chapter):
    return (x.get("chapter") or 0) < chapter

def dead_before(d, chapter, time_t=None):
    out = []
    for x in d["dead"]:
        if x.get("hist"):
            t = parse_time(x["when"])
            if time_t and t and t < time_t: out.append(x["name"])
            elif not time_t and t and t <= (0, 19, 10): out.append(x["name"])
        elif _upto(x, chapter):
            out.append(x["name"])
    return out

def render(d, chapter):
    """chapter 之前已发生的事实（不含 chapter 本身及以后）。"""
    L = ["# 事实账本（脚本维护；只列第%s章之前已发生的事）" % chapter if chapter < 10 ** 6 else "# 事实账本（脚本维护，全书）", ""]
    L.append("## 已死人物（此后不得以活人登场，只能被回忆、祭奠）")
    for x in d["dead"]:
        if x.get("hist") or _upto(x, chapter):
            L.append(f"- {x['name']}｜{x.get('when','')}｜{('第%s章' % x['chapter']) if x.get('chapter') else '史实'}｜{x.get('how','')}")
    L += ["", "## 已攻下或归附的城池"] + [f"- {x['name']}｜{x.get('when','')}｜第{x.get('chapter')}章" for x in d["cities"] if _upto(x, chapter)]
    L += ["", "## 已发生的一次性事件（不得再写一次）"] + [f"- {x['event']}｜卷{x.get('vol')}｜第{x.get('chapter')}章" for x in d["once"] if _upto(x, chapter)]
    L += ["", "## 婚姻与定亲"] + [f"- {x['desc']}｜第{x.get('chapter')}章" for x in d["marriages"] if _upto(x, chapter)]
    L += ["", "## 各卷时间（只往前走）"] + [f"- 卷{x['vol']}：第{x['lo']}章 {x['start']} → 第{x['hi']}章 {x['end']}" for x in d["ranges"] if x["hi"] < chapter]
    ks = sorted((int(k) for k in d["status"]), reverse=True)
    for k in ks:
        if cfg.VOLS[k - 1][1] < chapter:
            L += ["", f"## 人物与局势状态（截至卷{k}末）"] + [f"- {s}" for s in d["status"][str(k)]]
            break
    return "\n".join(L) + "\n"

def view(chapter):
    return render(load(), chapter)
