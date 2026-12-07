#!/usr/bin/env python3
"""第1–40章复修（fix1 v2，2026-12-07 23:30 用户要求“大唐先把前 40 章全部弄好”）。在 datang/ 下运行：python3 work/fix1.py --minutes 320
标准（正文不放宽）：过输出门、自制扫描零 FAIL（零禁用词）、无现代物、无叙述第一人称、去味指数≥85、字数 3000–4300。
每章：确定性清理（章头、思考稿截断、崔九→九郎、叙述薛礼→薛仁贵）→ 质检 → 不过交免费模型修（逐段小修 / 整章按问题单改 / 续写缺失场景 / 压缩）
→ 再质检；每次尝试内最多 3 轮，每章最多 3 次尝试，仍不过记入待修队列（work/review/待重修.txt 由 aggregate.write_queue 生成）。
每章只提交本章正文、work/state/fix1v2/NNN.json、work/state/ch/NNN.json。40 章都“通过或试满 3 次”才写 work/state/fix1.done。"""
import argparse, os, re, sys, time, json, threading
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops, aggregate
from core import rd, wr, log, N

MIN_FIX = 3000
LOCK = threading.Lock()

def st_path(n): return f"{cfg.STATE}/fix1v2/{n:03d}.json"
def load(n):
    try: return json.loads(rd(st_path(n)) or "{}")
    except Exception: return {}

def deterministic(n, t):
    """章头规范化、截掉章头前的思考稿、称呼替换。不新增任何文字。"""
    t = t.replace("\r", "")
    m = re.search(rf"^#\s*第\s*{n}\s*章[^\n]*$", t, re.M)
    if m: t = t[m.start():]
    head, _, body = t.partition("\n")
    title = core.title_of(n)
    head = f"# 第{n}章 {title}"
    body = re.sub(r"\n*[（(](本章完|完|未完待续|待续)[)）]\s*$", "", body.strip())
    body = body.replace("崔九郎", "九郎")
    body = re.sub(r"崔九(?!郎)", "九郎", body)
    body = ops.narration_sub(body, [("薛礼", "薛仁贵")])
    body = re.sub(r'"([^"\n]*)"', r"“\1”", body)
    return head + "\n\n" + body.strip() + "\n"

QIN_DEAD = re.compile(r"老秦头?[^。！\n]{0,30}(死了|断了气|咽了气|没了气息|阵亡|战死|尸身|收尸|下葬)")

def fix_one(n):
    tag = f"f2_{n}_{load(n).get('tries', 0)}"
    t = deterministic(n, rd(core.ch_path(n)))
    title = core.title_of(n); ol = core.outline_of(n) or ""
    did = []
    g, why = core.gate(t, n)
    if not g and ("英文" in why or "元文字" in why or "章头" in why):   # 正文不可用（如原第19章英文思考稿）→ 按细纲整章重写
        for i in range(3):
            res = core.ask(f"""你是{cfg.BOOK}的主笔。第{n}章原稿不可用，作废。请严格按本章细纲重写第{n}章正文。
【剧情与设定修正清单】\n{ops.fixes()}
【设定集】\n{rd('novel/01-设定集.md')[:8000]}
【本章细纲】\n{ol}
【上一章结尾】\n{ops.prev_tail(n)}
【下一章开头（要接得上）】\n{core.body_of(rd(core.ch_path(n + 1)))[:1200]}
【文风样本】\n{core.body_of(rd(core.ch_path(1)))[:1500]}
【反AI味手册】\n{ops.rules()[:5000]}
{ops.HARD_RULES.replace('第一行写章头', f'第一行写“# 第{n}章 {title}”')}""", "draft", f"{tag}_rw{i}")
            t2, why2 = core.gate(res["text"], n, res["finish"])
            if t2: t = deterministic(n, t2); did.append("按细纲整章重写"); break
            log(f"第{n}章 重写稿被拦（{why2}）")
    if n == 22 and QIN_DEAD.search(core.body_of(t)):
        t2 = ops.edit_full(n, t, title, "本章原稿写老秦头死了。改为：老秦头身受重伤、昏迷不醒但没有死，被抬下去救治（后文他还活着出场）。删掉一切死亡、断气、收尸、下葬、祭奠的描写，换成重伤、抢救、昏迷、军医接手；与老秦头无关的内容一字不改。", f"{tag}_qin", ol, min_ratio=0.9)
        if t2: t = deterministic(n, t2); did.append("老秦头改重伤未死")
    t, ok, probs, idx, d2 = ops.qc_repair(n, t, title, tag, ol, rounds=3, min_chars=MIN_FIX)
    t = deterministic(n, t)
    return t, did + d2, ok, probs, idx

