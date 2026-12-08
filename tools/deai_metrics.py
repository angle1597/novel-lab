#!/usr/bin/env python3
"""人味体检（2026-12-08）：按实测有人机差异的特征给章节打“人味分”（0–100，越高越像好作者），列出命中原句和改法。
只报警、不改字；结果进修稿队列（tools/deai_enqueue.py），不当收稿硬门槛。

特征来源（只借鉴公开的研究结论，规则和正则是本仓库自己写的）：
- lieflat-less-ai-tone（larashero3-dotcom，CC BY-NC 4.0，只引用其 RESEARCH.md 的实测结论，不拷代码）：
  两轮对照（第二轮 270 对同题同事实配对）后仍成立的特征——翻案腔“不是…而是”、顿号密集并列、相邻句同构、
  提示语/结论冒号、拟人喻体、句长方差偏低、衔接过度顺滑；被推翻的（句长均匀度第一轮假象、单字虚词）不收。
- sepia（Nanako0129，MIT）narrative-pass / languages/zh.md：StoryScope 等论文——AI 小说情绪多靠身体感觉写（81% vs 人 38%）、
  嗅觉意象偏多（82% vs 57%）、环境映照心境、叙述者点破主题；HC3 中文语料——AI 连词密度约 3 倍、语气词约 1/5、句长标准差更小；
  机器引语比人长 3–6 倍。
- human-writing（KKKKhazix，MIT）fiction.md：对白在做事（试探、遮掩、推开），动作已写出情绪就别再翻译一次。
原则：通顺第一。人味分只用来排修稿优先级，修稿不许为了分数加错别字、病句、乱插口语。
用法：python3 tools/deai_metrics.py <章节.md> [...] [--json]"""
import json, re, statistics, sys

QUOTE = re.compile(r"“[^”\n]*”")
SENT_SPLIT = re.compile(r"(?<=[。！？!?…])")

def body_of(text):
    t = text.replace("\ufeff", "")
    return t.split("\n", 1)[1] if t.lstrip().startswith("#") and "\n" in t else t

def paras(text):
    return [p.strip() for p in body_of(text).split("\n") if p.strip()]

def han(s):
    return len(re.findall(r"[\u4e00-\u9fff]", s))

def sents(s):
    return [x.strip() for x in SENT_SPLIT.split(s) if han(x) >= 4]

def narr(p):
    return QUOTE.sub("", p)

# ---------------- 特征表：名字、正则、作用范围（narr=引号外 / all=全文 / dlg=引号内）、每千字阈值、权重、改法 ----------------
BODY_EMO = (r"心跳(?:加速|漏了一拍|如擂鼓|快得|猛地|骤停)|心脏(?:猛|狠狠|一缩|一紧|剧烈)|心头一(?:紧|沉|跳|颤)|心里咯噔|喉咙(?:发紧|发干|一紧|发涩|滚动)|喉结(?:滚动|上下|动了动)"
            r"|(?:后背|脊背|背脊)(?:发凉|一凉|发麻|一僵|窜起)|手心(?:冒汗|全是汗|出汗|发凉|湿)|掌心(?:冒汗|全是汗|沁出|发凉)|头皮(?:发麻|一麻|一炸)|呼吸(?:一滞|一窒|停滞|急促|都停了|猛地)"
            r"|胸口(?:发闷|一闷|发紧|一紧|堵)|指节(?:泛白|发白)|浑身(?:一僵|发冷|一颤|一激灵)|瞳孔(?:骤缩|一缩|猛缩|猛地)|胃里(?:一阵|翻)|鸡皮疙瘩|寒意(?:从|顺着|爬|窜)|冷汗(?:顺着|涔涔|直冒|浸透|下来)")
