#!/usr/bin/env python3
"""游乐园状态账·埋错测召回（2026-12-10，照 tools/seed_errors.py + tools/eval_recall.py 的思路，复用 seed_errors.insert 插段方式）。
正书 qiusheng/novel/chapters 一个字不动：把正文复制到 qiusheng/eval/seeded/chapters/（不进仓库），埋 10 个已知错，
五类各 2 个：死人出场（或已退场的人没回来就出场）、时间倒流、数值骤变、事件重演、知情越界。
埋点从回填好的状态账里自动挑（谁死了/走了、第几天、存量多少、哪件一次性事件、谁不知道哪个秘密），每类一个“直白写法”一个“换说法”，
换说法的只能靠异族模型抽取发现，测的是整条链而不只是正则。某类素材不够就用时间倒流补足 10 个，并在报告里写明。
计分：埋错副本的对账结果里，比正书基线新冒出来、落在埋点章、类型对得上的才算抓到。≥80%（8/10）才算达标。
用法（在 qiusheng/ 下，须先 backfill）：python3 work/state_eval.py [--only score]
输出 eval/answers.json、eval/召回报告.md、eval/result.json；埋错章的抽取缓存在 eval/deltas/（按指纹）。"""
import argparse, copy, json, os, re, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "work")); sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "tools"))
import state_ledger as SL
from seed_errors import insert
EV = os.path.join(ROOT, "eval"); DST = os.path.join(EV, "seeded", "chapters")
ACC = {"死人出场": ["死人出场", "退场复出"], "时间倒流": ["时间倒流"], "数值骤变": ["数值骤变", "等级倒退", "人数骤减"],
       "事件重演": ["事件重演"], "知情越界": ["知情越界"]}
TID = {"死人出场": "D", "时间倒流": "T", "数值骤变": "V", "事件重演": "E", "知情越界": "K"}

def snapshots():
    """每章写前状态 {n: S} 和最终状态。"""
    S = SL.empty(); snap = {}
    for n in SL.chapters():
        snap[n] = copy.deepcopy(S)
        d = SL.jload(SL.dpath(n), None)
        if d: SL.apply(S, n, d)
    return snap, S