def do_chapter(n, t0, minutes):
    st = load(n)
    if st.get("ok") or st.get("tries", 0) >= 3: return
    if time.time() - t0 > minutes * 60 - 25 * 60 or core.stopped(): return
    log(f"===== fix1 第{n}章（第{st.get('tries', 0) + 1}次）")
    orig = rd(core.ch_path(n))
    t, did, ok, probs, idx = fix_one(n)
    oq = core.qc(orig, n)
    nq = core.qc(t, n)
    keep_new = ok or (len(nq[1]) <= len(oq[1]) and t != orig)
    st = {"n": n, "ok": ok, "did": did, "left": "；".join(probs), "index": idx, "chars": core.count_chars(t), "tries": st.get("tries", 0) + 1, "at": ops.now()}
    paths = [st_path(n)]
    if keep_new:
        cs = ops.ch_state(n)
        cs.update({"n": n, "title": core.title_of(n), "chars": st["chars"], "index": idx, "check_ok": ok, "final": ok, "at": ops.now()})
        if did: cs.update(ops.track(n, t, f"f2_{n}"))
        paths += [core.ch_path(n), ops.ch_state_path(n)]
    with LOCK:
        if keep_new:
            wr(core.ch_path(n), t); ops.save_ch_state(n, cs)
        wr(st_path(n), json.dumps(st, ensure_ascii=False) + "\n")
        core.commit(f"datang fix1v2 第{n}章：{'通过' if ok else '未过'}｜{'、'.join(did) or '确定性清理'}"[:120], paths)
        core.summary(f"- fix1 第{n}章：{'通过' if ok else '未过（' + st['left'] + '）'}；{'、'.join(did) or '确定性清理'}；{st['chars']}字，指数{idx}")
    log(f"第{n}章 {'通过' if ok else '未过'}：{did}｜{st['left']}")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=int, default=320); ap.add_argument("--workers", type=int, default=4); a = ap.parse_args()
    core.LOG[0] = N("work/tmp/fix1.log")
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + a.minutes * 60)
    if core.stopped(): log("STOP，退出"); return
    if os.path.exists(N(f"{cfg.STATE}/fix1.done")): log("fix1 已完成"); return
    order = [19, 22, 38, 6, 7, 14, 21, 36] + [n for n in range(1, 41) if n not in (19, 22, 38, 6, 7, 14, 21, 36)]
    for _ in range(3):
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(lambda n: do_chapter(n, t0, a.minutes), order))
        if all(load(n).get("ok") or load(n).get("tries", 0) >= 3 for n in order): break
        if time.time() - t0 > a.minutes * 60 - 25 * 60: break
    sts = [load(n) for n in range(1, 41)]
    todo = [n for n, s in zip(range(1, 41), sts) if not s.get("ok") and s.get("tries", 0) < 3]
    with LOCK:
        aggregate.write_queue(); core.commit("datang 待重修队列更新（fix1）", ["work/review/待重修.txt"])
    if todo:
        log(f"fix1 未完成：{todo}"); core.summary(f"- fix1 本轮未完成的章：{todo}"); return
    bad = [n for n, s in zip(range(1, 41), sts) if not s.get("ok")]
    wr(f"{cfg.STATE}/fix1.done", ops.now() + f"\n通过 {40 - len(bad)} 章；进待修队列 {bad}\n")
    core.commit("datang fix1v2 完成：第1–40章复修", [f"{cfg.STATE}/fix1.done"])
    log("fix1 完成"); core.summary(f"- **fix1 完成**：通过 {40 - len(bad)} 章，待修 {bad}")

if __name__ == "__main__":
    try:
        main()
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用，交给下一轮：{e}"); core.summary(f"- fix1：模型不可用（{e}）")
