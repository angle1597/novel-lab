#!/usr/bin/env python3
"""qiusheng 事实账本 + 领地台账（novel/facts.md，机读 JSON 在末尾注释里；novel/state.md 是给人看的台账表）。
只由骨架/细纲流水线（单写者）更新；写章流水线只读。

每章账目（模型只填“发生了什么”，数由脚本算）：
  {"n":章号, "day":荒潮第几天, "upgrades":[{"facility":"摩天轮","to":2}], "gain":{"钢材":30}, "spend":{"零件":5},
   "staff_delta":+3, "threat":2, "test_ride":"升级后谁坐了第一趟（契纸规定契主宗铖）", "gone":[], "once":[]}
脚本校验（validate）：
  - 设施名只能是 book.json 里的12个；每次升级只能+1级；单章最多 max_upgrades_per_chapter 次；不超本卷等级上限 vol_level_cap
  - 升级成本 = upgrade_cost_per_level × 目标等级 × (大设施 big_factor)，脚本自动扣；
  - 吃喝：每人每天粮食1、净水1，脚本按天数差自动扣；
  - 资源任何时候不能为负；单章单项获得 ≤ 本卷 vol_gain_cap（粮食/净水另加 人数×(天数差+2)）；
  - 员工：单章变动 ≤ vol_staff_delta_cap，总数 ≤ vol_staff_cap，≥1；
  - 用电：所有设施“等级×基础功率”之和 ≤ 配电房等级对应容量（不够就不能升级，先升配电房）；
  - 威胁等级 ≤ 本卷 vol_threat_cap；有升级的章必须写 test_ride；
  - 天数不倒退；已退场角色不再出场；一次性事件不重复。"""
import json, os, re, copy

def _st(cfg): return cfg["state"]

def empty(cfg=None):
    s = _st(cfg) if cfg else None
    return {"upto": 0, "chapters": {}, "gone": {}, "once": {},
            "levels": ({f: s["start_levels"].get(f, 0) for f in s["facilities"]} if s else {}),
            "res": (dict(s["start_resources"]) if s else {}), "staff": (s["start_staff"] if s else 1), "day": 0}

def load(path, cfg=None):
    try: s = open(path, encoding="utf-8").read()
    except FileNotFoundError: return empty(cfg)
    m = re.search(r"<!-- LEDGER_JSON\n(.*?)\n-->", s, re.S)
    return json.loads(m.group(1)) if m else empty(cfg)

def num(x):
    try: return float(x)
    except Exception: return 0.0

def vol_of(n, vols):
    for k, (a, b) in enumerate(vols, 1):
        if a <= n <= b: return k
    return len(vols)

def up_cost(cfg, fac, to):
    s = _st(cfg); f = s["big_factor"] if fac in s["big"] else 1
    return {r: v * to * f for r, v in s["upgrade_cost_per_level"].items()}

def power_use(cfg, levels):
    s = _st(cfg)
    return sum(s["power_base_kw"].get(f, 0) * lv for f, lv in levels.items() if f != "配电房")

def power_cap(cfg, levels):
    caps = _st(cfg)["power_capacity_kw"]; lv = int(levels.get("配电房", 0))
    return caps[min(lv, len(caps) - 1)]

def state_at(L, cfg, upto):
    """从开书重放到第 upto 章，返回 (levels, res, staff, day)。"""
    s = _st(cfg); lv = {f: s["start_levels"].get(f, 0) for f in s["facilities"]}
    res = dict(s["start_resources"]); staff = s["start_staff"]; day = 0
    for k in sorted(L["chapters"], key=int):
        if int(k) > upto: break
        lv, res, staff, day, _ = step(cfg, lv, res, staff, day, L["chapters"][k])
    return lv, res, staff, day

def step(cfg, lv, res, staff, day, e):
    """应用一章账目，返回新状态和本章明细（不校验）。"""
    s = _st(cfg); lv = dict(lv); res = dict(res); det = {"cost": {}, "eat": {}}
    d = num(e.get("day")) or day
    dd = max(0, d - day)
    for r, per in s["daily_use_per_person"].items():
        use = per * staff * dd; res[r] = res.get(r, 0) - use; det["eat"][r] = use
    for g in e.get("gain") or {}: pass
    for r, v in (e.get("gain") or {}).items(): res[r] = res.get(r, 0) + num(v)
    for r, v in (e.get("spend") or {}).items(): res[r] = res.get(r, 0) - num(v)
    for u in e.get("upgrades") or []:
        f, to = str(u.get("facility", "")), int(num(u.get("to")))
        if f in lv:
            for r, c in up_cost(cfg, f, to).items():
                res[r] = res.get(r, 0) - c; det["cost"][r] = det["cost"].get(r, 0) + c
            lv[f] = to
    staff = int(staff + num(e.get("staff_delta")))
    return lv, res, staff, d, det

