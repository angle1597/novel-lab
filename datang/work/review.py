#!/usr/bin/env python3
"""全书复核（免费模型，2026-12-07 重做）。在 datang/ 下运行：python3 work/review.py --vol K [--minutes 300]
每章：本地硬检（字数取 cfg.HARD/TARGET、重复段、半角引号、破折号、禁用词、元文字）→ 模型审稿（细纲、上一章结尾、事实账本）
→ 需要修的按问题单整章修改（过输出门、在硬区间、本地问题不增加才收）。
状态 work/state/review/volK.json（可续跑），报告 work/state/review/volK.md。只提交本卷章节与这两个文件和本卷日志。
2026-12-07 晚起为“滚动复核”：每卷写完立刻跑本脚本；每章审稿修改后再过收稿质检（ops.qc_repair，去味≥85、零禁用词、无现代物、硬区间），
过了才算定稿（清掉 work/state/repair/NNN.json），不过留在待修队列。全卷每章都复核过即写 work/state/review/volK.done，腾出写作名额。"""
import argparse, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops, orig, cont, facts as F
from core import rd, wr, log, N
sys.path.insert(0, os.path.join(os.path.dirname(core.ROOT), "tools")); import deai_enqueue as DE   # 2026-12-08 去味通顺修稿队列
import heartbeat as HB   # 2026-12-10 每章心跳（ops/heartbeat/datang-main.*.json），监工按心跳判卡死
import surgical_fix as SF   # 2026-12-10 手术刀修稿（tools/surgical_fix.py）：先逐句 SEARCH/REPLACE 修，3 轮全淘汰的问题才整章重写并标记

def dup_ratio(t):
    ps = [p.strip() for p in core.body_of(t).split("\n") if len(p.strip()) >= 12]
    if not ps: return 0.0
    seen, d = set(), 0
    for p in ps:
        d += p in seen; seen.add(p)
    return d / len(ps)

def local_issues(t):
    b = core.body_of(t); c = core.count_chars(t); out = []
    if c < cfg.TARGET[0]: out.append(f"字数不足：{c}字，需补到{cfg.TARGET[0]}以上（扩写细纲里写薄了的场景，不灌水）")
    if c > cfg.TARGET[1]: out.append(f"字数过多：{c}字，删过场与重复，压到{cfg.TARGET[1]}以内")
    r = dup_ratio(t)
    if r > 0.05: out.append(f"重复段落占比{r:.0%}，删除重复内容")
    if '"' in b: out.append("有半角引号，对白改用全角“”")
    out += core.chapfmt.quote_issues(t) + core.chapfmt.para_issues(t)   # 2026-12-08 漏引号、长段超限（晚间改为番茄长篇排版，见 research/番茄排版规范.md）
    dash = b.count("——")
    if dash > 3: out.append(f"破折号{dash}处，旁白不用破折号")
    tail = b.strip()[-260:]
    if re.search(r"命运|大时代|承载着|最后的时刻|历史的车轮|新的篇章", tail): out.append("结尾落在口号/升华套话（命运、大时代等），改成具体冲突或新信息收尾")
    if len(re.findall(r"冲啊", tail)) >= 1 and tail.count("“") >= 3: out.append("结尾是喊口号式群呼，改成具体动作或新信息")
    if re.search(r"\*[“”]|[”“]\*|\*\*", b): out.append("正文残留 Markdown 星号，去掉")
    g, why = core.gate(t, int(re.search(r"第(\d+)章", t).group(1)) if re.search(r"第(\d+)章", t) else 0)
    if not g: out.append("输出门不过：" + why)
    return c, out

