#!/usr/bin/env python3
"""全书复核（免费模型）。在 datang/ 下运行：python3 work/review.py --vol K [--minutes 300]
每章：本地硬检（字数、重复段、半角引号、破折号、现代蔑称/系统词）
     → 免费模型审稿（对照细纲、上一章结尾、下一章细纲、卷上下文卡），输出 JSON 问题单
     → 需要修的：按问题单重写本章（保剧情），体检，择优收下
状态 work/review/volK.json（可续跑），报告 work/review/volK.md。
"""
import argparse, json, os, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A

BAD = ["棒子", "鬼子", "小日本", "倭奴", "系统面板", "叮！", "宿主", "积分", "经验值"]

MODERN = ["二维码", "易拉罐", "2003", "硬币", "麻将", "安全帽", "风油精", "塑料袋", "打火机", "手机", "彩票", "机械人", "齿轮", "六脚虫", "无面", "女声播报", "广播"]

def redo_list():
    """work/review/待重修.txt：每行“章号<TAB>问题”。列在这里的章节即使复核过也再审再修一次。"""
    d = {}
    p = A.N("work/review/待重修.txt")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            m = re.match(r"\s*(\d+)\s*[\t:：]?\s*(.*)", line)
            if m: d.setdefault(m[1], []).append(m[2].strip() or "剧情梳理指出的严重问题，按细纲重写")
    return d

def body(t):
    return t.split("\n", 1)[-1]

def dup_ratio(t):
    ps = [p.strip() for p in body(t).split("\n") if len(p.strip()) >= 12]
    if not ps: return 0.0
    seen, d = set(), 0
    for p in ps:
        if p in seen: d += 1
        seen.add(p)
    # 半章级复制：后半与前半高度重合
    return d / len(ps)

def local_issues(path):
    t = open(path, encoding="utf-8").read(); c = A.count_chars(path); out = []
    if c < 2800: out.append(f"字数不足：{c}字，需补到3300以上（扩写关键场景，不灌水）")
    if c > 4300: out.append(f"字数过多：{c}字，多半有重复或拖沓，压到3300–3600")
    r = dup_ratio(t)
    if r > 0.05: out.append(f"重复段落占比{r:.0%}，删除重复内容")
    if re.search(r'"[^"\n]{1,80}"', body(t)): out.append("有半角引号，对白改用全角“”")
    dash = len(re.findall(r"——", body(t)))
    if dash > 3: out.append(f"破折号{dash}处，旁白不用破折号")
    meta = len(re.findall(r"细纲|爽点|钩子|扩写|分场|目标情绪|配角自主|\*\*|^\s*[\*\-]\s|^\s*\d+\.\s", body(t), re.M))
    if meta >= 2: out.append(f"正文里混入了写作提纲或思考文字（{meta}处，如“细纲/爽点/扩写/列表符号”），全部删掉，只留小说正文")
    modern = [w for w in MODERN if w in body(t)]
    if modern: out.append("出现现代物品或超自然元素：" + "、".join(modern) + "；换成真实的唐代生活细节（主角的蓝皮账本和半截鸿运婚庆笔可保留）")
    hits = [w for w in BAD if w in t]
    if hits: out.append("出现禁用词：" + "、".join(hits))
    return c, out

def parse_json(s):
    # 免费模型常在 JSON 前后带思考文字或多个对象：逐个 { 位置 raw_decode，取第一个带 score 的
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        frag = s[m.start():]
        for f in (frag, re.sub(r",\s*([}\]])", r"\1", frag)):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict) and "score" in o: return o
            except Exception: pass
    return None

def audit(n, path):
    text = open(path, encoding="utf-8").read()
    prev = A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:] or "（无）"
    p = f"""你是番茄男频历史文{A.BOOK}的责任编辑，严格审第{n}章。只输出一个 JSON，不要别的。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【下一章细纲】\n{A.outline_of(n+1) or '（无）'}
【卷上下文卡（事实来源）】\n{A.rd(A.T('context-card.md'))[:3000]}
【上一章结尾】\n{prev}
【红线】只用古称、首次括注今地；敌人是权臣不是民族；不屠城；不写后宫；无系统面板；无现代蔑称；不出现火枪等超时代火器；对白口语化唐代军中话，不现代不文言。
【本章正文】\n{text}
检查：1偏离细纲或漏掉关键事件 2与上一章/上下文卡矛盾（人名、官职、地点、时间、谁死谁活） 3违反红线 4情节重复、原地打转、注水 5人物降智或OOC 6明显AI腔（总结升华、排比空话、仿佛/不禁/一丝之类） 7章末没有钩子。
JSON格式：{{"score":1到10的整数,"verdict":"ok或fix","issues":[{{"type":"上面编号对应的类别","desc":"具体问题，指出原句或段落位置","how":"怎么改"}}]}}
score≥8且无1/2/3类问题时 verdict=ok。"""
    out = A.gemini(p, f"rv{n}_track")   # track 角色：Gemma 优先，额度最宽
    r = parse_json(out)
    if r is None:   # 解析失败重试一次
        out = A.gemini(p + "\n再次强调：第一个字符必须是 {，只输出 JSON。", f"rv{n}_track")
        r = parse_json(out)
    return r or {"score": 0, "verdict": "fix", "issues": [{"type": "解析失败", "desc": out[:200], "how": ""}]}