def _norm(e):
    for f in ("once", "gone", "upgrades"):
        v = e.get(f)
        if v in (None, "", "无", "none", "None"): e[f] = []
        elif isinstance(v, (str, dict)): e[f] = [v]
    e["upgrades"] = [u for u in e["upgrades"] if isinstance(u, dict)]
    for f in ("gain", "spend"):
        v = e.get(f)
        if not isinstance(v, dict): e[f] = {}
        else: e[f] = {str(k): num(x) for k, x in v.items() if num(x)}
    return e

def validate(L, entries, start, end, cfg, outline_texts):
    s = _st(cfg); vols = [tuple(v) for v in cfg["vols"]]; P = []; by = {}
    for e in entries:
        if not isinstance(e, dict): P.append(f"账目条目不是对象：{str(e)[:40]}"); continue
        try: by[int(e.get("n"))] = _norm(e)
        except Exception: P.append(f"账目条目缺章号：{str(e)[:60]}")
    for n in range(start, end + 1):
        if n not in by: P.append(f"第{n}章缺账目")
    lv, res, staff, day = state_at(L, cfg, start - 1)
    gone = dict(L["gone"]); once = dict(L["once"])
    for n in sorted(by):
        if not (start <= n <= end): continue
        e = by[n]; k = vol_of(n, vols); cap = s["vol_level_cap"][k - 1]
        d = num(e.get("day"))
        if e.get("day") in (None, ""): P.append(f"第{n}章没写 day（荒潮第几天）")
        elif d < day: P.append(f"第{n}章第{d:g}天早于上一章第{day:g}天")
        ups = e["upgrades"]
        if len(ups) > s["max_upgrades_per_chapter"]: P.append(f"第{n}章升级了{len(ups)}次，单章最多{s['max_upgrades_per_chapter']}次")
        seen = set()
        for u in ups:
            f, to = str(u.get("facility", "")), int(num(u.get("to")))
            if f not in lv: P.append(f"第{n}章升级的设施“{f}”不在设施表里（只能是：{'、'.join(s['facilities'])}）"); continue
            if f in seen: P.append(f"第{n}章{f}同一章升级两次"); continue
            seen.add(f)
            if to != lv[f] + 1: P.append(f"第{n}章{f}从{lv[f]}级直接到{to}级，每次只能升1级（应写 to={lv[f]+1}）")
            if to > cap: P.append(f"第{n}章{f}升到{to}级，超过卷{k}等级上限{cap}级")
        for r in list(e["gain"]) + list(e["spend"]):
            if r not in s["resources"]: P.append(f"第{n}章资源名“{r}”不在资源表里（只能是：{'、'.join(s['resources'])}）")
        gcap = s["vol_gain_cap"][k - 1]
        dd = max(0, (d or day) - day)
        for r, v in e["gain"].items():
            lim = gcap + (staff * (dd + 2) if r in s["daily_use_per_person"] else 0)
            if v < 0: P.append(f"第{n}章 gain 里{r}是负数（消耗写进 spend）")
            elif v > lim: P.append(f"第{n}章一次获得{r}{v:g}，超过本章上限{lim:g}（卷{k}单章{gcap}，吃喝类另加人数×(天数差+2)）")
        if any(v < 0 for v in e["spend"].values()): P.append(f"第{n}章 spend 里有负数")
        sd = num(e.get("staff_delta"))
        if abs(sd) > s["vol_staff_delta_cap"][k - 1]: P.append(f"第{n}章员工变动{sd:+g}人，超过卷{k}单章上限{s['vol_staff_delta_cap'][k-1]}")
        th = num(e.get("threat"))
        if th > s["vol_threat_cap"][k - 1]: P.append(f"第{n}章威胁等级{th:g}，超过卷{k}上限{s['vol_threat_cap'][k-1]}（别提前写后面卷的强敌）")
        if ups and not str(e.get("test_ride") or "").strip(): P.append(f"第{n}章有升级但没写 test_ride（升级后第一趟谁坐，契纸规定契主宗铖试乘）")
        lv2, res2, staff2, day2, det = step(cfg, lv, res, staff, day, e)
        neg = {r: v for r, v in res2.items() if v < 0}
        if neg:
            why = "；".join(f"{r}缺{-v:g}" for r, v in neg.items())
            P.append(f"第{n}章后资源变负：{why}（升级扣{det['cost'] or '无'}，{staff}人吃喝{dd:g}天扣{det['eat']}；本章 gain 要补够，或少升级/延后）")
        if staff2 < 1: P.append(f"第{n}章后员工人数{staff2}，不能少于1")
        if staff2 > s["vol_staff_cap"][k - 1]: P.append(f"第{n}章后员工{staff2}人，超过卷{k}上限{s['vol_staff_cap'][k-1]}")
        pu, pc = power_use(cfg, lv2), power_cap(cfg, lv2)
        if pu > pc: P.append(f"第{n}章后全园用电{pu}kW，超过配电房{lv2.get('配电房',0)}级容量{pc}kW（先升配电房，或别升这台）")
        lv, res, staff, day = lv2, res2, staff2, day2
        for g in e.get("gone") or []:
            g = str(g).strip()
            if g in gone: P.append(f"第{n}章又写{g}退场，但{g}第{gone[g]}章已退场")
            elif g: gone[g] = n
        for o in e.get("once") or []:
            o = str(o).strip(); key = re.sub(r"\W", "", o)
            for kk, v in once.items():
                k2 = re.sub(r"\W", "", kk)
                if key and k2 and (key == k2 or (len(key) >= 6 and (key in k2 or k2 in key))):
                    P.append(f"第{n}章一次性事件“{o}”与第{v}章“{kk}”重复"); break
            else:
                if o: once[o] = n
    for g, gn in gone.items():
        for n, t in outline_texts.items():
            if n > int(gn) and len(g) >= 2 and t and g in t and not re.search(r"回忆|遗物|照片|想起|提起|生前|悼念|托人带话|信里", t):
                P.append(f"第{n}章出现已退场角色{g}（第{gn}章退场）"); break
    return P, {"gone": gone, "once": once, "by": by}

