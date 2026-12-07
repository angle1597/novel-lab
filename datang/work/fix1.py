#!/usr/bin/env python3
"""第1–40章清理（fix1，2026-12-07 审计后）。在 datang/ 下运行：python3 work/fix1.py --minutes 300
脚本只做确定性的清理（章头、思考稿截断、称呼替换），凡是要动文字的改动全部交免费模型，结果过输出门才收：
 1. 第19章（整章英文思考稿）按细纲整章重写
 2. 第22章 老秦头改为重伤未死（只改相关段落）
 3. 叙述第一人称的章（引号外“我”>10）改回第三人称
 4. 现代/超自然物件（圆珠笔、鸿运婚庆、算盘、家人们、风油精、幺鸡牌、腻子粉、会析油的木牌…）换成唐代合理物件
 5. 不足 2800 字续写缺失场景；超 4300 压缩
每章完成后只提交本章文件和 work/state/fix1/NNN.json；40 章都完成（或试满 3 次放行）才写 work/state/fix1.done；卷一摘要由 aggregate.py 生成。"""
import argparse, os, re, sys, time, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops
from core import rd, wr, log, N

OBJ = re.compile("|".join(map(re.escape, ["圆珠笔", "铅笔", "鸿运", "婚庆", "算盘", "家人们", "风油精", "幺鸡", "麻将", "腻子", "打火机", "手表", "硬币", "塑料", "易拉罐", "二维码", "手机", "火炮", "火枪", "石见", "世袭罔替"])) + r"|析出|析油|渗出油|冒油|发光|变了字|自己动")
OBJ_RULE = """把段落里的现代物件或超自然细节换成唐代合理的东西，改动尽量小，语气和情节不变：
- 圆珠笔/铅笔 → 他自己削的炭条（后期可用毛笔）；“鸿运婚庆”字样、任何现代印刷品 → 删掉，账本就是他自己用麻纸订的册子，封皮包一块靛蓝粗布（兵们叫“蓝皮账本”）
- 算盘 → 算筹；风油精 → 薄荷膏或醋；幺鸡牌、麻将 → 唐代博戏樗蒲或双陆；腻子粉 → 石灰泥或桐油灰
- 口癖“家人们” → 删掉，换成唐代军中口语（如“弟兄们”）或直接删去该句
- 会析出油脂、发光、自己变字之类的超自然细节 → 换成真实可信的唐代生活小细节，一句带过
- 火炮、火枪、石见银山、世袭罔替等超时代说法 → 换成当时有的东西或删去"""

def st_path(n): return f"{cfg.STATE}/fix1/{n:03d}.json"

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

def para_fix(n, t, idxs, rule, tag):
    """逐段 JSON 修改：只改 idxs 里的段落。返回 (新文本, 改了几段)。"""
    paras = t.split("\n"); changed = 0
    for s in range(0, len(idxs), 12):
        chunk = idxs[s:s + 12]
        q = {str(i): paras[i] for i in chunk}
        p = f"""你在给历史网文{cfg.BOOK}第{n}章做小修。下面是若干段落（JSON，键是段号）。
{rule}
每段只改必须改的词句，长度变化不超过40字；不需要改的段原样返回。对白用全角引号“”，不用破折号，不加解释。
只输出同样键的一个 JSON 对象。
【本章上下文（只供理解，不要改）】\n{core.body_of(t)[:1500]}
【要处理的段落】\n{json.dumps(q, ensure_ascii=False)}"""
        o = core.ask_json(p, "fix", f"{tag}_{s}")
        if not isinstance(o, dict): log(f"第{n}章 逐段修改 JSON 失败（{tag}）"); continue
        for k, v in o.items():
            if not str(k).isdigit(): continue
            i = int(k)
            if i in chunk and isinstance(v, str) and v.strip() and v != paras[i] and abs(len(v) - len(paras[i])) <= 80 \
               and not core.ENGLISH.search(v) and not core.META.search(v):
                paras[i] = v.strip(); changed += 1
    return "\n".join(paras), changed

