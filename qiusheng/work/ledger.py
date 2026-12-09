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
                if key and k2 and (key == k2 or (min(len(key), len(k2)) >= 6 and (key in k2 or k2 in key))):
                    P.append(f"第{n}章一次性事件“{o}”与第{v}章“{kk}”重复"); break
            else:
                if o: once[o] = n
    back = {}
    for o, on in once.items():
        for g in gone:
            if g in o and re.search(r"返园|回园|归队|回来|重回|复工", o): back[g] = min(back.get(g, 10**6), int(on))
    for g, gn in gone.items():
        for n, t in outline_texts.items():
            if g in back and n >= back[g]: continue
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
    fx = e.get("gain_fix") or {}
    if fx: g += "（其中" + "、".join(f"{r}{v:g}" for r, v in fx.items()) + "是对账补上的进项：细纲没写来路就按情节顺手交代一句，拆旧件、搜刮、伙房省下、应急指挥部配给或交易，别写成凭空出现）"
    return (f"荒潮第{d1:g}天。{ups}。本章获得：{g}；其他支出：{sp}；员工变动{num(e.get('staff_delta')):+g}人（章后共{st1}人）；威胁等级{num(e.get('threat')):g}。"
            f"章前台账：{fmt_state(cfg, lv0, res0, st0)}。章后台账：{fmt_state(cfg, lv1, res1, st1)}。")

def levels_at(L, cfg, n):
    return state_at(L, cfg, n)[0]