def apply(L, res, end):
    for n, e in res["by"].items(): L["chapters"][str(n)] = e
    L["gone"], L["once"] = res["gone"], res["once"]
    L["upto"] = max(L["upto"], end)
    return L

def cut(L, frm):
    L["chapters"] = {k: v for k, v in L["chapters"].items() if int(k) < frm}
    L["gone"] = {k: v for k, v in L["gone"].items() if int(v) < frm}
    L["once"] = {k: v for k, v in L["once"].items() if int(v) < frm}
    L["upto"] = min(L["upto"], frm - 1)
    return L

def fmt_state(cfg, lv, res, staff):
    s = _st(cfg)
    levels = "，".join(f"{f}{lv.get(f,0)}级" for f in s["facilities"])
    rs = "，".join(f"{r}{res.get(r,0):g}" for r in s["resources"])
    return f"设施：{levels}；用电{power_use(cfg, lv)}/{power_cap(cfg, lv)}kW；资源：{rs}；在册员工（含宗铖）{staff}人"

def summary(L, cfg, upto=None):
    s = _st(cfg); upto = L["upto"] if upto is None else upto
    lv, res, staff, day = state_at(L, cfg, upto)
    vols = [tuple(v) for v in cfg["vols"]]; k = vol_of(max(upto, 1), vols)
    gone = [f"{g}（第{v}章）" for g, v in L["gone"].items() if int(v) <= upto]
    once = [f"{o}（第{v}章）" for o, v in L["once"].items() if int(v) <= upto]
    costs = "；".join(f"{f}升到L级花 " + "、".join(f"{r}{v}×L" for r, v in up_cost(cfg, f, 1).items()) for f in (s["big"][0], s["facilities"][1]))
    return "\n".join([
        f"- 账本截至第{upto}章（荒潮第{day:g}天）",
        f"- 领地台账：{fmt_state(cfg, lv, res, staff)}",
        f"- 规则（脚本强制）：设施每次只升1级，卷{k}等级上限{s['vol_level_cap'][k-1]}级；升级成本=每级基数×目标等级（大设施{('、'.join(s['big']))}×{s['big_factor']}），例：{costs}；"
        f"每人每天吃粮食1、净水1（按天数差自动扣）；全园用电=各设施等级×基础功率，不能超过配电房容量（配电房1–8级容量{s['power_capacity_kw'][1:]}kW）；单章最多升级{s['max_upgrades_per_chapter']}次；本卷威胁等级上限{s['vol_threat_cap'][k-1]}",
        "- 已退场角色（不得再以在场身份出场）：" + ("、".join(gone) or "无"),
        "- 已发生的一次性事件（不得重复）：" + ("；".join(once) or "无"),
    ])

