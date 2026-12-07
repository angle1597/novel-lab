#!/usr/bin/env python3
"""活账本（2026-12-08 按总编指导落地）：伏笔账本、人物状态卡、数字账，全部由脚本从每章状态文件
work/state/ch/NNN.json 里的增量累加出来（模型只报增量，不让它自己算余额）。各写作路只写自己章的状态文件，互不冲突。
每章 track 时模型报：
  hooks_new   [{"desc":"新埋的伏笔","plan":"计划在第几章/哪一卷回收"}]
  hooks_touch ["本章提到但未回收的伏笔编号"]   hooks_close ["本章回收的伏笔编号"]
  people      [{"name","place","post","goal","state"}]  （本章出场且有变化的人物）
  numbers     [{"item":"直属兵力","delta":-30,"init":null,"unit":"人"}]  first time 给 init（当前值），之后只给 delta
  ending      本章实际结尾方式（从 shape.ENDINGS 的冒号前名称里选）
  check       写前约束卡核对 {"must":true,"forbid_hit":false,"time":true,"ending":true,"why":""}
render(n) 生成写第 n 章用的账本块：本章出场人物的状态卡（首次登场/久别回归置顶）、未回收伏笔（超期/40章未提及标红）、数字当前值。"""
import os, re, sys, json, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core
from core import rd, N

def _st(m):
    try: return json.loads(rd(f"{cfg.STATE}/ch/{m:03d}.json") or "{}")
    except Exception: return {}

def build(n):
    """累加第 1..n-1 章的增量。返回 dict(hooks, people, numbers, last_seen, endings)。"""
    hooks, people, nums, seen, endings = {}, {}, {}, {}, {}
    for m in range(1, n):
        s = _st(m)
        if not s: continue
        for i, h in enumerate(s.get("hooks_new") or []):
            if isinstance(h, dict) and h.get("desc"):
                hid = f"F{m}-{i+1}"
                hooks[hid] = {"id": hid, "desc": str(h["desc"])[:80], "plan": str(h.get("plan", ""))[:20], "born": m, "last": m, "open": True}
        for hid in s.get("hooks_touch") or []:
            if str(hid) in hooks: hooks[str(hid)]["last"] = m
        for hid in s.get("hooks_close") or []:
            if str(hid) in hooks: hooks[str(hid)].update(open=False, closed=m, last=m)
        for p in s.get("people") or []:
            if isinstance(p, dict) and p.get("name"):
                cur = people.setdefault(p["name"], {"name": p["name"], "first": m})
                cur.update({k: str(v)[:40] for k, v in p.items() if k in ("place", "post", "goal", "state") and v})
                cur["last"] = m
        for x in s.get("numbers") or []:
            if not isinstance(x, dict) or not x.get("item"): continue
            it = str(x["item"])[:16]; cur = nums.get(it)
            try:
                if cur is None and x.get("init") not in (None, ""): nums[it] = {"v": float(x["init"]), "unit": x.get("unit", ""), "at": m}
                elif cur is not None and x.get("delta") not in (None, "", 0): cur["v"] += float(x["delta"]); cur["at"] = m
            except (TypeError, ValueError): pass
        for w in re.split(r"[、，,/ ]", s.get("who", "") or ""):
            if w.strip(): seen[w.strip()] = m
        if s.get("ending"): endings[m] = s["ending"]
    return {"hooks": hooks, "people": people, "numbers": nums, "seen": seen, "endings": endings}

def _num(v): return str(int(v)) if float(v).is_integer() else f"{v:.1f}"

def plan_ch(plan):
    m = re.search(r"(\d+)", plan or ""); return int(m.group(1)) if m and "章" in (plan or "") else None