# ======================= 2026-12-09 v2：资源账代码直接修（不靠模型做算术） =======================
# 根因（12-09 审查）：开局库存只够一次大设施1级升级（摩天轮1级扣木料12，第4章配电房2级再扣24，开局木料只有20），
# 模型只会按“一级基数”填 gain、不会按 等级×大设施系数 和 人数×天数 算，校验4次不过后“收最优稿”把负数写进账本，
# 负数一路滚下去，后面每段都在同一个窟窿上报错。修法：模型只管“发生了什么”，数字由 autofix 按规则补齐。
def autofix(cfg, entries, base_state=None, vols=None):
    """按章顺序修账目（原地改 entries，返回修改说明列表）。规则：
    to 一律改成当前级+1；超卷上限/不在设施表/同章重复的升级删掉；有升级没写 test_ride 补“宗铖”；
    威胁、员工变动、员工总数夹到卷上限；用电超了先在本章补升配电房（有名额且不超上限），不行就删最后一个耗电升级；
    单章获得超上限的削到上限；资源变负就在本章补 gain（不超上限），还不够往前几章摊，再不够删本章升级；补的量记在 gain_fix。"""
    s = _st(cfg); vols = vols or [tuple(v) for v in cfg["vols"]]; notes = []
    by = sorted((e for e in entries if isinstance(e, dict) and str(e.get("n", "")).strip().isdigit()), key=lambda e: int(e["n"]))
    for e in by: _norm(e)
    lv, res, staff, day = base_state or ({f: s["start_levels"].get(f, 0) for f in s["facilities"]}, dict(s["start_resources"]), s["start_staff"], 0)
    hist = []   # (entry, staff_before, dd, lim_by_res)
    i = 0
    while i < len(by):
        e = by[i]; n = int(e["n"]); k = vol_of(n, vols); cap = s["vol_level_cap"][k - 1]
        d = num(e.get("day"))
        if e.get("day") in (None, "") or d < day: e["day"] = day; d = day; notes.append(f"第{n}章 day 改为{day:g}")
        ups, seen = [], set()
        for u in e["upgrades"]:
            f = str(u.get("facility", ""))
            if f not in lv or f in seen: notes.append(f"第{n}章删掉无效升级{f}"); continue
            to = lv[f] + 1
            if to > cap: notes.append(f"第{n}章{f}已到卷上限{cap}级，删掉这次升级"); continue
            if int(num(u.get("to"))) != to: notes.append(f"第{n}章{f} to {u.get('to')}→{to}")
            u["to"] = to; seen.add(f); ups.append(u)
        e["upgrades"] = ups[: s["max_upgrades_per_chapter"]]
        if e["upgrades"] and not str(e.get("test_ride") or "").strip():
            e["test_ride"] = f"宗铖（契纸规定契主试乘）"; notes.append(f"第{n}章补 test_ride")
        tc = s["vol_threat_cap"][k - 1]
        if num(e.get("threat")) > tc: notes.append(f"第{n}章威胁{num(e.get('threat')):g}→{tc}"); e["threat"] = tc
        sc = s["vol_staff_delta_cap"][k - 1]; sd = num(e.get("staff_delta"))
        sd = max(-sc, min(sc, sd)); sd = max(1 - staff, min(s["vol_staff_cap"][k - 1] - staff, sd))
        if sd != num(e.get("staff_delta")): notes.append(f"第{n}章员工变动→{sd:+g}")
        e["staff_delta"] = int(sd)
        # 用电
        for _ in range(3):
            lv2 = dict(lv); [lv2.__setitem__(u["facility"], u["to"]) for u in e["upgrades"]]
            if power_use(cfg, lv2) <= power_cap(cfg, lv2): break
            pd = lv.get("配电房", 0) + 1
            if "配电房" not in [u["facility"] for u in e["upgrades"]] and len(e["upgrades"]) < s["max_upgrades_per_chapter"] and pd <= cap:
                e["upgrades"].insert(0, {"facility": "配电房", "to": pd}); notes.append(f"第{n}章用电超了，补升配电房到{pd}级")
                if not str(e.get("test_ride") or "").strip(): e["test_ride"] = "宗铖（契纸规定契主试乘）"
            else:
                drop = [u for u in e["upgrades"] if u["facility"] != "配电房"]
                if not drop: break
                e["upgrades"].remove(drop[-1]); notes.append(f"第{n}章用电超了，删掉{drop[-1]['facility']}升级")
        dd = max(0, d - day); gcap = s["vol_gain_cap"][k - 1]
        lim = {r: gcap + (staff * (dd + 2) if r in s["daily_use_per_person"] else 0) for r in s["resources"]}
        for r, v in list(e["gain"].items()):
            if v > lim.get(r, gcap): e["gain"][r] = lim[r]; notes.append(f"第{n}章{r}获得削到{lim[r]:g}")
        # 资源
        for attempt in range(6):
            lv2, res2, staff2, day2, det = step(cfg, lv, res, staff, day, e)
            neg = {r: -v for r, v in res2.items() if v < 0}
            if not neg: break
            for r, need in neg.items():
                need = need + (3 if r not in s["daily_use_per_person"] else staff)   # 留一点余量
                room = lim[r] - e["gain"].get(r, 0)
                add = min(need, max(0, room))
                if add > 0:
                    e["gain"][r] = e["gain"].get(r, 0) + add; e.setdefault("gain_fix", {})[r] = e.get("gain_fix", {}).get(r, 0) + add; need -= add
                j = len(hist) - 1
                while need > 0 and j >= 0 and j >= len(hist) - 5:    # 往前最多摊5章（前面章只增不减，账不会变坏）
                    pe, plim = hist[j]
                    room = plim[r] - pe["gain"].get(r, 0)
                    add = min(need, max(0, room))
                    if add > 0:
                        pe["gain"][r] = pe["gain"].get(r, 0) + add; pe.setdefault("gain_fix", {})[r] = pe.get("gain_fix", {}).get(r, 0) + add
                        need -= add; res[r] = res.get(r, 0) + add    # 前章补的直接进当前库存
                    j -= 1
            if attempt == 4 and e["upgrades"]:
                notes.append(f"第{n}章材料怎么补都不够，删掉{e['upgrades'][-1]['facility']}升级"); e["upgrades"].pop()
        if any(v < 0 for v in res2.values()): notes.append(f"第{n}章补账后仍为负：{ {r: v for r, v in res2.items() if v < 0} }")
        hist.append((e, lim))
        lv, res, staff, day = lv2, res2, staff2, day2
        i += 1
    return notes

def gone_clean(L, rows_by_n):
    """gone 只记人：设施名、带“设施”的删掉。"""
    for g in list(L["gone"]):
        if "设施" in g or g in _FACS: del L["gone"][g]

_FACS = ["摩天轮", "鬼屋", "碰碰车", "过山车", "旋转木马", "小火车", "激流勇进", "海盗船", "售票亭", "玩偶仓库", "配电房", "美食街"]