def bad_paras(t):
    paras = t.split("\n")
    return [i for i, x in enumerate(paras) if i > 0 and OBJ.search(x)]

def problems(n, t):
    out = []
    g, why = core.gate(t, n)
    if not g: out.append(why)
    c = core.count_chars(t)
    if not core.in_hard(c): out.append(f"字数{c}")
    if bad_paras(t): out.append("现代/超自然物件残留")
    if ops.narration_first_person(t) > 10: out.append("叙述第一人称")
    return out

def fix_one(n):
    tag = f"f1_{n}"
    t = deterministic(n, rd(core.ch_path(n)))
    title = core.title_of(n); ol = core.outline_of(n) or ""
    did = []
    # 1. 整章重写（第19章或正文已不可用）
    g, why = core.gate(t, n)
    if n == 19 or (not g and ("英文" in why or "元文字" in why)):
        for i in range(3):
            res = core.ask(f"""你是{cfg.BOOK}的主笔。第{n}章原稿是一份英文思考稿，作废。请严格按本章细纲重写第{n}章正文。
【剧情与设定修正清单】\n{ops.fixes()}
【设定集】\n{rd('novel/01-设定集.md')[:8000]}
【本章细纲】\n{ol}
【上一章结尾】\n{ops.prev_tail(n)}
【下一章开头（要接得上）】\n{core.body_of(rd(core.ch_path(n + 1)))[:1200]}
【文风样本】\n{core.body_of(rd(core.ch_path(1)))[:1500]}
【反AI味手册】\n{ops.rules()[:5000]}
{ops.HARD_RULES.replace('第一行写章头', f'第一行写“# 第{n}章 {title}”')}""", "draft", f"{tag}_rw{i}")
            t2, why = core.gate(res["text"], n, res["finish"])
            if t2: t = deterministic(n, t2); did.append("按细纲重写"); break
            log(f"第{n}章 重写稿被拦（{why}）")
        else:
            return t, did, "重写三次没过输出门"
    # 2. 第22章 老秦头不死
    if n == 22:
        ins = "本章原稿写老秦头死了。改为：老秦头身受重伤、昏迷不醒但没有死，被抬下去救治（后文第26章起他还活着出场）。删掉一切死亡、断气、收尸、下葬、祭奠、哭灵的描写，换成重伤、抢救、昏迷、军医接手的描写；与老秦头无关的内容一字不改。"
        t2 = ops.edit_full(n, t, title, ins, f"{tag}_qin", ol, min_ratio=0.9)
        if t2: t = deterministic(n, t2); did.append("老秦头改重伤未死")
        else:
            idx = [i for i, x in enumerate(t.split("\n")) if i > 0 and "老秦" in x]
            t, c = para_fix(n, t, idx, ins, f"{tag}_qin")
            if c: did.append(f"老秦头改重伤{c}段")
            else: return t, did, "老秦头修改未成功"
    # 3. 第一人称 → 第三人称
    if ops.narration_first_person(t) > 10:
        t2 = ops.edit_full(n, t, title, "本章叙述混成了第一人称“我”。把所有叙述（引号外）里指陆兴汉的“我/我的/我们（指他自己时）”改回第三人称“陆兴汉/他/他的”，视角跟着陆兴汉；对白引号里的“我”不改；其他内容一字不动。", f"{tag}_pov", ol, min_ratio=0.9)
        if t2 and ops.narration_first_person(t2) <= 10: t = deterministic(n, t2); did.append("第一人称改第三人称")
        else: log(f"第{n}章 人称修改未通过")
    # 4. 现代/超自然物件
    for r in range(2):
        idx = bad_paras(t)
        if not idx: break
        t, c = para_fix(n, t, idx, OBJ_RULE, f"{tag}_obj{r}")
        if c: did.append(f"物件替换{c}段")
    # 5. 字数
    c = core.count_chars(t)
    if c < cfg.HARD[0]:
        t = deterministic(n, ops.extend(n, t, title, ol, tag, rounds=3)); did.append(f"续写缺失场景{c}→{core.count_chars(t)}")
    if core.count_chars(t) > cfg.HARD[1]:
        t = deterministic(n, ops.compress(n, t, title, tag, rounds=3)); did.append(f"压缩{c}→{core.count_chars(t)}")
    left = problems(n, t)
    return t, did, "；".join(left)