def render(n, names):
    L = build(n); out = []
    ppl = L["people"]
    top, rest = [], []
    prior = None
    for x in names:
        if x in ("陆兴汉", "兴汉"): continue
        p = ppl.get(x)
        if not p:
            if prior is None: prior = "".join(str(_st(m).get("summary", "")) + json.dumps(_st(m).get("facts") or [], ensure_ascii=False) for m in range(1, n))
            if x not in prior and x not in rd("novel/01-设定集.md"): top.append(f"- 【首次登场】{x}：前文没出现过，登场要交代身份")
            continue
        elif n - p.get("last", n) >= 15: top.append(f"- 【久别回归，距上次{n - p['last']}章】{x}：在{p.get('place','?')}，{p.get('post','')}，目标：{p.get('goal','')}，{p.get('state','')}")
        else: rest.append(f"- {x}：在{p.get('place','?')}，{p.get('post','')}，目标：{p.get('goal','')}，{p.get('state','')}")
    if top or rest: out.append("【本章出场人物状态卡（截至上一章，脚本累加）】\n" + "\n".join(top + rest))
    opn = [h for h in L["hooks"].values() if h["open"]]
    if opn:
        lines = []
        for h in sorted(opn, key=lambda h: h["born"])[-25:]:
            pc = plan_ch(h["plan"]); flag = ""
            if pc and pc < n: flag = "【已超计划回收章】"
            elif n - h["last"] >= 40: flag = f"【已{n - h['last']}章未提】"
            lines.append(f"- {h['id']}{flag}：{h['desc']}（第{h['born']}章埋，计划{h['plan'] or '未定'}）")
        out.append("【未回收伏笔（编号供回报用；能顺手推进就推进，不要硬塞）】\n" + "\n".join(lines))
    if L["numbers"]:
        out.append("【数字账（脚本累加的当前值，正文数字必须与此一致；本章变化只报增量）】\n" +
                   "\n".join(f"- {k}：{_num(v['v'])}{v['unit']}（第{v['at']}章更新）" for k, v in L["numbers"].items()))
    return "\n".join(out)

def recent_endings(n, k=2):
    out = []
    for m in range(n - 1, max(0, n - 1 - k), -1):
        e = _st(m).get("ending")
        if e: out.append(e)
    return out

def alerts(upto):
    """汇总用：超期/久未提及的伏笔清单。"""
    L = build(upto + 1); out = []
    for h in L["hooks"].values():
        if not h["open"]: continue
        pc = plan_ch(h["plan"])
        if pc and pc < upto: out.append(f"{h['id']} 超过计划回收章（第{pc}章）未回收：{h['desc']}")
        elif upto - h["last"] >= 40: out.append(f"{h['id']} 已{upto - h['last']}章未提及：{h['desc']}")
    return out

def render_md(upto):
    L = build(upto + 1)
    md = [f"# 活账本（脚本累加，截至第{upto}章）", "", "## 伏笔", "| 编号 | 内容 | 埋设 | 计划回收 | 最近提及 | 状态 |", "|---|---|---|---|---|---|"]
    md += [f"| {h['id']} | {h['desc']} | {h['born']} | {h['plan']} | {h['last']} | {'未回收' if h['open'] else '已回收@' + str(h.get('closed'))} |" for h in L["hooks"].values()]
    md += ["", "## 人物状态", "| 人物 | 所在 | 官职/身份 | 目标 | 状态 | 最近出场 |", "|---|---|---|---|---|---|"]
    md += [f"| {p['name']} | {p.get('place','')} | {p.get('post','')} | {p.get('goal','')} | {p.get('state','')} | {p.get('last','')} |" for p in L["people"].values()]
    md += ["", "## 数字账", "| 项 | 当前值 | 更新章 |", "|---|---|---|"]
    md += [f"| {k} | {_num(v['v'])}{v['unit']} | {v['at']} |" for k, v in L["numbers"].items()]
    al = alerts(upto)
    md += ["", "## 伏笔告警"] + ([f"- {a}" for a in al] or ["（无）"])
    return "\n".join(md) + "\n"