FEATURES = [
    # name, regex, scope, per_k threshold, weight, how
    ("翻案腔", r"不是[^。！？\n“”]{1,18}?[，,]\s*(?:而是|是|就是)", "all", 0.30, 6,
     "直接写后半句的事实；要否定就让人物用动作或一句短话否定，不先立靶子再推翻"),
    ("身体化情绪", BODY_EMO, "narr", 1.2, 4,
     "同一章身体反应只留最要紧的一两处；其余改成人物接下来做了什么、说了什么、看错了什么"),
    ("X地说", r"[\u4e00-\u9fff]{1,2}地(?:说|道|开口|问|应|回答|笑道)", "narr", 0.8, 3,
     "删掉“冷冷地/淡淡地”，让台词本身或前后一个动作带出语气"),
    ("连词堆叠", r"然而|此外|因此|与此同时|并且|不仅如此|更重要的是|换言之|总而言之|由此可见", "narr", 1.0, 3,
     "删掉连词，靠前后句的事实接上；小说叙述很少需要“因此/此外”"),
    ("顿号罗列", r"[^。！？\n]*?、[^。！？\n、]{1,12}、[^。！？\n、]{1,12}、[^。！？\n]*", "narr", 0.6, 2,
     "四项以上的罗列拆开，挑一两样写具体，其余省掉"),
    ("提示语冒号", r"[^。！？\n“”「」]{0,10}(?:画面|决定|念头|想法|结论|答案|道理|真相|事实|原因|办法|发现|明白了|意识到|只有一个|很简单|很清楚|很明显|关键)[^。！？\n“”「」]{0,4}：(?![“「])", "all", 0.3, 2,
     "叙述里不用“提示语+冒号”摆结论，把冒号后的内容直接写成句子"),
    ("拟人喻体", r"(?:像|仿佛|如同|宛如|好似)[^。，！？\n]{0,10}(?:在|正在)?(?:呼吸|低语|叹息|哭泣|咆哮|嘲笑|注视|吞噬|舔舐|狞笑|哀嚎|诉说)", "narr", 0.4, 3,
     "比喻要来自人物当场真能看见的东西；拟人化的大喻体（夜色吞噬、风在低语）删掉或换成实景"),
    ("嗅觉堆砌", r"[\u4e00-\u9fff]{1,4}(?:的)?(?:气味|味道|味儿)|腥(?:味|气)|霉味|焦糊味|铁锈味|血腥(?:味|气)", "narr", 2.0, 1,
     "气味一场戏最多一处，留给真正有用的（能认出东西、能引出动作）"),
    ("空转动词", r"(?:进行|加以|予以|做出|作出)(?:了)?[\u4e00-\u9fff]{2}", "all", 0.4, 2,
     "“进行检查”→“查”，动词单用"),
    ("情绪贴签", r"(?:一股|一阵)(?:莫名的|难以言说的|说不出的)?[\u4e00-\u9fff]{1,4}(?:涌上心头|袭来|爬上心头|涌了上来)|五味杂陈|百感交集|心中(?:暗想|暗道|一动)", "narr", 0.5, 3,
     "不贴情绪标签，写他这时手上在干什么、嘴上说了什么"),
    ("主题点破", r"这(?:意味着|说明|就是|才是)|(?:他|她)(?:终于)?(?:明白|懂得|意识到)了?[^。！？\n]{0,12}(?:真正|道理|意义)|从这一刻起|再也不是|或许这就是", "narr", 0.4, 4,
     "删掉叙述者替读者总结的句子，场面已经说明了就停"),
]

def _rate(n, chars):
    return n / chars * 1000 if chars else 0

def sent_stats(ss):
    L = [han(s) for s in ss]
    if len(L) < 8: return 0.0, 0
    mu = statistics.mean(L); sd = statistics.pstdev(L)
    run = best = 0
    for a, b in zip(L, L[1:]):
        run = run + 1 if a and abs(a - b) <= max(3, 0.15 * a) else 0
        best = max(best, run)
    return (sd / mu if mu else 0.0), best + 1

def same_open_runs(ss, k=3):
    """相邻句同构：连续 k 句叙述以同样两个字开头、长度相近（如“他抬起…。他看着…。他走到…。”）。"""
    out = []; i = 0
    while i + k <= len(ss):
        grp = ss[i:i + k]; heads = {re.sub(r"[“”，、\s]", "", s)[:2] for s in grp}
        Ls = [han(s) for s in grp]
        if len(heads) == 1 and max(Ls) <= 2 * min(Ls):
            out.append("".join(grp)[:80]); i += k
        else: i += 1
    return out

