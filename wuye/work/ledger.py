#!/usr/bin/env python3
"""细纲层事实账本 wuye/novel/facts.md：阳寿账、已生效规则、已退场角色、一次性事件。
账本 JSON 存在 facts.md 末尾的 <!-- LEDGER_JSON ... --> 注释里，上面是给人和模型看的摘要。
只由细纲流水线（单写者）更新；写章流水线只读。
每批细纲必须附带逐章账目，validate() 机械检查：阳寿花费与设定集代价表一致、单章反噬/回填不超上限、
卷内净扣不超预算、规则编号不重复、撤销的规则必须存在、已退场角色不再出场、一次性事件不重复。"""
import json, os, re

def empty():
    return {"upto": 0, "chapters": {}, "rules": {}, "gone": {}, "once": {}}

def load(path):
    try: s = open(path, encoding="utf-8").read()
    except FileNotFoundError: return empty()
    m = re.search(r"<!-- LEDGER_JSON\n(.*?)\n-->", s, re.S)
    return json.loads(m.group(1)) if m else empty()

def num(x):
    try: return float(x)
    except Exception: return 0.0

def chapter_cost(e):
    return sum(num(r.get("cost_months")) for r in e.get("new_rules") or [])

def net(e):
    """本章净扣阳寿（月）：规则花费 + 反噬 - 回填。"""
    return chapter_cost(e) + num(e.get("penalty_months")) - num(e.get("earned_months"))

def totals(L, upto=None):
    used = sum(net(e) for k, e in L["chapters"].items() if upto is None or int(k) <= upto)
    return used

def vol_of(n, vols):
    for k, (a, b) in enumerate(vols, 1):
        if a <= n <= b: return k
    return len(vols)

def summary(L, cfg, upto=None):
    """给模型看的账本摘要；upto=n 时只到第 n 章（写章时不泄露后面细纲）。"""
    lc = cfg["ledger"]; upto = upto if upto is not None else L["upto"]
    used = totals(L, upto)
    rules = {k: v for k, v in L["rules"].items() if int(v["chapter"]) <= upto}
    active = [f"{k}「{v['text']}」（{v['scope']}，第{v['chapter']}章起，花{v['cost_months']}月）" for k, v in rules.items()
              if not (v.get("ended") and int(v["ended"]) <= upto)]
    ended = [f"{k}（第{v['ended']}章失效）" for k, v in rules.items() if v.get("ended") and int(v["ended"]) <= upto]
    gone = [f"{k}（第{v}章）" for k, v in L["gone"].items() if int(v) <= upto]
    once = [f"{k}（第{v}章）" for k, v in L["once"].items() if int(v) <= upto]
    last = L["chapters"].get(str(upto), {})
    return "\n".join([
        f"- 账本截至第{upto}章（第{last.get('day','?')}天）",
        f"- 沈一阳寿：账本起点{lc['start_lifespan_months']}个月，累计净扣{used:.1f}个月，剩余约{lc['start_lifespan_months']-used:.1f}个月（{lc['note']}）",
        f"- 代价表（必须遵守）：" + "，".join(f"{k}{v}月" for k, v in lc["cost_by_scope_months"].items()) + f"；{lc['cost_note']}",
        "- 生效中的通知：" + ("；".join(active) or "无"),
        "- 已失效的通知：" + ("；".join(ended) or "无"),
        "- 已死亡/已退场角色（不得再以活人身份出场）：" + ("、".join(gone) or "无"),
        "- 已发生的一次性事件（不得重复发生）：" + ("；".join(once) or "无"),
    ])

