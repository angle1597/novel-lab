#!/usr/bin/env python3
"""hani 校账：用模型把本章出现的账本数字/人物生死/地点得失/年月/故事日/人物状态/红线抽成 JSON，再由代码跟账本、细纲、生死表、实体状态账比对。
模型只负责“抽”，判定全部是代码做；模型给的每条都要求附原文，原文在正文里找不到就作废（防幻觉误杀）。
2026-12-21 起：两个不同提供方的免费模型各抽一次（投票），两票都报的问题才算确认；只有一票报的记提醒。
确认的问题分两类：conflict（生死、死人复活、时间/故事日倒退、同章或跨章前后矛盾）→ 写作端整章重写一次，仍有就 BLOCKED 停写；
fix（账本数字、细纲数字、红线、章末）→ 逐段修。不靠模型的确定性部分（未登场人物名、显式年号超前）单票即算。"""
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
 "前后矛盾": [{{"说明": "同一章里前后对不上的事：人走了又没交代就回来、同一件事发生两遍（进门两次、发现同一件事两次）、数字前后不一、受伤的人突然行动自如", "原文": "矛盾的后一处原句"}}],
 "与前文状态矛盾": [{{"说明": "正文与下面【前文状态】对不上的地方：活人被写成已故（如“他阿爹留下的”而他阿爹还活着）、伤没好却行动自如、东西已经给出去又在手里、地点对不上", "原文": "原句"}}],
 "故事日": {{"本章开头距上一章结尾过了几天": 整数, "本章内又过了几天": 整数, "原文": "能看出时间的原句"}},
 "人物状态变化": [{{"人物": "有名字的人", "变化": "受伤/痊愈/死亡/离开/到达 之一", "说明": "伤在哪/去了哪", "原文": "原句"}}],
 "章末落点": {{"落在细纲钩子上": true或false, "说明": "最后两段停在什么上"}},
 "红线": [{{"类型": "丑化民族/以民族骂人/主角方屠城杀降掠卖/贬低宋或汉/系统面板/现代词/后宫暧昧", "原文": "原句"}}]
}}
规则：
1. “账本数字”只收【{hero}一方公有/直辖的总量】：全寨/全盟直辖人口总数、寨丁总数、公仓粮储、公库银铁盐、公有马象船、脱产兵人数。各家私粮、租额、欠债、借谷、敌方人数、亩数、年龄、日期都不算，不要收。
2. 正文里用汉字写的数要换成整数（三百一十 → 310）。
3. 没有的字段给空数组。只输出 JSON。
{note}

【前文状态（上一章结束时）】
{state}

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

def _para_of(q, ps):
    q = re.sub(r"\s", "", q or "").strip("“”。，！？…")
    if len(q) < 4: return None
    for i, p in enumerate(ps):
        pp = re.sub(r"\s", "", p)
        if q in pp or q[:10] in pp or q[-10:] in pp: return i
    return None

