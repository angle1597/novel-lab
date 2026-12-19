#!/usr/bin/env python3
"""hani 校账：用模型把本章出现的账本数字/人物生死/地点得失/年月/红线抽成 JSON，再由代码跟账本、细纲、生死表比对。
模型只负责“抽”，判定全部是代码做；模型给的每条都要求附原文，原文在正文里找不到就作废（防幻觉误杀）。
另有不靠模型的确定性部分：未登场人物名、已死人物名、显式年号年份超前。"""
import os, re, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon, llm

PROMPT = """你是小说校账员。只抽取，不评价文笔。读下面这一章正文，输出一个 JSON 对象，字段如下：
{{
 "账本数字": [{{"标准名": "人口/寨丁/粮储/银/铁/盐/马/象/船/火药/山地步卒/弩手/骑兵/象兵/水军 之一", "值": 整数, "归属": "公有总量/私人/租税欠债/敌方/其他", "原文": "正文里含这个数字的原句，逐字照抄"}}],
 "细纲数字矛盾": [{{"细纲": "细纲里的数字说法", "正文": "正文里与之矛盾的原句，逐字照抄"}}],
 "本章死亡": [{{"人物": "有名字的人", "原文": "原句"}}],
 "已故者以活人出场": [{{"人物": "名字", "原文": "原句"}}],
 "年月": {{"正文明写": "正文里明写的宋年号年月，没有就填空字符串", "原文": "原句"}},
 "地点得失": [{{"地点": "地名", "得失": "攻下/归附/失去/毁", "原文": "原句"}}],
 "前后矛盾": [{{"说明": "同一章里前后对不上的事：人走了又没交代就回来、同一件事发生两遍、数字前后不一、受伤的人突然行动自如", "原文": "矛盾的后一处原句"}}],
 "章末落点": {{"落在细纲钩子上": true或false, "说明": "最后两段停在什么上"}},
 "红线": [{{"类型": "丑化民族/以民族骂人/主角方屠城杀降掠卖/贬低宋或汉/系统面板/现代词/后宫暧昧", "原文": "原句"}}]
}}
规则：
1. “账本数字”只收【{hero}一方公有/直辖的总量】：全寨/全盟直辖人口总数、寨丁总数、公仓粮储、公库银铁盐、公有马象船、脱产兵人数。各家私粮、租额、欠债、借谷、敌方人数、亩数、年龄、日期都不算，不要收。
2. 正文里用汉字写的数要换成整数（三百一十 → 310）。
3. 没有的字段给空数组。只输出 JSON。
{note}

【本章细纲的数字行】{outline_numbers}
【本章细纲的章末钩子】{hook}
【已故人物（此前章节已死）】{dead}

【正文】
{text}
"""

def _in_text(q, text):
    if not q: return False
    q = re.sub(r"\s", "", q); t = re.sub(r"\s", "", text)
    if q in t: return True
    q2 = q.strip("“”。，！？…")
    return len(q2) >= 6 and (q2[:12] in t or q2[-12:] in t)

def deterministic(n, text, P, chapter_time):
    fails = []
    body = "\n".join(l for l in text.splitlines() if not l.startswith("#"))
    for name, d in P.items():
        if name == canon.HERO or name not in body: continue
        appear, mf, death = d.get("appear"), d.get("mention_from"), d.get("death")
        if death is not None and death < n:
            fails.append(f"生死表：{name} 已于第{death}章死亡，本章出现了名字（只许回忆，回忆须明确是回忆）——需模型确认")
        earliest = min(x for x in (appear, mf) if x is not None) if (appear is not None or mf is not None) else None
        if earliest is not None and earliest > n:
            fails.append(f"人物超前：{name} 第{earliest}章才登场/被提及，本章（第{n}章）不得出现这个名字")
    for m in re.finditer(r"(庆历|皇祐|至和|嘉祐|治平|熙宁)[元一二三四五六七八九十]+年", body):
        t = canon.parse_time(m.group(0))
        if t and chapter_time and t[0] > chapter_time[0]:
            fails.append(f"时间：正文写了「{m.group(0)}」，晚于本章时间 {canon.fmt_time(chapter_time)}")
    return fails