def validate(L, entries, start, end, cfg, outline_texts):
    """entries: [{n, day, new_rules:[{id,text,scope,cost_months}], ended_rules:[id], penalty_months, earned_months, gone:[name], once:[event]}]"""
    lc = cfg["ledger"]; vols = [tuple(v) for v in cfg["vols"]]; P = []
    by = {}
    for e in entries:   # 模型常把单条 once/gone/ended_rules/new_rules 写成字符串或对象，统一成列表
        if isinstance(e, dict):
            for f in ("once", "gone", "ended_rules", "new_rules"):
                v = e.get(f)
                if v in (None, "", "无", "none", "None"): e[f] = []
                elif isinstance(v, (str, dict)): e[f] = [v]
            e["new_rules"] = [r for r in e["new_rules"] if isinstance(r, dict)]
    for e in entries:
        try: by[int(e.get("n"))] = e
        except Exception: P.append(f"账目条目缺章号：{str(e)[:60]}")
    for n in range(start, end + 1):
        if n not in by: P.append(f"第{n}章缺账目")
    rules = dict(L["rules"]); gone = dict(L["gone"]); once = dict(L["once"])
    prev_day = num(L["chapters"].get(str(start - 1), {}).get("day", 0))
    used = totals(L, start - 1)
    for n in sorted(by):
        if not (start <= n <= end): continue
        e = by[n]; day = num(e.get("day"))
        if day and prev_day and day < prev_day: P.append(f"第{n}章第{day:g}天早于上一章第{prev_day:g}天")
        prev_day = day or prev_day
        for r in e.get("new_rules") or []:
            rid, sc, c = str(r.get("id", "")), str(r.get("scope", "")), num(r.get("cost_months"))
            if not re.fullmatch(r"R\d+", rid): P.append(f"第{n}章规则编号“{rid}”不对，必须是 R+数字"); continue
            if rid in rules: P.append(f"第{n}章规则编号{rid}已在第{rules[rid]['chapter']}章用过")
            base = lc["cost_by_scope_months"].get(sc)
            if base is None: P.append(f"第{n}章规则{rid}范围“{sc}”不在代价表里（只能是{'/'.join(lc['cost_by_scope_months'])}）")
            elif not (base * 0.99 <= c <= base * lc["cost_max_factor"] + 1e-6):
                P.append(f"第{n}章规则{rid}（{sc}）花了{c:g}个月，代价表规定{base:g}–{base*lc['cost_max_factor']:g}个月")
            if re.search(r"守则第|系统", str(r.get("text", ""))): P.append(f"第{n}章规则{rid}用了守则/系统字样")
            rules[rid] = {"text": str(r.get("text", ""))[:80], "scope": sc, "cost_months": c, "chapter": n}
        for rid in e.get("ended_rules") or []:
            rid = str(rid)
            if rid not in rules: P.append(f"第{n}章撤销了不存在的规则{rid}")
            elif rules[rid].get("ended"): P.append(f"第{n}章撤销的规则{rid}早已失效")
            else: rules[rid] = {**rules[rid], "ended": n}
        pen, earn = num(e.get("penalty_months")), num(e.get("earned_months"))
        if pen < 0 or earn < 0: P.append(f"第{n}章反噬/回填不能是负数")
        if pen > lc["per_chapter_penalty_max"]: P.append(f"第{n}章反噬{pen:g}个月，超过单章上限{lc['per_chapter_penalty_max']}")
        if earn > lc["per_chapter_earned_max"]: P.append(f"第{n}章回填{earn:g}个月，超过单章上限{lc['per_chapter_earned_max']}")
        used += net(e)
        for g in e.get("gone") or []:
            g = str(g).strip()
            if g in gone: P.append(f"第{n}章又写{g}退场，但{g}第{gone[g]}章已退场")
            elif g: gone[g] = n
        for o in e.get("once") or []:
            o = str(o).strip(); key = re.sub(r"\W", "", o)
            for k, v in once.items():
                kk = re.sub(r"\W", "", k)
                if key and kk and (key == kk or (len(key) >= 6 and (key in kk or kk in key))):
                    P.append(f"第{n}章一次性事件“{o}”与第{v}章“{k}”重复"); break
            else:
                if o: once[o] = n
    for k, (a, b) in enumerate(vols, 1):
        if a <= end and b >= start:
            vol_used = sum(net(e) for kk, e in L["chapters"].items() if a <= int(kk) < start) + \
                       sum(net(by[n]) for n in by if a <= n <= min(b, end))
            budget = lc["vol_net_budget_months"][k - 1]
            if vol_used > budget: P.append(f"卷{k}到第{min(b,end)}章已净扣阳寿{vol_used:.1f}个月，超过本卷预算{budget}个月")
    if used > lc["start_lifespan_months"] * 0.9: P.append(f"累计净扣{used:.1f}个月，阳寿快扣光了，不合理")
    # 已退场角色不得再出场（之前就退场的人出现在这批细纲里）
    for g, gn in gone.items():
        for n, t in outline_texts.items():
            if n > int(gn) and len(g) >= 2 and g in t and not re.search(r"回忆|遗物|照片|遗像|想起|提起|生前|悼念", t):
                P.append(f"第{n}章细纲里出现已退场角色{g}（第{gn}章退场）"); break
    return P, {"rules": rules, "gone": gone, "once": once, "by": by}

def apply(L, res, end):
    for n, e in res["by"].items(): L["chapters"][str(n)] = e
    L["rules"], L["gone"], L["once"] = res["rules"], res["gone"], res["once"]
    L["upto"] = max(L["upto"], end)
    return L

def cut(L, frm):
    """删除第 frm 章起的账目（重生细纲时用）。"""
    L["chapters"] = {k: v for k, v in L["chapters"].items() if int(k) < frm}
    L["rules"] = {k: ({kk: vv for kk, vv in v.items() if kk != "ended"} if v.get("ended") and int(v["ended"]) >= frm else v)
                  for k, v in L["rules"].items() if int(v["chapter"]) < frm}
    L["gone"] = {k: v for k, v in L["gone"].items() if int(v) < frm}
    L["once"] = {k: v for k, v in L["once"].items() if int(v) < frm}
    L["upto"] = min(L["upto"], frm - 1)
    return L

def save(path, L, cfg):
    head = "# 事实账本（细纲层，脚本维护；摘要给人看，末尾注释里的 JSON 是机读账本，勿手改格式）\n\n"
    open(path, "w", encoding="utf-8").write(head + summary(L, cfg) + "\n\n<!-- LEDGER_JSON\n" + json.dumps(L, ensure_ascii=False, indent=0) + "\n-->\n")
