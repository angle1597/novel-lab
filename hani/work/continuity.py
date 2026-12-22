#!/usr/bin/env python3
"""hani 连续性（2026-12-21 加）：
1. 场景交接卡：每场写完由“场记”模型抽一张卡（故事第N天、时段、地点、在场人物及生死伤、离场人物、已发生事件、未完动作），
   代码检查（故事日不倒退、死人不出场、已发生事件不重演），卡传给下一场。
2. 实体状态账 state/entities.json：故事日（整数，第1章=故事第1天，只增不减）、人物生死伤与所在、关键物件、上章未完动作。
   由代码写入；生死不可逆（死了的人只能回忆）。
3. 双模型投票的工具函数（audit.py 用）：两张抽取表各自过代码判定，两票都报的才算确认。"""
import os, re, json
import canon, llm

ENT = os.path.join(canon.STATE, "entities.json")

def load():
    if os.path.exists(ENT): return json.load(open(ENT, encoding="utf-8"))
    return {"章": 0, "故事日": 0, "人物": {}, "物件": {}, "上章未完": [], "上章交接卡": {}}

def save(d):
    canon.save_json(ENT, d)

def dead_names(P, n, ent=None):
    out = {k for k, d in P.items() if d.get("death") is not None and d["death"] < n}
    for k, v in ((ent or {}).get("人物") or {}).items():
        if v.get("生死") == "死": out.add(k)
    return out

def prompt_block(ent):
    """给写作提示用：当前故事日 + 人物状态 + 物件 + 上章交接。"""
    ppl = "\n".join(f"- {k}：{v.get('生死', '活')}" + (f"，{v['伤']}" if v.get("伤") else "") + (f"，在{v['所在']}" if v.get("所在") else "") +
                    (f"（{v['说明']}）" if v.get("说明") else "") for k, v in (ent.get("人物") or {}).items())
    obj = "\n".join(f"- {k}：{v}" for k, v in (ent.get("物件") or {}).items())
    card = ent.get("上章交接卡") or {}
    return (f"上一章结束在故事第{ent.get('故事日', 0)}天（第1章=故事第1天；故事日只能往后走，不能倒回去）。\n"
            f"人物当前状态（生死不可逆；受伤的人伤没写好之前不能行动自如）：\n{ppl or '（无）'}\n"
            f"关键物件：\n{obj or '（无）'}\n"
            f"上一章结束时：地点 {card.get('地点', '?')}，{card.get('时段', '')}；在场 {'、'.join(x.get('名', '') for x in card.get('在场人物', []) if isinstance(x, dict)) or '?'}\n"
            f"上一章没做完、本章要接上的动作：{'；'.join(ent.get('上章未完') or []) or '无'}")

CARD = """你是场记，只抽取，不评价。读下面这一场正文，输出一张 JSON 交接卡：
{{"比上一场晚了几夜": 整数（0=和上一场同一天；过了一夜=1；看不出来就填0；只有正文明写时间倒回到上一场之前才填负数）,
 "时段": "黎明/上午/中午/下午/傍晚/夜里 之一",
 "地点": "这一场结束时所在的地方",
 "在场人物": [{{"名": "有名字的人", "状态": "活/伤/死", "说明": "伤在哪、手里拿着什么，可空"}}],
 "离场人物": [{{"名": "", "去向": ""}}],
 "已发生事件": ["本场已经发生完的事，每条十到三十字，按先后，最多八条"],
 "未完动作": ["本场结束时正在进行、还没做完的事"],
 "走了又在场": [{{"名": "", "离开原句": "正文里写他走了/上马/下山/出门的原句", "又在场原句": "后文他又在场说话或动作的原句", "交代了怎么回来": true/false}}]}}
规则：上一场结束在{slot}（{hint}）。只抽正文写了的，不补不猜。
“走了又在场”：逐个有名字的人查——正文写了他离开（走了、上马走、下山、出门、回家），后文同一场景里他又说话或动作、却没写他回来，就列出来（“交代了怎么回来”填 false）；写了回来的填 true；没有这种情况就给空数组。“上一场结束时已经离场的人”在这一场出现，也要列（没写回来就是 false）。
只输出 JSON。
【上一场结束时已经离场的人】{left}
【这一场正文】
{text}"""

def _shingles(x, k=4):
    h = re.sub(r"[^\u4e00-\u9fff]", "", str(x)); return {h[i:i + k] for i in range(max(0, len(h) - k + 1))}

