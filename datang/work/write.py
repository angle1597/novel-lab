#!/usr/bin/env python3
"""《大唐》写章（2026-12-07 重做）。在 datang/ 下运行：python3 work/write.py --vol K --minutes 300 [--wait 200]
- 卷K细纲 done（novel/outline/volK.done）才开写；没 done 就每 5 分钟拉一次仓库等，最多 --wait 分钟。
- 卷内严格串行；同时最多 7 卷（卷2–8 全部）由工作流 matrix 控制，各路用 LLM_LANE 错开首选模型。
- 提示带：事实账本（截至本章前）、上一卷结尾卡（volK.start.md）、最近 5 章摘要、上一章结尾、本章与下一章细纲、史料片段。
- 输出门 → 字数（不足续写缺失场景，超了压缩）→ 去AI味体检（最多修 2 轮，择优）→ 不在硬区间进重写队列并停本卷。
- 每章写完只提交自己的文件：正文、work/state/ch/NNN.json、work/state/redo/NNN.json、本卷日志。
- 每卷前 3 章写完做接缝审查（work/state/seam/volK.json），查出的问题交模型改对应章。"""
import argparse, os, re, sys, time, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops, facts as F
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools")); import heartbeat as HB   # 2026-12-10 每章心跳
from core import rd, wr, log, N

VOL = 0
CARD = {}   # 本轮各章的写前约束卡（写后 track 逐条核对）
def redo_path(n): return f"{cfg.STATE}/redo/{n:03d}.json"
def seam_path(k): return f"{cfg.STATE}/seam/vol{k}.json"

def load_json(p):
    try: return json.loads(rd(p) or "null")
    except Exception: return None

def paths(n):
    return [core.ch_path(n), ops.ch_state_path(n), redo_path(n), f"{cfg.STATE}/repair/{n:03d}.json", f"work/logs/write.vol{VOL}.log"]

# 原创性审查（originality/）：竞品撞车禁区 + 本章待修句子进写作提示词
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "originality")); import prompt_hook as OH

def voice():
    return core.body_of(rd(core.ch_path(1)))[:1500]

def draft_prompt(n, title, ol, note="", card=""):
    k = core.vol_of(n)
    import ledger, shape
    led = ledger.render(n, shape.names_of(ol))
    return f"""你是番茄男频历史网文{cfg.BOOK}的主笔。写第{n}章正文。
【剧情与设定修正清单（最高优先级）】\n{ops.fixes()}
{OH.block("datang")}
{OH.chapter_note("datang", n)}
【设定集】\n{rd('novel/01-设定集.md')[:9000]}
【事实账本（截至本章之前，不得矛盾：已死的人不能活着出场，已发生的一次性事件不能再发生，时间只往前走）】\n{F.view(n)}
【上一卷结尾状态卡（本卷开局的事实来源）】\n{rd(f'novel/outline/vol{k}.start.md')[:6000] or '（第一卷，无）'}
【最近5章摘要】\n{ops.recent_summaries(n)}
【上一章结尾】\n{ops.prev_tail(n)}
{ops.cards(n, ol)}
{led}
【本章细纲（必须写到其中每个情节节点）】\n{ol}
【写前约束卡（写完会逐条核对，不满足退回待修）】\n{card}
【下一章细纲（只为章尾钩子对齐，不要提前写）】\n{core.outline_of(n + 1) or '（无）'}
【相关史料原文（背景参考，分歧点前战役结果按史料；对白不要文言化）】\n{ops.shiliao(ol)}
【文风样本（第1章开头，照这个味道写）】\n{voice()}
【反AI味手册】\n{ops.rules()}
{ops.GUIDE_RULES}
{ops.opening_rules(n)}
{ops.HARD_RULES.replace('第一行写章头', f'第一行写“# 第{n}章 {title}”')}
{('【上次此章没过关的原因，这次必须避免】' + chr(10) + note) if note else ''}"""

def repair_path(n): return f"{cfg.STATE}/repair/{n:03d}.json"

def polish(n, text, title, tag):
    """收稿质检（正文不放宽）：去味≥85、零禁用词、无现代物、硬区间字数。最多修 3 轮择优。返回 (text, ok, idx, probs)。"""
    t, ok, probs, idx, did = ops.qc_repair(n, text, title, tag, core.outline_of(n) or "", rounds=3)
    return t, ok, idx, probs