import threading
from concurrent.futures import ThreadPoolExecutor
LOCK = threading.Lock()

def do_chapter(n, t0, minutes):
    st = json.loads(rd(st_path(n)) or "{}")
    if st.get("ok") or st.get("tries", 0) >= 3: return
    if time.time() - t0 > minutes * 60 - 25 * 60 or core.stopped(): return
    log(f"===== fix1 第{n}章")
    t, did, left = fix_one(n)
    ok = not left
    st = {"n": n, "ok": ok, "did": did, "left": left, "chars": core.count_chars(t), "tries": st.get("tries", 0) + 1, "at": ops.now()}
    cs = ops.ch_state(n)
    cs.update({"n": n, "title": core.title_of(n), "chars": st["chars"], "at": ops.now()})
    if ok or not cs.get("summary"): cs.update(ops.track(n, t, f"f1_{n}"))
    with LOCK:   # 写文件 + 提交在同一把锁里，别的线程不会在 rebase 时改到已跟踪文件
        wr(core.ch_path(n), t); ops.save_ch_state(n, cs)
        wr(st_path(n), json.dumps(st, ensure_ascii=False) + "\n")
        core.commit(f"datang fix1 第{n}章：{'、'.join(did) or '确定性清理'}{'' if ok else '（未完：' + left[:30] + '）'}",
                    [core.ch_path(n), st_path(n), ops.ch_state_path(n)])
        core.summary(f"- fix1 第{n}章：{'完成' if ok else '未完（' + left + '）'}；{'、'.join(did) or '确定性清理'}；{st['chars']}字")
    log(f"第{n}章 {'完成' if ok else '未完'}：{did}｜{left}")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=int, default=300); ap.add_argument("--workers", type=int, default=4); a = ap.parse_args()
    core.LOG[0] = N("work/tmp/fix1.log")   # 多线程期间日志不进仓库（rebase 安全），Step Summary 里有逐章结果
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + a.minutes * 60)
    if core.stopped(): log("STOP，退出"); return
    if os.path.exists(N(f"{cfg.STATE}/fix1.done")): log("fix1 已完成"); return
    order = [19, 22] + [n for n in range(1, 41) if n not in (19, 22)]
    for _ in range(3):   # 没过的章同一轮里再试（每章最多 3 次）
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(lambda n: do_chapter(n, t0, a.minutes), order))
        if all(json.loads(rd(st_path(n)) or "{}").get("ok") or json.loads(rd(st_path(n)) or "{}").get("tries", 0) >= 3 for n in order): break
        if time.time() - t0 > a.minutes * 60 - 25 * 60: break
    sts = [json.loads(rd(st_path(n)) or "{}") for n in range(1, 41)]
    bad = [s.get("n") for s in sts if not s.get("ok") and s.get("tries", 0) < 3]
    warn = [f"第{s.get('n')}章（{s.get('left')}）" for s in sts if s and not s.get("ok") and s.get("tries", 0) >= 3]
    if warn: log("fix1 试满 3 次仍有残留、按现状放行：" + "；".join(warn)); core.summary("- fix1 放行但有残留：" + "；".join(warn))
    if bad:
        log(f"fix1 未全部完成：{bad}"); core.summary(f"- fix1 未完成的章：{bad}"); return
    wr(f"{cfg.STATE}/fix1.done", ops.now() + "\n")
    core.commit("datang fix1 完成：第1–40章清理", [f"{cfg.STATE}/fix1.done"])
    log("fix1 完成"); core.summary("- **fix1 完成**")

if __name__ == "__main__":
    try:
        main()
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用，交给下一轮：{e}"); core.summary(f"- fix1：模型不可用（{e}）")