def dup_events(new, old, thr=0.7):
    """new 里与 old 重合（4 字片段重合 ≥thr，默认 0.7）的事件 → [(新, 旧)]。"""
    out = []
    olds = [(o, _shingles(o)) for o in old]
    for e in new:
        s = _shingles(e)
        if len(s) < 3: continue
        for o, so in olds:
            if so and len(s & so) / min(len(s), len(so)) >= thr: out.append((e, o)); break
    return out

def acts_outside_quotes(name, text):
    """名字在引号外出现（本人在场说话/动作）才算在场；只在别人台词里被提到（“秋娜借了八石”）不算。12-22 加，第4章误拦。"""
    bare = re.sub(r"“[^”]*”", "", text or "")
    return name in bare

def scene_card(text, day, slot, left, dead, tag, hint=""):
    """返回 (card, problems)。problems 非空 = 本场与前文冲突（由代码判定）。
    故事日由代码算：模型只报“比上一场晚了几夜”（非负整数），故事日 = 上一场故事日 + 夜数，结构上不可能倒退。"""
    j, m = llm.get_json(CARD.format(slot=slot or "?", hint=hint or "无", left="、".join(left) or "无", text=text), role="audit", tag=tag)
    if isinstance(j, list) and j and isinstance(j[0], dict): j = j[0]   # 有的模型把对象包在数组里
    if not isinstance(j, dict): raise ValueError(f"交接卡不是 JSON 对象：{str(j)[:200]}")
    probs = []
    try: gap = int(j.get("比上一场晚了几夜", 0))
    except Exception: gap = 0
    if gap < 0: probs.append(f"故事日倒退：交接卡说本场比上一场早 {-gap} 天（正文时间往回走了）")
    if gap > 30: probs.append(f"故事日跳太远：本场比上一场晚 {gap} 天")
    for x in j.get("走了又在场") or []:   # 2026-12-22 加：人走了又无交代地在场（第6章黑索走两次）
        if isinstance(x, dict) and x.get("名") and x.get("交代了怎么回来") in (False, "false", "否", 0):
            again = str(x.get("又在场原句", ""))
            if again and x.get("名") in again and not acts_outside_quotes(x.get("名"), again) or not acts_outside_quotes(x.get("名"), text):
                continue   # 只在台词里被提到，不是人又回来了
            probs.append(f"人走了又在场：{x.get('名')} 已离开（「{str(x.get('离开原句', ''))[:30]}」），后文又在场（「{str(x.get('又在场原句', ''))[:30]}」），没交代怎么回来")
    j["故事日"] = day + max(0, gap)
    for x in j.get("在场人物") or []:
        if not isinstance(x, dict): continue
        nm = x.get("名", "")
        if nm in dead and x.get("状态") != "死": probs.append(f"死人出场：{nm} 已死，这一场却以活人出现")
    j["_model"] = m
    return j, probs

def update_after_chapter(n, ent, cards, changes, day_gap, P):
    """章节入库后更新实体账。cards=本章各场交接卡；changes=两票都认的人物状态变化；day_gap=本章结束比上章结束晚几天（两票取大）。"""
    last = cards[-1] if cards else {}
    newday = ent.get("故事日", 0)
    if cards:
        try: newday = max(newday, max(int(c.get("故事日", 0)) for c in cards))
        except Exception: pass
    if day_gap is not None: newday = max(newday, ent.get("故事日", 0) + int(day_gap))
    ent["故事日"] = newday
    ppl = ent.setdefault("人物", {})
    for c in cards:
        for x in c.get("在场人物") or []:
            if isinstance(x, dict) and x.get("名") in P:
                ppl.setdefault(x["名"], {"生死": "活"})["最后出场章"] = n
    for x in changes:
        nm, ch = x.get("人物"), x.get("变化")
        if nm not in P: continue
        p = ppl.setdefault(nm, {"生死": "活"})
        if ch == "死亡": p["生死"] = "死"; p["死于章"] = n
        elif ch == "受伤":
            new = str(x.get("说明", ""))[:40] or "受伤"; old = p.get("伤", "")
            p["伤"] = (old + "；" + new)[-80:] if old and new not in old else (old or new)
        elif ch == "痊愈": p.pop("伤", None)
        elif ch in ("离开", "到达"): p["所在"] = str(x.get("说明", ""))[:30]
    for nm, d in P.items():   # 生死表兜底：死亡章已过的人一律记死
        if d.get("death") is not None and d["death"] <= n and nm in ppl: ppl[nm]["生死"] = "死"
    ent["上章交接卡"] = {k: last.get(k) for k in ("故事日", "时段", "地点", "在场人物") if k in last}
    ent["上章未完"] = [str(x)[:60] for x in (last.get("未完动作") or [])][:4]
    ent["章"] = n
    return ent