def write_one(n, note=""):
    ol = core.outline_of(n)
    if not ol: raise SystemExit(f"第{n}章细纲缺失")
    title = core.title_of(n); tag = f"w{n}"
    ending = ops.pick_ending(n); card = ops.constraint_card(n, ending)
    CARD[n] = card
    text = None
    for i in range(3):
        res = core.ask(draft_prompt(n, title, ol, note, card), "draft", f"{tag}_d{i}")
        text, why = core.gate(res["text"], n, res["finish"])
        if text: break
        log(f"第{n}章 初稿被输出门拦下（第{i+1}次）：{why}"); note = (note + "\n" if note else "") + f"上一稿被拒：{why}"
    if not text: return None, "初稿三次没过输出门：" + note[-200:], 0, False
    text = re.sub(r"^# 第\d+章 .*", f"# 第{n}章 {title}", text, count=1)
    import shape
    text = shape.tidy(text)   # 2026-12-08：去重句、合并碎段（确定性，不调模型）
    c = core.count_chars(text)
    if c < cfg.TARGET[0]: text = ops.extend(n, text, title, ol, tag)
    if core.count_chars(text) > cfg.TARGET[1]: text = ops.compress(n, text, title, tag)
    text, ok, idx, probs = polish(n, text, title, tag)
    c = core.count_chars(text)
    # 2026-12-08 提速：修 3 轮后字数仍不在硬区间，不再退回重写队列堵住本卷；正文按“未过质检”收下（不算定稿），进待修队列，卷完复核再修
    if not core.in_hard(c): return text, f"字数{c}不在硬区间{cfg.HARD}" + ("" if ok else "；" + "；".join(probs)), idx, False
    return text, ("ok" if ok else "；".join(probs)), idx, ok

def accept(n, text, idx, ok, extra=None, why=""):
    """质检通过才算定稿（final）。没过：正文先放着供后文衔接，但不算定稿，进待修队列（work/state/repair/NNN.json），卷完复核时再修。"""
    wr(core.ch_path(n), text)
    tr = ops.track(n, text, f"w{n}", CARD.get(n, ""))
    ck = tr.get("check") if isinstance(tr.get("check"), dict) else None
    # 核对不过必须给出原句/理由才算数（模型偶尔把 forbid_hit 填反且 why 为空，这种不当真，只记日志）
    if ok and ck and (ck.get("must") is False or ck.get("forbid_hit") is True) and len(str(ck.get("why") or "").strip()) < 6:
        log(f"第{n}章 约束卡核对给了不合格但没写理由，视为误判：{ck}"); ck = None
    if ok and ck and (ck.get("must") is False or ck.get("forbid_hit") is True):
        ok = False; why = "写后核对约束卡未过：" + str(ck.get("why", ""))[:120]   # 不满足退回待修（不算定稿），不堵后面
    st = {"n": n, "title": core.title_of(n), "chars": core.count_chars(text), "index": idx, "check_ok": ok, "final": ok, "at": ops.now()}
    if ok:
        if os.path.exists(N(repair_path(n))): os.remove(N(repair_path(n)))
    else:
        wr(repair_path(n), json.dumps({"n": n, "reason": f"写作质检未过：{why}", "at": ops.now()}, ensure_ascii=False) + "\n")
    st.update(tr)
    if extra: st.update(extra)
    ops.save_ch_state(n, st)
    if os.path.exists(N(redo_path(n))): os.remove(N(redo_path(n)))
    core.commit(f"datang 第{n}章 {st['title']}（{st['chars']}字）", paths(n))
    log(f"第{n}章 {'定稿' if ok else '未过质检，进待修队列'}：{st['chars']}字 指数{idx} {why if not ok else ''}")
    core.summary(f"- 第{n}章 {st['title']}：{st['chars']}字，去味指数 {idx}，{'质检通过（定稿）' if ok else '质检未过，进待修队列（不算定稿）：' + why}")