def audit(n, text):
    p = f"""你是番茄男频历史文{cfg.BOOK}的责任编辑，严格审第{n}章。只输出一个 JSON。
【本章细纲】\n{core.outline_of(n) or '（缺）'}
【下一章细纲】\n{core.outline_of(n+1) or '（无）'}
【事实账本（截至本章前）】\n{F.view(n)[:5000]}
【上一章结尾】\n{ops.prev_tail(n, 1200)}
{ops.cards(n)}
【修正清单】\n{ops.fixes()[:3500]}
【本章正文】\n{text}
检查：1偏离细纲或漏关键事件 2与上一章/事实账本/交接卡/人物状态卡/官职兵力账矛盾（人名、官职与兵力无故倒退、地点、时间、谁死谁活、已见过的人写成初见、走出某处后无过渡接着在原地对话、一次性事件重复） 3违反修正清单或红线 4情节重复、原地打转、注水 5人物降智或OOC 6明显AI腔 7章末没有钩子 8违反修正清单第13条剧情与设定硬要求（升迁错位、郑景隆提前倒台、取胜手段照搬前卷、金手指赢了却无代价、打脸无收获、伏笔被错误回收或出现超时代地理、核心配角只当摆设）。
JSON：{{"score":1到10的整数,"verdict":"ok或fix","issues":[{{"type":"类别编号","desc":"具体问题，指出原句","how":"怎么改"}}]}}。score≥8且无1/2/3类问题时 verdict=ok。"""
    return core.ask_json(p, "track", f"rv{n}", need=["score"])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=300)
    ap.add_argument("--queue", action="store_true", help="2026-12-08：消化已复核卷的待修队列（每章最多再修 QMAX 次）")
    a = ap.parse_args(); k = a.vol
    if a.queue: return queue_main(k, a.minutes)
    core.LOG[0] = N(f"work/logs/review.vol{k}.log")
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + a.minutes * 60)
    sp, rp = f"{cfg.STATE}/review/vol{k}.json", f"{cfg.STATE}/review/vol{k}.md"
    st = json.loads(rd(sp) or "{}")
    lo, hi = cfg.VOLS[k - 1]
    orig.sync(k); cont.sync(k); pend = set(orig.pending()) | set(cont.pending())   # 原创性/连贯性待修章进待修队列；本卷已复核过的也再修一次
    for n in range(lo, hi + 1):
        if time.time() - t0 > a.minutes * 60 - 20 * 60 or core.stopped(): log("到时间或 STOP"); break
        if not core.have(n) or (str(n) in st and n not in pend): continue
        if k == 1 and not os.path.exists(N(f"{cfg.STATE}/repair/{n:03d}.json")): continue   # 卷1只修待修队列里的章
        review_one(n, k, st, sp, rp)
        HB.beat("datang-main", n, part=f"review{k}")
    finish_vol(k, st, lo, hi)

def save_surgical(n, k, text, t2, rec, rq):
    """12-10 21:50：整章重写/后续步骤遇到 LLMUnavailable 时，把已过门禁+对账的手术刀补丁先落盘提交再往上抛，不让补丁跟着丢。"""
    pats = rec.get("surgical", {}).get("patches") or []
    if not t2 or not pats: return
    c2, li2 = local_issues(t2); _, li = local_issues(text)
    if not (core.in_hard(c2) and len(li2) <= len(li)): log(f"第{n}章 模型不可用，手术刀稿字数/硬检不过，不收"); return
    wr(core.ch_path(n), t2); log(f"第{n}章 模型不可用，先收手术刀补丁 {len(pats)} 个")
    core.commit(f"datang 复核第{n}章（仍在待修）·待修队列第{rq}次·手术刀（模型不可用先收补丁）", [core.ch_path(n), f"work/logs/review.vol{k}.log", f"{cfg.STATE}/repair/{n:03d}.json"] + list(pats))

