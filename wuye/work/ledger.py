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

def income(e):
    """2026-12-08 加：本章“违规业主被规则扣掉的阳寿归物业”入账（月）。只算登记了来源规则的条目。"""
    return sum(num(x.get("months")) for x in e.get("income") or [] if isinstance(x, dict))

def net(e):
    """本章净扣阳寿（月）：规则花费 + 反噬 + 被追索扣回 - 回填 - 违规扣寿入账。"""
    return chapter_cost(e) + num(e.get("penalty_months")) + num(e.get("clawback_months")) - num(e.get("earned_months")) - income(e)

def balance(L, cfg, upto):
    return cfg["ledger"]["start_lifespan_months"] - totals(L, upto)

def income_totals(L, upto=None):
    es = [e for k, e in L["chapters"].items() if upto is None or int(k) <= upto]
    return sum(income(e) for e in es), sum(num(e.get("clawback_months")) for e in es)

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
    inc, claw = income_totals(L, upto); ic = lc.get("income") or {}
    inc_line = (f"- 违规扣寿入账（第{ic['from_chapter']}章起，规则见设定集“违规扣寿归物业”）：累计入账{inc:.1f}个月，被对账追索扣回{claw:.1f}个月；"
                f"每笔必须登记来源规则编号，单笔≤{ic['per_entry_max']}月、单章≤{ic['per_chapter_max']}月，同一违规者只入账一次；"
                f"累计每入账{ic['audit_every']}个月，{ic['audit_within']}章内必有一次对账/追索（扣回≥{ic['clawback_min']}个月）") if ic else ""
    return "\n".join([x for x in [
        f"- 账本截至第{upto}章（第{last.get('day','?')}天）",
        f"- 沈一阳寿：账本起点{lc['start_lifespan_months']}个月，累计净扣{used:.1f}个月，剩余约{lc['start_lifespan_months']-used:.1f}个月（{lc['note']}）",
        f"- 代价表（必须遵守）：" + "，".join(f"{k}{v}月" for k, v in lc["cost_by_scope_months"].items()) + f"；{lc['cost_note']}",
        "- 生效中的通知：" + ("；".join(active) or "无"),
        "- 已失效的通知：" + ("；".join(ended) or "无"),
        "- 已死亡/已退场角色（不得再以活人身份出场）：" + ("、".join(gone) or "无"),
        "- 已发生的一次性事件（不得重复发生）：" + ("；".join(once) or "无"),
        inc_line,
    ] if x])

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
    floor = (lc.get("income") or {}).get("floor", lc["start_lifespan_months"] * 0.1)
    if lc["start_lifespan_months"] - used < floor: P.append(f"累计净扣{used:.1f}个月，余额{lc['start_lifespan_months']-used:.1f}个月低于底线{floor}，阳寿快扣光了，不合理")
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


def validate_income(L, cfg, start, end, upd):
    """2026-12-08：违规扣寿入账校验。upd: {n: {"income":[{from,rule,months,how}], "audit":str, "clawback_months":x}}。
    检查：入账起始章、来源规则在当章有效、单笔/单章上限、同一违规者只入账一次、对账追索按时发生且扣回够数、余额不跌破底线不超过上限。
    返回 (问题列表, 新账本副本)。"""
    import copy
    lc = cfg["ledger"]; ic = lc["income"]; P = []; L2 = copy.deepcopy(L)
    seen = {}
    for k, e in L2["chapters"].items():
        if int(k) < start:
            for x in e.get("income") or []: seen[str(x.get("from", "")).strip()] = int(k)
    for n in range(start, end + 1):
        e = L2["chapters"].get(str(n))
        if e is None: P.append(f"第{n}章没有账目"); continue
        u = upd.get(n) or {}
        inc = u.get("income") or []
        if isinstance(inc, dict): inc = [inc]
        inc = [x for x in inc if isinstance(x, dict) and num(x.get("months")) > 0]
        if inc and n < ic["from_chapter"]: P.append(f"第{n}章早于第{ic['from_chapter']}章，不能入账"); inc = []
        tot = 0
        for x in inc:
            src, rid, m = str(x.get("from", "")).strip(), str(x.get("rule", "")).strip(), num(x.get("months"))
            r = L2["rules"].get(rid)
            if not src: P.append(f"第{n}章有一笔入账没写违规者")
            elif src in seen: P.append(f"第{n}章违规者“{src}”在第{seen[src]}章已入账过，同一人只入账一次")
            else: seen[src] = n
            if not r: P.append(f"第{n}章入账来源规则“{rid}”不存在（必须是账本里已有的通知编号）")
            elif int(r["chapter"]) > n or (r.get("ended") and int(r["ended"]) < n): P.append(f"第{n}章入账来源规则{rid}在本章不生效（第{r['chapter']}章起{('，第'+str(r['ended'])+'章失效') if r.get('ended') else ''}）")
            if m > ic["per_entry_max"]: P.append(f"第{n}章“{src}”一笔入账{m:g}个月，超过单笔上限{ic['per_entry_max']}")
            tot += m
        if tot > ic["per_chapter_max"]: P.append(f"第{n}章入账合计{tot:g}个月，超过单章上限{ic['per_chapter_max']}")
        claw = num(u.get("clawback_months")); aud = str(u.get("audit") or "").strip()
        if claw and not aud: P.append(f"第{n}章有扣回{claw:g}个月但没写对账/追索事件")
        e["income"] = [{"from": str(x.get("from", "")).strip()[:30], "rule": str(x.get("rule", "")).strip(), "months": num(x.get("months")), "how": str(x.get("how", "")).strip()[:80]} for x in inc]
        e["audit"] = aud[:100]; e["clawback_months"] = claw
    # 对账追索：累计入账每跨过一条 audit_every 线，跨线后 audit_within 章内必须有一次带扣回的对账
    cum = 0; due = []; lines = 0
    for n in range(1, end + 1):
        e = L2["chapters"].get(str(n)) or {}
        if e.get("audit") and num(e.get("clawback_months")) >= ic["clawback_min"] and due: due.pop(0)
        if due and n > due[0] + ic["audit_within"] and n >= start: P.append(f"累计入账在第{due[0]}章跨过{ic['audit_every']}的整数倍，第{due[0]+1}–{due[0]+ic['audit_within']}章里没有对账/追索（扣回≥{ic['clawback_min']}个月）"); due.pop(0)
        cum += income(e)
        while cum >= (lines + 1) * ic["audit_every"]: lines += 1; due.append(n)
    if due and end >= due[0] + ic["audit_within"]: P.append(f"第{due[0]}章后{ic['audit_within']}章内缺对账/追索")
    start_life = lc["start_lifespan_months"]
    for n in range(start, end + 1):
        b = start_life - totals(L2, n)
        if b < ic["floor"]: P.append(f"第{n}章后余额{b:.1f}个月，低于底线{ic['floor']}个月（前面多入账，或让本章违规者多扣）")
        if b > ic["ceiling"]: P.append(f"第{n}章后余额{b:.1f}个月，高于上限{ic['ceiling']}个月（入账太多，没有紧张感）")
    return P, L2