def repair(n, path, issues, chars):
    text = open(path, encoding="utf-8").read()
    title = (re.match(r"#\s*第\d+章\s*(.*)", text) or [None, ""])[1].strip()
    p = f"""下面是{A.BOOK}第{n}章和编辑问题单。按问题单修改，输出修改后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明。
剧情走向、人物、章末钩子按细纲保留；与上一章衔接；删除重复段落；正文3300–3600字（当前约{chars}字）。{'字数不够：在关键交锋、对白往来、具体物件与动作处扩写成完整场景，不灌水不总结。' if chars < 3000 else ''}
对话用全角“”；旁白不用破折号；不写仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、不是A而是B。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【上一章结尾】\n{A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:]}
【卷上下文卡】\n{A.rd(A.T('context-card.md'))[:2500]}
【反AI味要点】\n{A.rules()[:2000]}
【问题单】\n{json.dumps(issues, ensure_ascii=False, indent=1)}
【原稿】\n{text}"""
    new = A.gemini(p, f"rv{n}_fix").strip() + "\n"
    if not re.match(r"#\s*第", new): new = f"# 第{n}章 {title}\n" + new
    tmp = A.N(f"work/drafts/rv第{n:03d}章.md"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
    open(tmp, "w", encoding="utf-8").write(new)
    c2, li2 = local_issues(tmp)
    ok, idx, _ = A.check(tmp)
    # 择优：新稿字数合规且本地问题不多于原稿才替换
    _, li1 = local_issues(path)
    if 2800 <= c2 <= 4500 and len(li2) <= len(li1):
        os.replace(tmp, path); return True, c2, idx
    return False, c2, idx

REDO = {}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=300)
    a = ap.parse_args(); A.VOL = a.vol; A.LOG = A.N(f"work/review/review.vol{a.vol}.log")
    os.makedirs(A.N("work/review"), exist_ok=True)
    sp = A.N(f"work/review/vol{a.vol}.json")
    st = json.load(open(sp)) if os.path.exists(sp) else {}
    lo, hi = A.VOLS[a.vol - 1]; t0 = time.time()
    global REDO; REDO = redo_list()
    for n in range(lo, hi + 1):
        if time.time() - t0 > a.minutes * 60: A.log("到时间"); break
        if os.path.exists(A.N("STOP")): break
        path = A.N(f"novel/chapters/第{n:03d}章.md")
        if not os.path.exists(path): continue
        old = st.get(str(n))
        redo = REDO.get(str(n)) if not (old or {}).get("redo_done") else None
        if old is not None and not redo and (old.get("score") or old.get("retried")): continue
        if old is not None and not redo and not old.get("score"): redo = []   # 上次审稿解析失败，重审一次
        A.unstick()
        chars, li = local_issues(path)
        rv = audit(n, path)
        issues = [{"type": "硬检", "desc": x, "how": ""} for x in li] + [{"type": "重修", "desc": x, "how": "按本章细纲重写这部分"} for x in (redo or [])] + list(rv.get("issues") or [])
        need = bool(li) or bool(redo) or rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8
        rec = {"score": rv.get("score"), "chars_before": chars, "issues": issues, "fixed": False}
        if redo is not None: rec.update(redo_done=True, retried=True)
        if need:
            fixed, c2, idx = repair(n, path, issues, chars)
            rec.update(fixed=fixed, chars_after=c2, index_after=idx)
        st[str(n)] = rec
        json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
        line = f"第{n}章 评分{rec['score']} 字数{chars}{'→'+str(rec.get('chars_after')) if need else ''} {'已修' if rec['fixed'] else ('修稿未采用' if need else '通过')}；" + "；".join(i.get("desc", "")[:40] for i in issues[:4])
        open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line)
        subprocess.run(["bash", "-c", f'git add -A && git commit -qm "datang 复核第{n}章" ; for i in 1 2 3 4 5 6; do (git pull -q --rebase -X theirs || {{ git rebase --abort; false; }}) && git push -q && break; sleep $((RANDOM%20+5)); done || true'], cwd=A.ROOT)

if __name__ == "__main__":
    main()