def review_one(n, k, st, sp, rp, light=False, rq=0, reason=""):
    """复核一章。light=True：只做收稿质检修整（qc_repair，逐段小修），不调审稿模型。返回 False 表示审稿 JSON 失败、下轮再来。"""
    if True:
        text = rd(core.ch_path(n)); chars, li = local_issues(text)
        if chars < cfg.TARGET[0]:   # 2026-12-09 短章先 beat 扩写（只补薄/缺的场景节拍），不让整章修稿去硬撑字数
            tx = ops.extend(n, text, core.title_of(n), core.outline_of(n), f"rvx{n}")
            cx, lx = local_issues(tx)
            if cx > chars and core.in_hard(cx) and len(lx) <= len(li):
                wr(core.ch_path(n), tx); log(f"第{n}章 beat 扩写收下 {chars}→{cx}字"); text, chars, li = tx, cx, lx
        if light:
            rv = {"score": None, "verdict": "ok", "issues": []}; li = []
        else:
            rv = audit(n, text)
            if rv is None: log(f"第{n}章 审稿 JSON 失败，下轮再审"); return False
        issues = [{"type": "硬检", "desc": x, "how": ""} for x in li] + [x for x in (rv.get("issues") or []) if isinstance(x, dict)]
        on = n in orig.pending()   # 原创性待修：必须整章改（修稿提示词经 ops.orig_rules 带上禁区和必须换写法的句子）
        if on: issues = [{"type": "原创性", "desc": orig.note(n)[:1500], "how": "这些句子整体换成新的写法和新的细节，剧情不变"}] + issues
        cn = n in cont.pending()   # 2026-12-08 连贯性审查（continuity/check.py）：死人复活、重复事件、顺序冲突、读不通的句子，带逐字原文
        if cn: issues = [x for x in cont.CH.issues(cont.BOOK, n)] + issues
        dq = DE.PREFIX in (reason or "")   # 2026-12-08 去味通顺修稿：问题单带逐条原句和改法，通顺第一
        if dq: issues = [{"type": "去味通顺", "desc": reason[reason.find(DE.PREFIX):][:2600], "how": "通顺问题逐条改通；AI腔按清单里的改法改；剧情、人物、对白内容不变"}] + issues
        cr = "冷读者终审：" in (reason or "")   # 2026-12-10 冷读者逐章终审（tools/cold_reader.py）：问题单带逐字原文和改法，缺的五要素要补
        if cr: issues = [{"type": "冷读者终审", "desc": reason[reason.find("冷读者终审："):].split("｜原队列：", 1)[0][:2600], "how": "按问题单逐条改；缺的目标/阻碍/转折/小兑现/追读钩子补成具体场面；剧情走向、人物、细纲不变"}] + issues
        rr = "通读读者：" in (reason or "")   # 2026-12-10 通读读者（tools/full_reader.py）：跨章矛盾/重复，带本章与前文原句，已文本核实
        if rr: issues = [{"type": "通读读者", "desc": reason[reason.find("通读读者："):].split("｜原队列：", 1)[0][:2400], "how": "只改本章这几句，让它和前文对上；剧情走向不变"}] + issues
        # 2026-12-15 总编工单：用户/Hark 追加的“【追加…】”段过去不认前缀、或被 2400 字截断，模型根本没看到，质检一过就把工单删了（第1、163章吞单）。
        # 现在单独抽出来放最前面，必须落实；没落实（正文没被采用）不许删工单。
        ed_txt = "\n".join(re.findall(r"【追加[^】]*】[\s\S]*?(?=【追加|$)", reason or ""))[:3000]
        if ed_txt: issues = [{"type": "总编工单", "desc": ed_txt, "how": "必须照工单落实（该加的段落要真加进正文），其余正文不动"}] + issues
        need = bool(ed_txt) or rr or cr or dq or on or cn or bool(li) or rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8
        rec = {"score": rv.get("score"), "chars_before": chars, "issues": issues, "fixed": False, "at": ops.now()}
        if need:
            # 2026-12-10 手术刀修稿：原创性待修仍整章换写法；其余问题先逐句修（硬检的字数/排版交给后面的 extend/compress/qc_repair），
            # 3 轮候选全淘汰的问题才整章重写（只带这些问题），并在记录里标 whole_rewrite。
            t2 = None
            sf_iss = [] if on else [y for x in issues if x.get("type") != "硬检" for y in (SF.issues_from_reason(x.get("desc", "")) if x.get("type") in ("冷读者终审", "去味通顺", "通读读者") else [x])]
            left = [x for x in issues if x.get("type") != "硬检"] if on else []
            if sf_iss and os.getenv("SURGICAL", "1") == "1":
                t_sf, sf_rec = SF.fix(n, text, sf_iss, tag=f"sf{n}")
                rec["surgical"] = {"fixed": len(sf_rec["fixed"]), "failed": len(sf_rec["failed"]), "patches": sf_rec["patches"]}
                if t_sf: t2 = t_sf
                left = [{"type": "手术刀未修成", "desc": f.get("issue", ""), "how": "只改相关段落"} for f in sf_rec["failed"]]
                if not t_sf and not sf_rec["failed"]: left = sf_iss
            elif sf_iss:
                left = issues
            dl_left = float(os.getenv("DATANG_DEADLINE") or 0) - time.time()
            if t2 and left and os.getenv("DATANG_DEADLINE") and dl_left < 15 * 60:
                # 12-10 21:50：离 deadline 不到 15 分钟还去整章重写，模型一熔断就抛 LLMUnavailable，已收下的手术刀补丁连同正文全丢
                # （run 48528949268 queue3 第81章 3 个补丁、90 分钟白干）。这时先收补丁，剩下的问题留给下一轮。
                log(f"第{n}章 离 deadline {int(dl_left // 60)} 分钟，跳过整章重写，先收手术刀补丁"); left = []
            if left or (not sf_iss and not on and (rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8)):
                base_t = t2 or text
                try:
                    t_full = ops.edit_full(n, base_t, core.title_of(n), "按问题单修改：\n" + json.dumps(left or issues, ensure_ascii=False, indent=1)[:5000], f"rv{n}", core.outline_of(n) or "")
                except core.llm.LLMUnavailable:
                    save_surgical(n, k, text, t2, rec, rq); raise
                if t_full: t2 = t_full; rec["whole_rewrite"] = True; log(f"第{n}章 手术刀未修成 {len(left)} 条，整章重写并标记")
            if t2:
                if core.count_chars(t2) < cfg.TARGET[0]: t2 = ops.extend(n, t2, core.title_of(n), core.outline_of(n), f"rv{n}")
                if core.count_chars(t2) > cfg.TARGET[1]: t2 = ops.compress(n, t2, core.title_of(n), f"rv{n}")
                c2, li2 = local_issues(t2)
                nw, nwhy = DE.no_worse(text, t2, n, "datang", score=dq)   # 2026-12-08 通顺不许变差（去味修稿另要人味分不掉）
                if not nw: log(f"第{n}章 修稿未采用：{nwhy}")
                if core.in_hard(c2) and len(li2) <= len(li) and nw:
                    wr(core.ch_path(n), t2); rec.update(fixed=True, chars_after=c2, deai=nwhy if dq else None)
        osp = orig.state_path(n); csp = cont.state_path(n)
        if on: orig.mark(n, rec["fixed"]); rec["orig"] = "已换写法" if rec["fixed"] else "修稿未采用"
        if cn: cont.mark(n, rec["fixed"]); rec["continuity"] = "已按连贯性问题单修" if rec["fixed"] else "连贯性修稿未采用"
        cur = rd(core.ch_path(n))
        try:
            t3, ok3, probs3, idx3, did3 = ops.qc_repair(n, cur, core.title_of(n), f"rq{n}", core.outline_of(n) or "", rounds=3)
        except core.llm.LLMUnavailable:
            if rec.get("fixed"): save_surgical(n, k, text, cur, rec, rq)   # 正文已写回，提交它和补丁
            raise
        if t3 != cur and (ok3 or len(probs3) < len(core.qc(cur, n)[1])): wr(core.ch_path(n), t3); rec["qc_fixed"] = did3
        rp_n = f"{cfg.STATE}/repair/{n:03d}.json"
        cs = ops.ch_state(n); cs.update({"check_ok": ok3, "final": ok3, "index": idx3, "chars": core.count_chars(rd(core.ch_path(n)))}); ops.save_ch_state(n, cs)
        if ed_txt and not rec.get("fixed"):
            # 总编工单没落实：保留原工单（含追加段），记 watchdog，等 Hark 亲笔
            wr(rp_n, json.dumps({"n": n, "reason": reason, "at": ops.now(), "rq": rq, "ed_unfixed": True}, ensure_ascii=False) + "\n")
            open(N("../watchdog/alerts.md") if os.path.exists(N("../watchdog")) else N("work/logs/ed_unfixed.log"), "a", encoding="utf-8").write(f"- {ops.now()} datang 第{n}章 总编工单未落实（修稿未采用），工单保留待 Hark 亲笔\n")
            log(f"第{n}章 总编工单未落实，工单保留")
        elif ok3:
            if os.path.exists(N(rp_n)): os.remove(N(rp_n))
        else:
            wr(rp_n, json.dumps({"n": n, "reason": "复核后质检仍未过：" + "；".join(probs3), "at": ops.now(), "rq": rq}, ensure_ascii=False) + "\n")
        rec.update(qc_ok=ok3, qc_left="；".join(probs3), index=idx3)
        cur_st = json.loads(rd(sp) or "{}"); cur_st[str(n)] = rec; st.clear(); st.update(cur_st)   # 2026-12-08 先读盘上最新（同卷复核与待修队列 job 可能并行），只改本章这一键
        wr(sp, json.dumps(st, ensure_ascii=False, indent=1) + "\n")
        line = f"第{n}章 评分{rec['score']} 字数{chars}{'→' + str(rec.get('chars_after')) if rec.get('fixed') else ''} {'已修' if rec['fixed'] else ('修稿未采用' if need else '通过')}；" + "；".join(str(i.get('desc', ''))[:40] for i in issues[:4])
        open(N(rp), "a", encoding="utf-8").write(line + "\n"); log(line)
        core.commit(f"datang 复核第{n}章{'（定稿）' if ok3 else '（仍在待修）'}{'·待修队列第'+str(rq)+'次' if rq else ''}{'·手术刀' if rec.get('surgical', {}).get('patches') else ''}", [core.ch_path(n), sp, rp, rp_n, ops.ch_state_path(n), f"work/logs/review.vol{k}.log", osp, csp] + [p for p in rec.get("surgical", {}).get("patches", [])])
        return True

