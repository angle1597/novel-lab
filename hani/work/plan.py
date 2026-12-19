#!/usr/bin/env python3
"""hani 规划步骤：写到“剩 5 章细纲”时，按总纲 + 时间线 + 账本节点/卷末值 + 简纲，生成后 10 章细纲，同样校账（代码判定），不过最多重试 3 次，仍不过写 BLOCKED.md。
产物：hani/novel/outlines/第NNN章.json（write.py 读取）+ hani/novel/09-细纲-生成.md（人读）。"""
import os, re, sys, json, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon, llm

BATCH, LOW = 10, 5

def detailed_ahead(n, outs=None):
    outs = outs or canon.outlines(); k = n
    while outs.get(k, {}).get("detail"): k += 1
    return k - n

def need_plan(n):
    outs = canon.outlines()
    return detailed_ahead(n, outs) <= LOW and n + detailed_ahead(n, outs) <= canon.BOOK.get("chapters_total", 340)

def vol_of(n):
    for v in canon.ledger_book()["卷末"]:
        if n <= int(v["章"]): return v
    return None

PROMPT = """你是长篇历史网文《{title}》的总编辑，负责写细纲。请为第{a}–{b}章写细纲，输出 JSON：
{{"章节": [{{"章": 整数, "标题": "4–8字，不剧透，不用！？", "时间": "宋年号X年X月（可加旬）", "事件": "150–250字，写清冲突、推进、爽点及其打断", "出场": ["人名", ...], "数字说明": "本章账本变动的原因与算式，无变动写‘无’", "账本": {{"人口": 整数, "寨丁": 整数, "粮储": 整数, "银": 整数, "铁": 整数, "盐": 整数, "马": 整数, "象": 整数, "其中战象": 整数, "船": 整数, "其中海船": 整数, "火药": 整数, "山地步卒": 整数, "弩手": 整数, "骑兵": 整数, "象兵": 整数, "水军": 整数}}, "钩子": "章末停在一个具体的物/人/动作/台词上"}}]}}
“账本”是该章写完后的值（全量）。

硬约束（代码会逐条校验，不过就作废重写）：
1. 章号连续 {a}–{b}；时间单调不减，且不早于 {cur_time}。
2. 起点账本（第{last}章写完后）：{cur}
3. 以下章节写完后的账本必须与此完全一致：{nodes}
4. 增减规则：{rules}
5. 简纲（事件、死亡、数字不得改）：
{brief}
6. 时间线（本段相关行）：
{timeline}
7. 人物：已死（不得出场）：{dead}；尚未登场者只能在其登场章或之后出场：{future}
   本段必须死亡：{deaths}（写进该章事件）。
8. 本卷纲要：
{volume}
9. 红线：哈尼与各民族正面尊重，敌人是具体的暴君权臣奴隶主海盗不是民族；主角方不屠城不杀降不掠卖人口；对宋友好；古称地名；无系统；不后宫（主角一妻秋娜）。

【最近三章细纲（接着往下写）】
{recent}
"""

def validate(chs, a, b, cur_state, P, book, brief_rows):
    errs = []
    nums = [int(c.get("章", 0)) for c in chs]
    if nums != list(range(a, b + 1)): errs.append(f"章号应为 {a}–{b} 连续，实际 {nums}")
    prev_t = canon.parse_time(cur_state["纪年"]); prev_l = cur_state["账本"]
    for c in chs:
        n = int(c.get("章", 0)); t = canon.parse_time(c.get("时间", ""))
        if not t or not t[1]: errs.append(f"第{n}章时间解析不了：{c.get('时间')}")
        else:
            t = (t[0] or prev_t[0], t[1])
            if t < tuple(prev_t): errs.append(f"第{n}章时间 {c.get('时间')} 早于上一章 {canon.fmt_time(prev_t)}")
            prev_t = t
        L = c.get("账本") or {}
        miss = [k for k in canon.STD if k not in ("户",) and k not in L]
        if miss: errs.append(f"第{n}章账本缺 {miss}")
        if any(isinstance(v, (int, float)) and v < 0 for v in L.values()): errs.append(f"第{n}章账本有负数")
        node = canon.node_state(n, book)
        if node:
            bad = {k: (L.get(k), v) for k, v in node.items() if L.get(k) != v}
            if bad: errs.append(f"第{n}章是节点章，账本不符（给值, 应为）：{bad}")
        if n in brief_rows:
            want = canon.outline_numbers({"numbers": brief_rows[n]})
            bad = {k: (L.get(k), v) for k, v in want.items() if L.get(k) != v}
            if bad: errs.append(f"第{n}章与简纲数字不符：{bad}")
        army = sum(int(L.get(k, 0)) for k in canon.ARMY); pop = int(L.get("人口", 0) or 1)
        cap = 0.05 if n <= 85 else 0.03
        if army > pop * cap: errs.append(f"第{n}章脱产兵 {army} 超过人口 {pop} 的 {cap:.0%}")
        if int(L.get("骑兵", 0)) > int(L.get("马", 0)): errs.append(f"第{n}章骑兵多于马")
        changed = [k for k in canon.STD if k in L and L.get(k) != prev_l.get(k)]
        if changed and len(str(c.get("数字说明", ""))) < 4: errs.append(f"第{n}章账本有变动 {changed} 但数字说明为空")
        prev_l = L
        cast = c.get("出场") or []
        for nm in cast:
            d = P.get(nm)
            if not d: continue
            if d.get("death") is not None and d["death"] < n: errs.append(f"第{n}章出场了已死的 {nm}")
            ap = min([x for x in (d.get("appear"), d.get("mention_from")) if x is not None] or [0])
            if ap > n: errs.append(f"第{n}章出场了第{ap}章才登场的 {nm}")
        for nm, d in P.items():
            if d.get("death") == n and nm not in c.get("事件", ""): errs.append(f"第{n}章必须写 {nm} 死亡")
    return errs