def analyze(text):
    ps = paras(text)
    all_t = "\n".join(ps); nar_t = "\n".join(narr(p) for p in ps)
    dlg = QUOTE.findall(all_t)
    chars = han(all_t)
    feats = []; hits = []
    for name, rx, scope, th, w, how in FEATURES:
        src = nar_t if scope == "narr" else all_t
        ms = [m.group(0) for m in re.finditer(rx, src)]
        if name == "顿号罗列": ms = [m for m in ms if m.count("、") >= 3]
        r = _rate(len(ms), chars)
        excess = max(0.0, r - th) / th if th else 0
        pen = min(w * 2.5, w * excess) if ms and r > th else 0
        feats.append({"name": name, "n": len(ms), "per_k": round(r, 2), "th": th, "penalty": round(pen, 1)})
        if pen:
            ex = []
            for m in ms[:6]:
                for p in ps:
                    if m in p or m in narr(p):
                        s = next((s for s in sents(p) if m in s), p)
                        ex.append(s[:90]); break
            hits.append({"name": name, "n": len(ms), "examples": ex, "how": how})
    ns = [s for p in ps for s in sents(narr(p))]
    cv, run = sent_stats(ns)
    pen = 0
    if cv and cv < 0.42: pen += min(8, (0.42 - cv) * 40)
    if run >= 5: pen += min(6, (run - 4) * 2)
    feats.append({"name": "句长节拍", "cv": round(cv, 2), "flat_run": run, "penalty": round(pen, 1)})
    if pen: hits.append({"name": "句长节拍", "n": run, "examples": [f"叙述句长变异系数{cv:.2f}，最长一串{run}句长度几乎一样"],
                         "how": "同一段里长短句交错：挑一句并成长句带出因果，挑一句压成三五字的短句；别每句都十几二十字"})
    so = same_open_runs(ns)
    r = _rate(len(so), chars); pen = min(6, max(0, r - 0.3) * 6) if so else 0
    feats.append({"name": "相邻句同构", "n": len(so), "per_k": round(r, 2), "penalty": round(pen, 1)})
    if pen: hits.append({"name": "相邻句同构", "n": len(so), "examples": so[:4], "how": "连着三句同一个开头（他…他…他…）的，换主语、换成从句，或把其中一句并进上一句"})
    # 对白：引语过长（汇报腔/念设定）、语气词太少（对白书面化）
    dl = [han(q) for q in dlg]
    long_share = sum(1 for x in dl if x >= 60) / len(dl) if dl else 0
    tone = sum(len(re.findall(r"[啊吧呢嘛呀啦么哎嗯喂哟咧呗]", q)) for q in dlg)
    tone_r = tone / len(dlg) if dlg else 0
    pen = 0
    if long_share > 0.18: pen += min(8, (long_share - 0.18) * 40)
    if dlg and len(dlg) >= 10 and tone_r < 0.06: pen += 2
    feats.append({"name": "对白", "quotes": len(dlg), "long_share": round(long_share, 2), "tone_per_quote": round(tone_r, 2), "penalty": round(pen, 1)})
    if pen:
        longs = [q[:70] for q in dlg if han(q) >= 60][:3]
        hits.append({"name": "对白汇报腔", "n": sum(1 for x in dl if x >= 60), "examples": longs or [f"语气词每句{tone_r:.2f}"],
                     "how": "长段台词拆成你来我往，让对方插话、打断、答非所问；人物不替作者念设定和总结，口气按身份（兵卒、官员、老人）区分"})
    # 章末：叙述者总结、升华、环境映心
    tail = "".join(narr(p) for p in ps[-3:])
    t_hit = re.findall(r"命运|注定|这一刻|(?:他|她)(?:终于)?(?:明白|知道|意识到)|一切都|新的开始|才刚刚开始|风暴|暗流涌动|远方|夜色(?:中|里)?(?:更)?深", tail)
    pen = min(6, 3 * len(set(t_hit)))
    feats.append({"name": "章末收束", "n": len(t_hit), "penalty": round(pen, 1)})
    if pen: hits.append({"name": "章末升华", "n": len(t_hit), "examples": [ps[-1][:90]] if ps else [],
                         "how": "章末停在一个具体动作、一句台词或一个刚冒出来的新情况上，比“完整”早一拍收；不写远眺、命运、暗流"})
    score = max(0, round(100 - sum(f["penalty"] for f in feats)))
    return {"score": score, "chars": chars, "features": feats, "hits": hits}

def brief(res, limit=1400):
    """给修稿模型的问题单（逐条：特征、原句、改法）。"""
    L = []
    for h in sorted(res["hits"], key=lambda x: -x["n"]):
        ex = "；".join("“" + re.sub(r"[“”]", "", e) + "”" for e in h["examples"][:3])
        L.append(f"【{h['name']}×{h['n']}】{ex} → {h['how']}")
    s = "\n".join(L)
    return s[:limit]

if __name__ == "__main__":
    fs = [a for a in sys.argv[1:] if not a.startswith("--")]
    for f in fs:
        r = analyze(open(f, encoding="utf-8").read())
        if "--json" in sys.argv: print(json.dumps({"file": f, **r}, ensure_ascii=False)); continue
        print(f"== {f} 人味分 {r['score']}（汉字{r['chars']}）")
        for h in r["hits"]: print(f"  [{h['name']}×{h['n']}] {' | '.join(h['examples'][:2])}")