QMAX = 2   # 已复核卷的待修章，队列消化最多再修 2 次；仍不过的留给人工（写在 work/review/待重修.txt）

def queue_todo(k):
    lo, hi = cfg.VOLS[k - 1]; out = []
    import aggregate
    only = None if aggregate.vol_reviewed(k) else set(orig.pending()) | set(cont.pending())   # 未复核完的卷只修原创性待修章，其余留给滚动复核
    for n in range(lo, hi + 1):
        if only is not None and n not in only: continue
        p = N(f"{cfg.STATE}/repair/{n:03d}.json")
        if not core.have(n) or not os.path.exists(p): continue
        try: d = json.load(open(p, encoding="utf-8"))
        except Exception: d = {}
        if int(d.get("rq", 0)) < QMAX: out.append((n, d))
    return out

def queue_main(k, minutes):
    """2026-12-08：卷复核完以后，待修队列（work/state/repair/NNN.json）里的章没人再管。这里逐章再修：
    原因是“体检补规则漏网”（瞬间/现代词/套路章末）的只做逐段质检修整；其他原因走完整复核（审稿+整章改+质检修整）。"""
    core.LOG[0] = N(f"work/logs/review.vol{k}.log")
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + minutes * 60)
    sp, rp = f"{cfg.STATE}/review/vol{k}.json", f"{cfg.STATE}/review/vol{k}.md"
    st = json.loads(rd(sp) or "{}")
    orig.sync(k); cont.sync(k)   # 2026-12-08 只同步本卷（并行 job 不再互改别卷待修文件）；原创性待修章（originality/待修.datang.md）、连贯性问题章（continuity/）并入待修队列
    cap = int(os.getenv("DEAI_CAP", "2"))   # 2026-12-08 去味通顺体检：本卷每次最多新入队 cap 章（通顺问题优先），只入队不卡写作；DEAI_CAP=0 关掉
    if cap > 0:
        got, _ = DE.sync("datang", k, cap)
        if got:
            log(f"去味通顺体检入队：{got}")
            core.commit(f"datang 卷{k}去味通顺体检入队{len(got)}章", [f"{cfg.STATE}/repair/{n:03d}.json" for n in got] + [os.path.relpath(DE.state_path("datang", k), core.ROOT)])
    for n, d in queue_todo(k):
        if time.time() - t0 > minutes * 60 - 20 * 60 or core.stopped(): log("到时间或 STOP"); break
        rq = int(d.get("rq", 0)) + 1
        light = str(d.get("reason", "")).startswith("体检补规则漏网")
        HB.beat("datang-main", n, part=f"queue{k}", note="开工")   # 12-10 16:00 开工也跳：限流时单章可超 45 分钟，首章前一跳都没有会被误杀
        log(f"===== 待修队列 第{n}章 第{rq}次（{'轻修' if light else '完整复核'}）：{str(d.get('reason',''))[:80]}")
        # 先把次数记上，防止同一章失败后无限重来
        d["rq"] = rq; wr(f"{cfg.STATE}/repair/{n:03d}.json", json.dumps(d, ensure_ascii=False) + "\n")
        if not review_one(n, k, st, sp, rp, light=light, rq=rq, reason=str(d.get("reason", ""))):
            core.commit(f"datang 待修队列第{n}章第{rq}次审稿失败", [f"{cfg.STATE}/repair/{n:03d}.json", f"work/logs/review.vol{k}.log"])
        HB.beat("datang-main", n, part=f"queue{k}")

def finish_vol(k, st, lo, hi):
    if True:
        pass
    todo1 = [n for n in range(lo, hi + 1) if os.path.exists(N(f"{cfg.STATE}/repair/{n:03d}.json")) and str(n) not in st] if k == 1 else None
    if (k == 1 and not todo1) or (k > 1 and all(str(n) in st for n in range(lo, hi + 1)) and all(core.have(n) for n in range(lo, hi + 1))):
        dp = f"{cfg.STATE}/review/vol{k}.done"
        bad = [n for n in range(lo, hi + 1) if str(n) in st and not st[str(n)].get("qc_ok")]
        wr(dp, ops.now() + f"\n待修 {bad}\n"); core.commit(f"datang 卷{k}滚动复核完成（待修{len(bad)}章）", [dp])
        core.summary(f"- **卷{k}复核完成**，待修 {bad}")

if __name__ == "__main__":
    try:
        main()
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用：{e}"); core.summary(f"- 复核：模型不可用（{e}）")