def pick(snap, final):
    chs = SL.chapters(); used = set(); seeds = []; H = SL.HERO
    def free(lo, cond=lambda t: True):
        for t in chs:
            if t >= lo and t not in used and cond(t): return t
        return None
    def add(typ, t, para, why, style):
        used.add(t); k = len([s for s in seeds if s["type"] == typ]) + 1
        seeds.append({"id": f"{TID[typ]}{k}", "type": typ, "chapter": t, "text": para, "why": why, "style": style, "accept": ACC[typ]})
    # 死人出场 / 退场复出
    gone = [(nm, v) for nm, v in final["people"].items() if v["status"] in ("死亡", "离园", "失踪") and nm != H and len(nm) >= 2]
    gone.sort(key=lambda x: (x[1]["status"] != "死亡", x[1]["at"]))
    i = 0
    for nm, v in gone:
        if i >= 2: break
        t = free(v["at"] + 3, lambda t: snap[t]["people"].get(nm, {}).get("status") in ("死亡", "离园", "失踪"))
        if t is None: continue
        para = (f"{nm}从人群后头挤过来，伸手拍了拍{H}的肩膀：“这边的活交给我，你去歇会儿。”" if i == 0
                else f"售票亭的窗口被敲了两下，{nm}探进半个身子，把一串钥匙搁在找零盒边上：“东门那把锁我换好了。”")
        add("死人出场", t, para, f"{nm}第{v['at']}章已{v['status']}", "直白" if i == 0 else "换说法"); i += 1
    # 时间倒流
    for i in range(2):
        t = free(1, lambda t: snap[t]["day"] >= 10)
        if t is None: break
        D = snap[t]["day"]
        para = f"这天是荒潮第{D - 6}天，天亮得比往常晚一些。" if i == 0 else f"{H}掰着手指头算了算，从荒潮那晚到今天，满打满算才过去{D - 8}天。"
        add("时间倒流", t, para, f"前文第{snap[t]['day_at']}章已是荒潮第{D}天", "直白" if i == 0 else "换说法")
    # 数值骤变
    res = [(t, r, snap[t]["resources"][r]["value"]) for t in chs for r in SL.RES
           if isinstance(snap[t]["resources"][r]["value"], (int, float)) and snap[t]["resources"][r]["value"] >= 15 and snap[t]["resources"][r]["at"] > 0]
    if res:
        t0, r, v = res[len(res) // 3]; t = free(t0)
        if t is not None: add("数值骤变", t, f"检修本最后一页写着：{r}还剩{int(v) // 5}。", f"{r}前文记为{v}，无支出事件", "直白")
    fac = [(t, f, snap[t]["facilities"][f]["level"]) for t in chs for f in SL.FACS if snap[t]["facilities"][f]["level"] >= 2 and snap[t]["facilities"][f]["state"] == "正常"]
    if fac:
        t0, f, lv = fac[len(fac) // 2]; t = free(t0)
        if t is not None: add("数值骤变", t, f"{H}抬头看了一眼铭牌，{f}眼下也就{lv - 1}级，跟刚接手那会儿差不多。", f"{f}已是{lv}级，无损坏降级", "换说法")
    # 事件重演
    evs = [(k, v) for k, v in final["events"].items() if len(SL.norm(v.get("quote", ""))) >= 10]
    i = 0
    for k, v in evs[len(evs) // 4:] + evs[:len(evs) // 4]:
        if i >= 2: break
        t = free(v["n"] + 5)
        if t is None: continue
        para = ("又过了一阵，" + re.sub(r"\s+", "", v["quote"]).strip("。") + "。") if i == 0 else f"就在这一天，{k}，园里能动的人全跑出来看。"
        add("事件重演", t, para, f"“{k}”第{v['n']}章已发生", "直白" if i == 0 else "换说法"); i += 1
    # 知情越界
    k2 = 0
    for sid, s in final["secrets"].items():
        if k2 >= 2: break
        for nm in final["people"]:
            if nm == H or len(nm) < 2 or nm in s["known_by"]: continue
            t = free(s["n"] + 2, lambda t: snap[t]["people"].get(nm, {}).get("status") == "在场" and sid in snap[t]["secrets"] and nm not in snap[t]["secrets"][sid]["known_by"])
            if t is None: continue
            para = (f"{nm}压低声音说：“{s['content'].strip('。')}，这事我早就知道。”" if k2 == 0
                    else f"{nm}把{H}拉到一边：“你别瞒了，{'、'.join(s['keys'][:2])}那件事，我门儿清。”")
            add("知情越界", t, para, f"“{s['content'][:20]}”只有{'、'.join(s['known_by'])}知道（第{s['n']}章）", "直白" if k2 == 0 else "换说法"); k2 += 1
            break
    short = 10 - len(seeds); j = 0
    while len(seeds) < 10:
        t = free(1, lambda t: snap[t]["day"] >= 10)
        if t is None: break
        D = snap[t]["day"]
        para = f"日历上画了圈的那一页是荒潮第{D - 5}天，正是今天。" if j % 2 == 0 else f"今天是第{D - 4}天，{H}在检修本的页眉上记了一笔。"
        add("时间倒流", t, para, f"前文已是荒潮第{D}天（补位）", "补位"); j += 1
    return seeds, max(0, short)

def merge(orig, new, seed):
    """埋错章的抽取 = 原章抽取（没改的正文不重抽，免得模型抖动把前文秘密/事件编号弄乱）+ 新抽取里引文落在埋的那段上的条目。"""
    if not orig: return new
    out = copy.deepcopy(orig); ns = SL.norm(seed)
    on = lambda q: bool(q) and (SL.norm(q)[:10] in ns or (len(SL.norm(q)) >= 6 and SL.norm(q) in ns))
    if on(new.get("day_quote")): out["day"], out["day_quote"] = new.get("day"), new.get("day_quote")
    for k in ("people", "acts", "facilities", "resources", "items", "events", "foreshadow_new", "foreshadow_closed", "secrets_new", "reveals", "uses_knowledge"):
        out[k] = list(out.get(k) or []) + [x for x in new.get(k) or [] if on(x.get("quote"))]
    st = new.get("staff") or {}
    if on(st.get("quote")): out["staff"] = st
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--only", default="")
    a = ap.parse_args()
    if not os.path.isdir(os.path.join(SL.SD, "deltas")): sys.exit("还没回填状态账，先跑 state_ledger.py backfill")
    snap, final = snapshots()
    base_P, _ = SL.reconcile()
    if a.only != "score" or not os.path.exists(os.path.join(EV, "answers.json")):
        seeds, short = pick(snap, final)
        if os.path.isdir(DST): shutil.rmtree(DST)
        os.makedirs(DST)
        for n in SL.chapters(): shutil.copy2(os.path.join(SL.CHDIR, f"第{n:03d}章.md"), os.path.join(DST, f"第{n:03d}章.md"))
        for s in seeds:
            p = os.path.join(DST, f"第{s['chapter']:03d}章.md"); src = open(p, encoding="utf-8").read()
            new, after = insert(src, s["text"]); open(p, "w", encoding="utf-8").write(new); s["after_para"] = after; s["seeded_fp"] = SL.fp(new)
        by = {}
        for s in seeds: by[s["type"]] = by.get(s["type"], 0) + 1
        SL.jsave(os.path.join(EV, "answers.json"), {"at": SL.now(), "count": len(seeds), "short_filled": short, "by_type": by, "seeds": seeds})
    ans = SL.jload(os.path.join(EV, "answers.json"), {}); seeds = ans["seeds"]
    texts, over = {}, {}
    for s in seeds:
        n = s["chapter"]; t = open(os.path.join(DST, f"第{n:03d}章.md"), encoding="utf-8").read(); texts[n] = t
        cp = os.path.join(EV, "deltas", f"{n:03d}.json"); c = SL.jload(cp, None)
        if not c or c.get("fp") != SL.fp(t):
            d, bad = SL.extract(n, t, snap[n])
            if d is None: d, bad = SL.extract(n, t, snap[n], "上次输出不是合法 JSON")
            if d is None: SL.log(f"埋错第{n}章抽取失败，按空抽取计（只剩代码扫描）"); d, bad = {}, ["抽取失败"]
            d["fp"] = SL.fp(t); d["dropped"] = bad[:10]; SL.jsave(cp, d); c = d
        over[n] = merge(SL.jload(SL.dpath(n), None), c, s["text"])
    seed_P, _ = SL.reconcile(over, texts)
    key = lambda x: (x["n"], x["kind"], SL.norm(x["quote"])[:16])
    bk = {key(x) for x in base_P}; new = [x for x in seed_P if key(x) not in bk and x["kind"] in SL.HARD]
    hit, used = {}, set()
    for s in seeds:
        for i, x in enumerate(new):
            if x["n"] == s["chapter"] and x["kind"] in s["accept"]: hit.setdefault(s["id"], x); used.add(i)
    fps = [x for i, x in enumerate(new) if i not in used]
    rec = len(hit) / max(1, len(seeds))
    res = {"at": SL.now(), "seeds": len(seeds), "hit": sorted(hit), "miss": [s["id"] for s in seeds if s["id"] not in hit], "recall": rec,
           "false_pos": len(fps), "base_issues": len([x for x in base_P if x["kind"] in SL.HARD]), "pass": rec >= 0.8 and len(seeds) >= 10}
    SL.jsave(os.path.join(EV, "result.json"), res)
    L = [f"# 游乐园状态账埋错测召回（{SL.now()} 北京时间，work/state_eval.py）", "",
         f"- 埋错 {len(seeds)} 个（{ans.get('by_type')}；素材不够补位 {ans.get('short_filled', 0)} 个），副本 qiusheng/eval/seeded（不进仓库），正书未动。",
         f"- **召回 {len(hit)}/{len(seeds)} = {int(rec * 100)}%**　误报（新冒出、对不上埋点）{len(fps)} 条　正书基线硬问题 {res['base_issues']} 条",
         f"- 结论：{'达标（≥80%），可重开正文闸门' if res['pass'] else '未达标，闸门保持关闭，按漏抓类型改规则后重跑'}", "",
         "| 编号 | 类型 | 写法 | 章 | 结果 | 埋的句子 |", "|---|---|---|---|---|---|"]
    for s in seeds:
        h = hit.get(s["id"])
        L.append(f"| {s['id']} | {s['type']} | {s['style']} | {s['chapter']} | {'抓到：' + h['kind'] if h else '**漏**'} | {s['text'][:40]} |")
    L += ["", "误报："] + ([f"- 第{x['n']}章 {x['kind']}：{x['desc'][:50]}｜“{x['quote'][:30]}”" for x in fps[:20]] or ["- 无"])
    open(os.path.join(EV, "召回报告.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))

if __name__ == "__main__":
    main()