def run(n, text, cur, exp, o, P, prev_time, chapter_time):
    """返回 (fails, warns, extracted)。cur=写前账本，exp=写后应为账本。"""
    fails = deterministic(n, text, P, chapter_time)
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    j, model = llm.get_json(PROMPT.format(hero=canon.HERO, hook=(o or {}).get("hook", "无"), outline_numbers=(o or {}).get("numbers", "无"), dead="、".join(dead) or "无", text=text,
                            note="4. 本章开头有一段二〇二六年的现代穿越段，那一段里的现代事物不算红线。" if n == 1 else ""),
                            role="audit", tag=f"audit{n}")
    warns = [f"校账抽取模型 {model}"]
    otxt = (o or {}).get("numbers", "")
    onums = {canon.cn2int(x) for x in re.findall(r"\d+", otxt)}
    ostd = canon.outline_numbers(o)
    for it in j.get("账本数字", []) or []:
        k, v, q = it.get("标准名"), it.get("值"), it.get("原文", "")
        if k not in canon.STD or not isinstance(v, (int, float)): continue
        if it.get("归属") and it.get("归属") != "公有总量": continue
        # 细纲“数字”行里写明的非账本数（租额、欠债、私粮等），抽取器误标成标准名时不算
        if int(v) in onums and ostd.get(k) != int(v): warns.append(f"抽取把细纲里的非账本数 {int(v)} 标成了{k}，忽略"); continue
        if re.search(r"租|欠|借|利钱|摊派|交给|抵", q) and k == "粮储": warns.append(f"抽取把租/债的 {int(v)} 标成粮储，忽略：{q[:30]}"); continue
        if not _in_text(q, text): warns.append(f"抽取原文对不上正文，作废：{k}={v}"); continue
        ok = {cur.get(k), exp.get(k)}
        if int(v) not in ok:
            fails.append(f"账本：正文「{q[:40]}」写 {k}={int(v)}，账本写前 {cur.get(k)}、本章写后应为 {exp.get(k)}")
    for it in j.get("细纲数字矛盾", []) or []:
        if _in_text(it.get("正文", ""), text): fails.append(f"细纲数字矛盾：细纲「{it.get('细纲','')[:40]}」vs 正文「{it.get('正文','')[:40]}」")
    deaths_here = {k for k, d in P.items() if d.get("death") == n}
    for it in j.get("本章死亡", []) or []:
        name = it.get("人物", "")
        if name in P and name not in deaths_here and _in_text(it.get("原文", ""), text):
            fails.append(f"生死表：{name} 不该在第{n}章死（死亡章 {P[name].get('death')}）：「{it.get('原文','')[:40]}」")
    said_dead = {it.get("人物") for it in j.get("本章死亡", []) or []}
    for name in deaths_here - said_dead:
        if name in text: warns.append(f"生死表要求 {name} 本章死，抽取未见死亡描写，请人工看")
        else: fails.append(f"生死表要求 {name} 在本章死亡，正文没写")
    for it in j.get("已故者以活人出场", []) or []:
        if it.get("人物") in dead and _in_text(it.get("原文", ""), text): fails.append(f"死人复活：{it.get('人物')}「{it.get('原文','')[:40]}」")
    # 已死名字出现、但模型没判为活人出场 → 视作回忆，降为提醒
    fails2 = []
    alive_dead = {it.get("人物") for it in j.get("已故者以活人出场", []) or []}
    for f in fails:
        m = re.match(r"生死表：(\S+) 已于第\d+章死亡，本章出现了名字", f)
        if m and m.group(1) not in alive_dead: warns.append(f.replace("——需模型确认", "（模型判为回忆/提及）")); continue
        fails2.append(f)
    fails = fails2
    ym = (j.get("年月") or {}).get("正文明写", "")
    t = canon.parse_time(ym) if ym else None
    if t and t[0] and t[1]:
        if prev_time and t < tuple(prev_time): fails.append(f"时间倒退：正文明写 {ym}，上一章已到 {canon.fmt_time(prev_time)}")
        if chapter_time and t > chapter_time: fails.append(f"时间超前：正文明写 {ym}，本章细纲时间 {canon.fmt_time(chapter_time)}")
    pl = canon.places(); got = set(cur.get("_已得之地", []))
    for it in j.get("地点得失", []) or []:
        name = it.get("地点", "")
        if not _in_text(it.get("原文", ""), text): continue
        hit = [k for k in pl if name and (name in k or k.split("（")[0] in name)]
        if hit and it.get("得失") in ("攻下", "归附"):
            k = hit[0]
            if pl[k]["ch"] != n: fails.append(f"城与地：{k} 应在第{pl[k]['ch']}章{pl[k]['how']}，本章写成{it.get('得失')}")
            if k in got: fails.append(f"城与地：{k} 此前已拿下，不得再攻破")
    ed = j.get("章末落点") or {}
    if (o or {}).get("hook") and ed.get("落在细纲钩子上") is False:
        fails.append(f"章末没落在细纲钩子上（{str(ed.get('说明',''))[:50]}）：细纲钩子是「{o['hook'][:40]}」")
    for it in j.get("前后矛盾", []) or []:
        if _in_text(it.get("原文", ""), text): fails.append(f"前后矛盾：{it.get('说明','')[:60]}「{it.get('原文','')[:40]}」")
    for it in j.get("红线", []) or []:
        if _in_text(it.get("原文", ""), text): fails.append(f"红线（{it.get('类型')}）：「{it.get('原文','')[:50]}」")
    return fails, warns, j
