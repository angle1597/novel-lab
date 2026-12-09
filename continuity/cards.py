#!/usr/bin/env python3
"""写章/修稿前的三张卡（2026-12-09，对标 NovelAgent Handoff、axu-novel 人物现状、long-novel-writer progression）。只读台账，不调模型。
用法（两书 work/ 下的脚本）：
    sys.path.insert(0, <仓库根>/continuity); import cards as CD
    CD.block("datang", n, outline_text)   # 返回【上一章交接】+【出场人物状态】(+大唐【官职兵力账】)，直接拼进提示词
    CD.handoff(book, n) / CD.people(book, n, names) / CD.rank_ledger(n)
数据：continuity/state_<书>.json（check.py 每小时抽取：actors/locations/posts/forces/deaths）+ 上一章正文。
命令行自测：python3 continuity/cards.py datang 18"""
import hashlib, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
HERO = {"datang": "陆兴汉", "wuye": "沈一"}
ALIAS = {"datang": {"李世民": ["陛下", "太宗", "天子", "圣上", "皇帝"]}, "wuye": {}}

# 唐军职/官阶粗分级（只用于“不许无故倒退”）：数字越大越高。匹配取最高一档；匹配不到不参与比较。
RANKS = [(1, r"火长|伍长"), (2, r"队正|队副"), (3, r"旅帅"), (4, r"校尉"), (5, r"别将|果毅都尉|果毅"), (6, r"折冲都尉|折冲"),
         (7, r"(?<!中)郎将"), (8, r"中郎将"), (9, r"(?<!大)将军"), (10, r"大将军|行军总管|总管"), (11, r"都护|节度|经略"),
         (12, r"国公|郡公|县公|侯|王")]
SKIP = r"兼|代理|暂代|权知|追赠|虚衔|赐号|假称|冒充|曾任|旧职|前任"

def rank_of(title):
    t = str(title or "")
    if not t or re.search(SKIP, t): return 0
    t = re.sub(r"[（(].*?[)）]", "", t).strip()
    best = (-1, 0)   # 取“中心词”：结尾处那个职名（“折冲府校尉”是校尉，“安东都护府长史”结尾是长史→不比较）
    for r, p in RANKS:
        for m in re.finditer(p, t):
            if (m.end(), r) > best: best = (m.end(), r)
    return best[1] if best[0] >= len(t) - 1 else 0

_ST = {}
def state(book):
    p = os.path.join(HERE, f"state_{book}.json")
    m = os.path.getmtime(p) if os.path.exists(p) else 0
    if book not in _ST or _ST[book][0] != m:
        _ST[book] = (m, json.load(open(p, encoding="utf-8")) if m else {"chapters": {}})
    return _ST[book][1]

def ch_text(book, n):
    p = os.path.join(ROOT, book, "novel", "chapters", f"第{n:03d}章.md")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""

def body(t): return "\n".join(l for l in t.split("\n") if not l.startswith("#")).strip()

def exts(book, before):
    ch = state(book).get("chapters", {})
    return [(int(k), v.get("ext") or {}) for k, v in sorted(ch.items(), key=lambda x: int(x[0])) if int(k) < before and v.get("ext")]

TIMEW = r"(子时|丑时|寅时|卯时|辰时|巳时|午时|未时|申时|酉时|戌时|亥时|三更|四更|五更|拂晓|黎明|清晨|天亮|晌午|正午|午后|傍晚|黄昏|入夜|深夜|半夜|夜里|凌晨|第[一二三四五六七八九十百\d]+[夜天]|次日|翌日|当夜|当晚)"

def handoff(book, n, tail=450):
    if n <= 1: return "【上一章交接】本章是开篇，无。"
    t = ch_text(book, n - 1)
    if not t: return ""
    b = body(t); last = b[-tail:]; last = last[last.find("\n") + 1:] if "\n" in last[:120] else last
    rec = state(book).get("chapters", {}).get(str(n - 1)) or {}
    e = rec.get("ext") or {}
    stale = rec.get("fp") and rec.get("fp") != hashlib.md5(t.encode("utf-8")).hexdigest()[:12]
    times = re.findall(TIMEW, b[-1500:]) or re.findall(TIMEW, b)
    locs = [x for x in e.get("locations", []) if x.get("where")]
    hl = [x["where"] for x in locs if x.get("name") == HERO[book]] or [x["where"] for x in locs]
    tail_b = b[-1500:]
    who = []
    for a in e.get("actors", []):
        nm = a.get("name", "")
        if nm and nm not in who and (nm in tail_b or any(w in tail_b for w in ALIAS.get(book, {}).get(nm, []))): who.append(nm)
    lines = [f"【上一章交接（第{n-1}章结尾的状态，本章开头必须从这里接上）】",
             f"- 结尾时间：{times[-1] if times else '（末段未写明，按末段原文判断）'}",
             f"- 结尾地点：{hl[-1] if hl else '（台账未记，按末段原文判断）'}" + ("（台账为旧稿抽取，以末段原文为准）" if stale else ""),
             f"- 结尾在场人物：{'、'.join(who[:10]) if who else '（按末段原文）'}",
             "- 未完动作：见下面末段原文的最后一个动作或最后一句话。",
             f"- 上一章末段原文：\n{last}",
             "接法：第一段直接写上章最后一个动作的下一个动作或反应，不复述上章；上章停在对话就接着对话或写听者反应。"
             "要换地点/跳时间，先用一两句写清怎么过去的（走出某处、骑马赶往、次日清晨），不许无过渡跳场；"
             "人物的位置、伤势、官职、谁在场，任何变化都要写出看得见的原因。"]
    return "\n".join(lines)