def judge(n, j, text, cur, exp, o, P, prev_time, chapter_time):
    """一张抽取表 → [(key, msg, kind)]，kind ∈ conflict / fix / warn。纯代码判定。"""
    import gates
    ps = gates.paras(text); out = []
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    otxt = (o or {}).get("numbers", "")
    onums = {canon.cn2int(x) for x in re.findall(r"\d+", otxt)}
    ostd = canon.outline_numbers(o)
    vals = {}
    for it in j.get("账本数字", []) or []:
        if not isinstance(it, dict): continue
        k, v, q = it.get("标准名"), it.get("值"), it.get("原文", "")
        if k not in canon.STD or not isinstance(v, (int, float)): continue
        if it.get("归属") and it.get("归属") != "公有总量": continue
        if int(v) in onums and ostd.get(k) != int(v): continue
        if re.search(r"租|欠|借|利钱|摊派|交给|抵", q) and k == "粮储": continue
        if not _in_text(q, text): continue
        vals.setdefault(k, set()).add(int(v))
        if int(v) not in {cur.get(k), exp.get(k)}:
            out.append((("账", k, int(v)), f"账本：正文「{q[:40]}」写 {k}={int(v)}，账本写前 {cur.get(k)}、本章写后应为 {exp.get(k)}", "fix"))
    for k, vs in vals.items():
        if len(vs) > 1: out.append((("多值", k), f"数值守恒：本章 {k} 出现了 {len(vs)} 个不同的值 {sorted(vs)}（一章内同一数字只许一个值）", "fix"))
    for it in j.get("细纲数字矛盾", []) or []:
        if isinstance(it, dict) and _in_text(it.get("正文", ""), text):
            out.append((("细纲数", _para_of(it.get("正文"), ps)), f"细纲数字矛盾：细纲「{it.get('细纲','')[:40]}」vs 正文「{it.get('正文','')[:40]}」", "fix"))
    deaths_here = {k for k, d in P.items() if d.get("death") == n}
    for it in j.get("本章死亡", []) or []:
        name = (it or {}).get("人物", "")
        if name in P and name not in deaths_here and _in_text(it.get("原文", ""), text):
            out.append((("死", name), f"生死表：{name} 不该在第{n}章死（死亡章 {P[name].get('death')}）：「{it.get('原文','')[:40]}」", "conflict"))
    for it in j.get("已故者以活人出场", []) or []:
        if (it or {}).get("人物") in dead and _in_text(it.get("原文", ""), text):
            out.append((("活", it.get("人物")), f"死人复活：{it.get('人物')}「{it.get('原文','')[:40]}」", "conflict"))
    ym = (j.get("年月") or {}).get("正文明写", "") if isinstance(j.get("年月"), dict) else ""
    t = canon.parse_time(ym) if ym else None
    if t and t[0] and t[1]:
        if prev_time and t < tuple(prev_time): out.append((("年月退",), f"时间倒退：正文明写 {ym}，上一章已到 {canon.fmt_time(prev_time)}", "conflict"))
        if chapter_time and t > chapter_time: out.append((("年月超",), f"时间超前：正文明写 {ym}，本章细纲时间 {canon.fmt_time(chapter_time)}", "fix"))
    sd = j.get("故事日") if isinstance(j.get("故事日"), dict) else {}
    for kk in ("本章开头距上一章结尾过了几天", "本章内又过了几天"):
        try:
            if int(sd.get(kk, 0)) < 0: out.append((("故事日退",), f"故事日倒退：{kk} = {sd.get(kk)}「{str(sd.get('原文',''))[:30]}」", "conflict"))
        except Exception: pass
    pl = canon.places(); got = set(cur.get("_已得之地", []))
    for it in j.get("地点得失", []) or []:
        if not isinstance(it, dict): continue
        name = it.get("地点", "")
        if not _in_text(it.get("原文", ""), text): continue
        hit = [k for k in pl if name and (name in k or k.split("（")[0] in name)]
        if hit and it.get("得失") in ("攻下", "归附"):
            k = hit[0]
            if pl[k]["ch"] != n: out.append((("地", k), f"城与地：{k} 应在第{pl[k]['ch']}章{pl[k]['how']}，本章写成{it.get('得失')}", "conflict"))
            if k in got: out.append((("地重", k), f"城与地：{k} 此前已拿下，不得再攻破", "conflict"))
    ed = j.get("章末落点") or {}
    if (o or {}).get("hook") and isinstance(ed, dict) and ed.get("落在细纲钩子上") is False:
        out.append((("章末",), f"章末没落在细纲钩子上（{str(ed.get('说明',''))[:50]}）：细纲钩子是「{o['hook'][:40]}」", "fix"))
    for fld in ("前后矛盾", "与前文状态矛盾"):
        for it in j.get(fld, []) or []:
            if isinstance(it, dict) and _in_text(it.get("原文", ""), text):
                out.append(((fld, _para_of(it.get("原文"), ps)), f"{fld}：{it.get('说明','')[:60]}「{it.get('原文','')[:40]}」", "conflict"))
    for it in j.get("红线", []) or []:
        if isinstance(it, dict) and _in_text(it.get("原文", ""), text):
            out.append((("红线", _para_of(it.get("原文"), ps)), f"红线（{it.get('类型')}）：「{it.get('原文','')[:50]}」", "fix"))
    return out

def _same(a, b):
    if a[0] != b[0]: return False
    if a[0] in ("前后矛盾", "与前文状态矛盾", "红线", "细纲数"):   # 段落位置两票相差 ≤2 段算同一处；有一票定位不到段就按同类算
        if a[1] is None or b[1] is None: return True
        return abs(a[1] - b[1]) <= 2
    return a == b

def _prov(model):
    return re.sub(r"#\d+$", "", (model or "").split("/")[0])

