#!/usr/bin/env python3
"""全书复核（免费模型，2026-12-07 重做）。在 datang/ 下运行：python3 work/review.py --vol K [--minutes 300]
每章：本地硬检（字数取 cfg.HARD/TARGET、重复段、半角引号、破折号、禁用词、元文字）→ 模型审稿（细纲、上一章结尾、事实账本）
→ 需要修的按问题单整章修改（过输出门、在硬区间、本地问题不增加才收）。
状态 work/state/review/volK.json（可续跑），报告 work/state/review/volK.md。只提交本卷章节与这两个文件和本卷日志。"""
import argparse, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops, facts as F
from core import rd, wr, log, N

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
    dash = b.count("——")
    if dash > 3: out.append(f"破折号{dash}处，旁白不用破折号")
    g, why = core.gate(t, int(re.search(r"第(\d+)章", t).group(1)) if re.search(r"第(\d+)章", t) else 0)
    if not g: out.append("输出门不过：" + why)
    return c, out

def audit(n, text):
    p = f"""你是番茄男频历史文{cfg.BOOK}的责任编辑，严格审第{n}章。只输出一个 JSON。
【本章细纲】\n{core.outline_of(n) or '（缺）'}
【下一章细纲】\n{core.outline_of(n+1) or '（无）'}
【事实账本（截至本章前）】\n{F.view(n)[:5000]}
【上一章结尾】\n{ops.prev_tail(n, 1200)}
【修正清单】\n{ops.fixes()[:3500]}
【本章正文】\n{text}
检查：1偏离细纲或漏关键事件 2与上一章/事实账本矛盾（人名、官职、地点、时间、谁死谁活、一次性事件重复） 3违反修正清单或红线 4情节重复、原地打转、注水 5人物降智或OOC 6明显AI腔 7章末没有钩子。
JSON：{{"score":1到10的整数,"verdict":"ok或fix","issues":[{{"type":"类别编号","desc":"具体问题，指出原句","how":"怎么改"}}]}}。score≥8且无1/2/3类问题时 verdict=ok。"""
    return core.ask_json(p, "track", f"rv{n}", need=["score"])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=300)
    a = ap.parse_args(); k = a.vol
    core.LOG[0] = N(f"work/logs/review.vol{k}.log")
    t0 = time.time(); os.environ["DATANG_DEADLINE"] = str(t0 + a.minutes * 60)
    sp, rp = f"{cfg.STATE}/review/vol{k}.json", f"{cfg.STATE}/review/vol{k}.md"
    st = json.loads(rd(sp) or "{}")
    lo, hi = cfg.VOLS[k - 1]
    for n in range(lo, hi + 1):
        if time.time() - t0 > a.minutes * 60 - 20 * 60 or core.stopped(): log("到时间或 STOP"); break
        if not core.have(n) or str(n) in st: continue
        text = rd(core.ch_path(n)); chars, li = local_issues(text)
        rv = audit(n, text)
        if rv is None: log(f"第{n}章 审稿 JSON 失败，下轮再审"); continue
        issues = [{"type": "硬检", "desc": x, "how": ""} for x in li] + [x for x in (rv.get("issues") or []) if isinstance(x, dict)]
        need = bool(li) or rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8
        rec = {"score": rv.get("score"), "chars_before": chars, "issues": issues, "fixed": False, "at": ops.now()}
        if need:
            t2 = ops.edit_full(n, text, core.title_of(n), "按问题单修改：\n" + json.dumps(issues, ensure_ascii=False, indent=1)[:5000], f"rv{n}", core.outline_of(n) or "")
            if t2:
                if core.count_chars(t2) < cfg.TARGET[0]: t2 = ops.extend(n, t2, core.title_of(n), core.outline_of(n), f"rv{n}")
                if core.count_chars(t2) > cfg.TARGET[1]: t2 = ops.compress(n, t2, core.title_of(n), f"rv{n}")
                c2, li2 = local_issues(t2)
                if core.in_hard(c2) and len(li2) <= len(li):
                    wr(core.ch_path(n), t2); rec.update(fixed=True, chars_after=c2)
        st[str(n)] = rec
        wr(sp, json.dumps(st, ensure_ascii=False, indent=1) + "\n")
        line = f"第{n}章 评分{rec['score']} 字数{chars}{'→' + str(rec.get('chars_after')) if rec.get('fixed') else ''} {'已修' if rec['fixed'] else ('修稿未采用' if need else '通过')}；" + "；".join(str(i.get('desc', ''))[:40] for i in issues[:4])
        open(N(rp), "a", encoding="utf-8").write(line + "\n"); log(line)
        core.commit(f"datang 复核第{n}章", [core.ch_path(n), sp, rp, f"work/logs/review.vol{k}.log"])

if __name__ == "__main__":
    try:
        main()
    except core.llm.LLMUnavailable as e:
        log(f"模型不可用：{e}"); core.summary(f"- 复核：模型不可用（{e}）")