def mentioned(book, text, extra=()):
    S = state(book); ppl = (S.get("ledger") or {}).get("people", {})
    names = [HERO[book]]
    for nm in ppl:
        if len(nm) >= 2 and nm not in names and (nm in text or any(w in text for w in ALIAS.get(book, {}).get(nm, []))): names.append(nm)
    for nm in extra:
        if nm not in names: names.append(nm)
    return names

def people(book, n, names, limit=12):
    E = exts(book, n); hero = HERO[book]
    seed_dead = {x["name"]: x for x in (state(book).get("seed") or {}).get("dead", []) if 0 < int(x.get("chapter") or 0) < n}
    out = []
    for nm in names[:limit]:
        died = where = post = None; seen = []; met = []; inj = None
        for k, e in E:
            acts = {a.get("name") for a in e.get("actors", [])}
            if nm in acts: seen.append(k)
            if nm != hero and nm in acts and hero in acts: met.append(k)
            for d in e.get("deaths", []):
                if d.get("name") == nm and died is None: died = (k, d.get("how", ""))
            for x in e.get("locations", []):
                if x.get("name") == nm and x.get("where"): where = (k, x["where"])
            for x in e.get("posts", []):
                if x.get("name") == nm and x.get("title"): post = (k, x["title"])
            for x in e.get("injuries", []):
                if x.get("name") == nm: inj = (k, x.get("what", ""))
        if died is None and nm in seed_dead: died = (seed_dead[nm]["chapter"], seed_dead[nm].get("how", ""))
        if not seen and not died and not post: continue
        s = f"- {nm}：" + (f"【已死】第{died[0]}章（{died[1][:20]}），本章不得以活人出场，只能被提起" if died else "活着")
        if where: s += f"；最近位置：{where[1]}（第{where[0]}章）"
        if post: s += f"；官职/身份：{post[1]}（第{post[0]}章）"
        if inj and n - inj[0] <= 10: s += f"；近伤：{inj[1][:16]}（第{inj[0]}章）"
        if seen: s += f"；最近出场第{seen[-1]}章"
        if nm != hero:
            s += (f"；与{hero}已同场{len(met)}次（首次第{met[0]}章）——不是初见，不许写成第一次见面" if met else f"；此前未与{hero}同场（若本章见面才是初见）")
        out.append(s)
    if not out: return ""
    return f"【出场人物状态（截至第{n-1}章，台账抽取；与此矛盾就是写错）】\n" + "\n".join(out)

def rank_ledger(n, who=None):
    who = who or HERO["datang"]; E = exts("datang", n)
    posts, forces = [], []
    for k, e in E:
        for x in e.get("posts", []):
            if x.get("name") == who and x.get("title") and (not posts or posts[-1][1] != x["title"]): posts.append((k, x["title"]))
        for x in e.get("forces", []):
            if x.get("name") == who and str(x.get("count", "")).isdigit(): forces.append((k, int(x["count"]), x.get("unit", "")))
    if not posts and not forces: return ""
    L = [f"【{who}官职兵力账（截至第{n-1}章；只能升或持平，降必须在本章写明贬职/受罚/战损/分兵/调走的事件）】"]
    if posts:
        formal = [p for p in posts if rank_of(p[1])]; other = [p for p in posts if not rank_of(p[1])]
        if formal:
            L.append("- 正式官职沿革：" + " → ".join(f"{t}（第{k}章）" for k, t in formal[-8:]))
            top = max(formal, key=lambda x: (rank_of(x[1]), x[0]))
            L.append(f"- 现任：{formal[-1][1]}；历来最高：{top[1]}（第{top[0]}章）。称呼、座次、能调动的人马与此相符")
        if other: L.append("- 差遣/兼职（可随事变动）：" + "；".join(f"{t}（第{k}章）" for k, t in other[-4:]))
    if forces:
        L.append("- 麾下兵力：" + " → ".join(f"{c}{u or '人'}（第{k}章）" for k, c, u in forces[-8:]) + f"；本章起点按最近一条（{forces[-1][1]}）")
    return "\n".join(L)

def block(book, n, outline=""):
    """拼好的整块，出错返回空串（卡片是辅助，不许拦住写作）。"""
    try:
        prev_actors = [a.get("name") for k, e in exts(book, n)[-1:] for a in e.get("actors", [])]
        names = mentioned(book, outline or "", [x for x in prev_actors if x and x in body(ch_text(book, n - 1))[-1500:]])
        parts = [handoff(book, n), people(book, n, names)]
        if book == "datang": parts.append(rank_ledger(n))
        return "\n".join(p for p in parts if p)
    except Exception as ex:
        print(f"cards.block({book},{n}) 失败：{type(ex).__name__} {ex}", file=sys.stderr); return ""

if __name__ == "__main__":
    b, n = sys.argv[1], int(sys.argv[2])
    ol = ""
    if len(sys.argv) > 3: ol = open(sys.argv[3], encoding="utf-8").read()
    print(block(b, n, ol))