def seam(k):
    lo = cfg.VOLS[k - 1][0]
    if load_json(seam_path(k)) is not None or not all(core.have(m) for m in range(lo, lo + 3)): return
    prev = core.body_of(rd(core.ch_path(lo - 1)))[-2000:] if core.have(lo - 1) else "（上一卷末章未写出）"
    chs = "\n\n".join(f"【第{m}章】\n" + core.body_of(rd(core.ch_path(m)))[:3800] for m in range(lo, lo + 3))
    p = f"""你是{cfg.BOOK}的连续性编辑，做卷{k}开头的接缝审查。对照上一卷结尾状态卡、事实账本、上一卷末章结尾，检查卷{k}第{lo}–{lo+2}章：
时间是否倒流或跳得不合理；人物位置、官职、伤病、生死是否与上一卷结尾矛盾；已死的人是否活着出场；已发生的一次性事件是否又发生；是否提前写了后面卷的地点或事件；三章之间是否重复。
只输出一个 JSON：{{"ok":true或false,"problems":[{{"chapter":章号,"desc":"具体问题，引原句","fix":"怎么改"}}]}}。只列真正的硬伤，没有就给空数组。
【上一卷结尾状态卡】\n{rd(f'novel/outline/vol{k}.start.md')[:6000]}
【事实账本】\n{F.view(lo)}
【上一卷末章结尾】\n{prev}
{chs}"""
    o = core.ask_json(p, "plan", f"seam{k}", need=["ok"])
    if o is None: log(f"卷{k}接缝审查 JSON 失败，下轮再审"); return
    probs = [x for x in (o.get("problems") or []) if isinstance(x, dict) and str(x.get("chapter", "")).strip().isdigit()]
    fixed = []
    for m in sorted({int(x["chapter"]) for x in probs}):
        if not (lo <= m < lo + 3): continue
        ins = "\n".join(f"- {x.get('desc','')}；改法：{x.get('fix','')}" for x in probs if int(x["chapter"]) == m)
        t = rd(core.ch_path(m))
        t2 = ops.edit_full(m, t, core.title_of(m), "修正下列连续性硬伤：\n" + ins, f"seam{k}_{m}", core.outline_of(m))
        if t2 and core.in_hard(core.count_chars(t2)):
            wr(core.ch_path(m), t2); fixed.append(m)
            st = ops.ch_state(m); st["seam_fixed"] = ins[:600]; ops.save_ch_state(m, st)
    wr(seam_path(k), json.dumps({"ok": bool(o.get("ok")), "problems": probs, "fixed": fixed, "at": ops.now()}, ensure_ascii=False, indent=1) + "\n")
    core.commit(f"datang 卷{k}接缝审查（{len(probs)}处，改了{fixed}）", [seam_path(k), f"work/logs/write.vol{k}.log"] + [p for m in fixed for p in (core.ch_path(m), ops.ch_state_path(m))])
    log(f"卷{k}接缝审查：{len(probs)}处问题，已改 {fixed}")
    core.summary(f"- 卷{k}接缝审查：{len(probs)} 处问题，已改第 {fixed} 章")

def wait_outline(k, minutes):
    t0 = time.time()
    while not (core.outline_done(k) and os.path.exists(N(f"novel/outline/vol{k}.start.md"))):
        if time.time() - t0 > minutes * 60 or core.stopped(): return False
        pf = rd(f"{cfg.STATE}/plan.failed").split("\n")[0]
        if pf and float(pf) > t0: log("细纲本轮已失败，不再等"); return False
        log(f"卷{k}细纲未定稿，5 分钟后再拉仓库")
        time.sleep(300); core.git("pull", "-q", "--rebase", "--autostash")
    return True

def main():
    global VOL
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True)
    ap.add_argument("--minutes", type=int, default=300); ap.add_argument("--wait", type=int, default=200); ap.add_argument("--max", type=int, default=999)
    a = ap.parse_args(); VOL = k = a.vol
    core.LOG[0] = N(f"work/logs/write.vol{k}.log")
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + a.minutes * 60)
    if core.stopped(): log("STOP，退出"); return
    if not os.path.exists(N(f"{cfg.STATE}/fix1.done")): log("第1–40章清理未完成，不写"); return
    if k > 1 and not wait_outline(k, a.wait): log(f"卷{k}细纲没等到，本轮不写"); core.summary(f"- 卷{k}：细纲未定稿，本轮未写"); return
    lo, hi = cfg.VOLS[k - 1]; wrote = 0
    while wrote < a.max:
        if core.stopped(): log("STOP"); break
        if time.time() - t0 > a.minutes * 60 - 30 * 60: log("剩余时间不足 30 分钟，交给下一轮"); break
        seam(k)
        n = next((m for m in range(lo, hi + 1) if not core.have(m)), None)
        if n is None: log(f"卷{k}全部写完"); break
        r = load_json(redo_path(n)) or {}
        if r.get("tries", 0) >= 4: log(f"第{n}章已失败 {r['tries']} 次，停本卷等人工"); core.summary(f"- 第{n}章 连续失败 {r['tries']} 次，卷{k}停写"); break
        log(f"===== 第{n}章 开写" + (f"（重写队列第{r.get('tries',0)+1}次）" if r else ""))
        text, why, idx, ok = write_one(n, r.get("reason", ""))
        if text is None:
            r = {"n": n, "reason": why, "tries": r.get("tries", 0) + 1, "at": ops.now()}
            wr(redo_path(n), json.dumps(r, ensure_ascii=False) + "\n")
            core.commit(f"datang 第{n}章进重写队列：{why[:40]}", paths(n))
            log(f"第{n}章 进重写队列：{why}"); core.summary(f"- 第{n}章 进重写队列：{why}")
            HB.beat("datang-main", n, part=f"write{k}", note="进重写队列")
            if r["tries"] % 2 == 0: break     # 同一轮连续两次失败，停本卷，下一轮再来
            continue
        accept(n, text, idx, ok, why=why); wrote += 1
        HB.beat("datang-main", n, part=f"write{k}")
    seam(k)
    log(f"卷{k} 本轮写了 {wrote} 章")

if __name__ == "__main__":
    try:
        main()
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用，交给下一轮：{e}"); core.summary(f"- 卷{VOL}：模型不可用，本轮停在这里（{e}）"); sys.exit(3)