def save(path, L, cfg):
    head = "# 事实账本 + 领地台账（脚本维护；摘要给人看，末尾注释里的 JSON 是机读账本，勿手改格式）\n\n"
    open(path, "w", encoding="utf-8").write(head + summary(L, cfg) + "\n\n<!-- LEDGER_JSON\n" + json.dumps(L, ensure_ascii=False, indent=0) + "\n-->\n")
    # 给人看的逐章台账表
    s = _st(cfg); rows = ["# 领地台账（逐章，脚本按 facts.md 重放生成，勿手改）", "",
            "| 章 | 天 | 升级 | 获得 | 支出 | 员工 | 威胁 | 用电/容量 | 资源存量 |", "|---|---|---|---|---|---|---|---|---|"]
    lv = {f: s["start_levels"].get(f, 0) for f in s["facilities"]}; res = dict(s["start_resources"]); staff = s["start_staff"]; day = 0
    rows.insert(2, "开书：" + fmt_state(cfg, lv, res, staff) + "\n")
    for k in sorted(L["chapters"], key=int):
        e = L["chapters"][k]
        lv, res, staff, day, det = step(cfg, lv, res, staff, day, e)
        up = "、".join(f"{u.get('facility')}→{u.get('to')}" for u in e.get("upgrades") or []) or "—"
        g = "、".join(f"{r}+{v:g}" for r, v in (e.get("gain") or {}).items()) or "—"
        sp = dict(e.get("spend") or {})
        for r, v in det["cost"].items(): sp[r] = sp.get(r, 0) + v
        sp = "、".join(f"{r}-{v:g}" for r, v in sp.items()) or "—"
        rs = " ".join(f"{r}{res.get(r,0):g}" for r in s["resources"])
        rows.append(f"| {k} | {day:g} | {up} | {g} | {sp} | {staff} | {num(e.get('threat')):g} | {power_use(cfg, lv)}/{power_cap(cfg, lv)} | {rs} |")
    rows.append("\n当前设施等级：" + "，".join(f"{f}{lv.get(f,0)}级" for f in s["facilities"]))
    open(os.path.join(os.path.dirname(path), "state.md"), "w", encoding="utf-8").write("\n".join(rows) + "\n")

def chapter_brief(L, cfg, n):
    """写章用：本章前后台账与增量（正文只许用这些数）。"""
    e = L["chapters"].get(str(n))
    if not e: return "（本章账目缺，正文不写具体资源和等级数字）"
    lv0, res0, st0, d0 = state_at(L, cfg, n - 1)
    lv1, res1, st1, d1, det = step(cfg, lv0, res0, st0, d0, e)
    ups = "；".join(f"{u.get('facility')}从{lv0.get(u.get('facility'),0)}级升到{u.get('to')}级（脚本扣成本：" + "、".join(f"{r}{v}" for r, v in up_cost(cfg, u.get('facility'), int(num(u.get('to')))).items()) + f"），试车：{e.get('test_ride','宗铖')}" for u in e.get("upgrades") or []) or "本章不升级设施"
    g = "、".join(f"{r}{v:g}" for r, v in (e.get("gain") or {}).items()) or "无"
    sp = "、".join(f"{r}{v:g}" for r, v in (e.get("spend") or {}).items()) or "无"
    return (f"荒潮第{d1:g}天。{ups}。本章获得：{g}；其他支出：{sp}；员工变动{num(e.get('staff_delta')):+g}人（章后共{st1}人）；威胁等级{num(e.get('threat')):g}。"
            f"章前台账：{fmt_state(cfg, lv0, res0, st0)}。章后台账：{fmt_state(cfg, lv1, res1, st1)}。")

def levels_at(L, cfg, n):
    return state_at(L, cfg, n)[0]