def run(n):
    from write import blocked, log
    outs = canon.outlines(); book = canon.ledger_book(); P = canon.people(book)
    a = n + detailed_ahead(n, outs); b = min(a + BATCH - 1, canon.BOOK.get("chapters_total", 340))
    v = vol_of(a)
    if v and b > int(v["章"]) and int(v["章"]) - a >= 3: b = int(v["章"])   # 不跨卷，卷末单独一批
    cur_state = canon.ledger_current()
    if cur_state["章"] != n - 1: raise SystemExit(f"账本状态停在第{cur_state['章']}章，与要写的第{n}章不接")
    # 规划起点账本 = 第 a-1 章写完后的预期（a-1 > 已写章时按细纲推）
    st = dict(cur_state["账本"])
    for k in range(n, a): st = canon.expected_after(k, st, outs.get(k), book)
    cur_state = {"纪年": canon.fmt_time(tuple(canon.parse_time(outs[a - 1]["time"]) or canon.parse_time(cur_state["纪年"])) if canon.parse_time(outs[a - 1]["time"]) and canon.parse_time(outs[a - 1]["time"])[0] else canon.parse_time(cur_state["纪年"])), "账本": st}
    nodes = {k: canon.node_state(k, book) for k in range(a, b + 1) if canon.node_state(k, book)}
    brief_rows = {k: o["numbers"] for k, o in outs.items() if a <= k <= b and not o.get("detail")}
    brief = "\n".join(f"第{k}章 {o['title']}｜{o['time']}｜{o['events']}｜{o['numbers']}" for k, o in sorted(outs.items()) if a <= k <= b and not o.get("detail")) or "（无）"
    tl = "\n".join(l for l in canon.read("04-时间线.md").splitlines() if re.search(r"\|\s*(\d+)(?:[–-](\d+))?\s*\|", l) and any(a <= int(x) <= b for x in re.findall(r"\d+", l.split("|")[3] if l.count("|") > 4 else "")))
    vol = ""
    for sec in re.split(r"\n(?=### 卷)", canon.section(canon.read("03-总纲.md"), "三、")):
        m = re.search(r"第 (\d+)–(\d+) 章", sec)
        if m and int(m.group(1)) <= b and int(m.group(2)) >= a: vol += sec + "\n"
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < a]
    future = [f"{k}（第{d['appear']}章）" for k, d in P.items() if d.get("appear") and a <= d["appear"] <= b + 30]
    deaths = [f"{k}（第{d['death']}章）" for k, d in P.items() if d.get("death") and a <= d["death"] <= b] or ["无"]
    recent = "\n\n".join(canon.outline_text(outs[k], k) for k in range(max(1, a - 3), a) if k in outs)
    prompt = PROMPT.format(title=canon.TITLE, a=a, b=b, cur_time=cur_state["纪年"], last=a - 1, cur=json.dumps(st, ensure_ascii=False),
                           nodes=json.dumps(nodes, ensure_ascii=False) or "无", rules="；".join(book["增减规则"]), brief=brief, timeline=tl or "（无）",
                           dead="、".join(dead) or "无", future="、".join(future) or "无", deaths="、".join(deaths), volume=vol or "（无）", recent=recent)
    errs = []
    for i in range(4):
        p = prompt if not errs else prompt + "\n\n【上一版没通过校验，逐条改正】\n" + "\n".join("- " + e for e in errs[:20])
        try:
            j, model = llm.get_json(p, role="plan", tag=f"plan{a}-{b}#{i}")
        except ValueError as e:
            errs = [str(e)]; continue
        chs = j.get("章节") if isinstance(j, dict) else j
        errs = validate(chs or [], a, b, cur_state, P, book, brief_rows)
        log(f"规划 {a}–{b} 第{i+1}版 {model}：{len(errs)} 个问题 " + " | ".join(errs)[:600])
        if not errs:
            os.makedirs(canon.OUTL, exist_ok=True)
            md = [f"\n## 第 {a}–{b} 章（规划器生成 {datetime.date.today()}，模型 {model}）\n"]
            for c in chs:
                canon.save_json(os.path.join(canon.OUTL, f"第{int(c['章']):03d}章.json"), c)
                md.append(f"\n### 第 {c['章']} 章 {c['标题']}\n- 时间：{c['时间']}\n- 事件：{c['事件']}\n- 出场：{'、'.join(c.get('出场', []))}\n- 数字：{c.get('数字说明','')}\n- 钩子：{c.get('钩子','')}\n")
            p9 = os.path.join(canon.NOVEL, "09-细纲-生成.md")
            with open(p9, "a", encoding="utf-8") as f:
                if f.tell() == 0: f.write("# 09 细纲（规划器自动生成，已过代码校账）\n")
                f.write("".join(md))
            return True
    blocked(n, f"规划第{a}–{b}章细纲 4 版都没过校验，最后问题：\n" + "\n".join("- " + e for e in errs))
    return False