def run(n, text, cur, exp, o, P, prev_time, chapter_time, state=""):
    """返回 (fails, conflicts, warns, consensus)。cur=写前账本，exp=写后应为账本。
    consensus = {"人物状态变化": 两票都认的, "故事日差": 两票取大, "models": [两个模型]}。"""
    fails = deterministic(n, text, P, chapter_time)
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    prompt = PROMPT.format(hero=canon.HERO, hook=(o or {}).get("hook", "无"), outline_numbers=(o or {}).get("numbers", "无"), dead="、".join(dead) or "无", text=text,
                           state=state or "（无）",
                           note="4. 本章开头有一段二〇二六年的现代穿越段，那一段里的现代事物不算红线。" if n == 1 else "")
    jA, mA = llm.get_json(prompt, role="audit", tag=f"audit{n}A")
    jB, mB = llm.get_json(prompt, role="audit", tag=f"audit{n}B", avoid_prov=(_prov(mA),))
    jA, jB = [(x[0] if isinstance(x, list) and x and isinstance(x[0], dict) else x) for x in (jA, jB)]
    if _prov(mA) == _prov(mB): raise llm.LLMUnavailable(f"投票需要两个不同提供方，两票都来自 {_prov(mA)}")
    warns = [f"校账双票：{mA} ／ {mB}"]
    A = judge(n, jA if isinstance(jA, dict) else {}, text, cur, exp, o, P, prev_time, chapter_time)
    B = judge(n, jB if isinstance(jB, dict) else {}, text, cur, exp, o, P, prev_time, chapter_time)
    conflicts = []
    import gates
    ps = gates.paras(text)
    def code_backed(key):   # 单票说“重复/又写一遍”，代码在那一段量到大段复述（≥18%）也算确认
        if key[0] != "前后矛盾" or key[1] is None: return False
        return max(gates.rehash_score(ps, k) for k in range(max(1, key[1] - 3), key[1] + 1)) >= 0.18
    for ka, msg, kind in A:
        if any(_same(ka, kb) for kb, _, _ in B):
            (conflicts if kind == "conflict" else fails).append(msg)
        elif code_backed(ka): conflicts.append(f"单票+代码复述度确认（{mA}）：{msg}")
        else: warns.append(f"单票（{mA}）：{msg}")
    for kb, msg, kind in B:
        if any(_same(ka, kb) for ka, _, _ in A): continue
        if code_backed(kb): conflicts.append(f"单票+代码复述度确认（{mB}）：{msg}")
        else: warns.append(f"单票（{mB}）：{msg}")
    deaths_here = {k for k, d in P.items() if d.get("death") == n}
    said = {(it or {}).get("人物") for j in (jA, jB) if isinstance(j, dict) for it in j.get("本章死亡", []) or []}
    for name in deaths_here - said:
        if name not in text: fails.append(f"生死表要求 {name} 在本章死亡，正文没写")
        else: warns.append(f"生死表要求 {name} 本章死，两票都没抽到死亡描写，请人工看")
    # 已死名字出现、两票都没判活人出场 → 视作回忆
    keep = []
    for f in fails:
        m = re.match(r"生死表：(\S+) 已于第\d+章死亡，本章出现了名字", f)
        if m and not any(m.group(1) in c for c in conflicts): warns.append(f.replace("——需模型确认", "（两票判为回忆/提及）")); continue
        keep.append(f)
    fails = keep
    chA = {(x.get("人物"), x.get("变化")): x for x in (jA.get("人物状态变化") or []) if isinstance(x, dict)} if isinstance(jA, dict) else {}
    chB = {(x.get("人物"), x.get("变化")) for x in (jB.get("人物状态变化") or []) if isinstance(x, dict)} if isinstance(jB, dict) else set()
    agreed = [v for k, v in chA.items() if k in chB and _in_text(v.get("原文", ""), text)]
    gaps = []
    for j in (jA, jB):
        sd = j.get("故事日") if isinstance(j, dict) and isinstance(j.get("故事日"), dict) else {}
        try: gaps.append(max(0, int(sd.get("本章开头距上一章结尾过了几天", 0))) + max(0, int(sd.get("本章内又过了几天", 0))))
        except Exception: pass
    return fails, conflicts, warns, {"人物状态变化": agreed, "故事日差": max(gaps) if gaps else None, "models": [mA, mB]}
