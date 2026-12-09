#!/usr/bin/env python3
"""【wuye 版，从 datang/work/review.py 复制改造】全书复核（免费模型）。在 wuye/ 下运行：python3 work/review.py --vol K [--minutes 300]
每章：本地硬检（字数、重复段、半角引号、破折号、现代蔑称/系统词）
     → 免费模型审稿（对照细纲、上一章结尾、下一章细纲、卷上下文卡），输出 JSON 问题单
     → 需要修的：按问题单重写本章（保剧情），体检，择优收下
状态 work/review/volK.json（可续跑），报告 work/review/volK.md。
"""
import argparse, json, os, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
import qc
import queue_status as QS
sys.path.insert(0, os.path.join(os.path.dirname(A.ROOT), "tools")); import deai_enqueue as DE   # 2026-12-08 去味通顺：改稿总则 + 收稿前通顺不许变差

BAD = A.CFG.get("bad_words", [])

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
    if c < A.CHARD: out.append(f"字数不足：{c}字，需补到{A.CMIN}以上（扩写关键场景，不灌水）")
    if c > A.CHMAX: out.append(f"字数过多：{c}字，多半有重复或拖沓，压到{A.CHARS}")
    r = dup_ratio(t)
    if r > 0.05: out.append(f"重复段落占比{r:.0%}，删除重复内容")
    if re.search(r'"[^"\n]{1,80}"', body(t)): out.append("有半角引号，对白改用全角“”")
    dash = len(re.findall(r"——", body(t)))
    if dash > 3: out.append(f"破折号{dash}处，旁白不用破折号")
    hits = [w for w in BAD if w in t]
    if hits: out.append("出现禁用词：" + "、".join(hits))
    n = int(re.search(r"(\d+)", os.path.basename(path)).group(1))
    out += qc.issues(t, n)
    return c, out

def gates(path):
    """正文收稿门槛（与写作流水线一致，不放宽）：去味≥85、禁用词0、字数硬区间、qc 四项。返回未过项列表。"""
    ok, idx, rep = A.check(path); c, li = local_issues(path)
    banned = [l for l in rep.splitlines() if "禁用词" in l]
    acc = A.CFG.get("accept_min_index", 85)
    return [x for x in [f"去味{idx}<{acc}" if idx < acc else "", f"禁用词{len(banned)}处" if banned else "",
                        f"字数{c}" if not (A.CHARD <= c <= A.CHMAX) else ""] if x] + li, idx, c

def parse_json(s):
    m = re.search(r"\{.*\}", s, re.S)
    if not m: return None
    try: return json.loads(m.group(0))
    except Exception:
        try: return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception: return None

LIGHT = ("禁用词", "出现禁用词", "章末套路钩子")   # 2026-12-08 体检：只差这些的稿，先做逐句轻修（一次模型调用），不整章重写

def _banned():
    import ast
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_scan.py"), encoding="utf-8").read()
    return ast.literal_eval(re.search(r"banned = (\[.*?\])", src, re.S).group(1))

def light_only(g):
    return bool(g) and all(x.startswith(LIGHT) for x in g)

def light_fix(n, path, g):
    """逐句轻修：含禁用词的句子逐条改写（意思不变、去掉禁用词），章末套路钩子只改最后一段。新稿过的门槛项变少且不新增才替换。"""
    text = open(path, encoding="utf-8").read(); head, body_ = (text.split("\n", 1) + [""])[:2]
    words = [w for w in _banned() if w in body_]
    sents = []
    for m in re.finditer(r"[^。！？\n]+[。！？]+[”’]?", body_):
        x = m.group(0).strip()
        if any(w in x for w in words) and x not in sents: sents.append(x)
    ps = [x for x in body_.split("\n") if x.strip()]
    end = any(x.startswith("章末套路钩子") for x in g) and ps
    if not sents and not end: return False
    items = {str(i + 1): x for i, x in enumerate(sents[:40])}
    if end: items["END"] = ps[-1].strip()
    p = f"""下面是本书第{n}章里有问题的句子，逐条改写，只输出一个 JSON 对象（键与原来一致，值是改好的句子）。
规则：意思、信息、人物口吻、对白内容都不变，长度相近；不得出现这些词：{'、'.join(_banned())}；也不写猛地、仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、这一刻、不是A而是B。
“瞬间”换成具体的快慢动作或干脆删掉（如“灯瞬间灭了”→“灯灭了”）。
END 是章末最后一段：去掉套路悬念句（这只是开始、一场风暴、即将到来、迫在眉睫、命运之类），改成落在具体规则/事件的未完成动作或刚出现的新信息上，不总结不升华，字数相近。
【前文结尾供参考】{body_[-600:]}
【待改句子】
{json.dumps(items, ensure_ascii=False, indent=1)}"""
    out = A.llm(p, f"rv{n}_fix_light")
    o = parse_json(out or "")
    if not isinstance(o, dict): A.log(f"第{n}章 轻修 JSON 解析失败"); return False
    new = body_
    for k_, old in items.items():
        v = str(o.get(k_) or "").strip()
        if not v or any(w in v for w in _banned()): continue
        if k_ == "END":
            i = new.rfind(old)
            if i >= 0: new = new[:i] + v + new[i + len(old):]
        else: new = new.replace(old, v, 1)
    if new == body_: return False
    tmp = A.N(f"work/drafts/lf第{n:03d}章.md"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
    open(tmp, "w", encoding="utf-8").write(head + "\n" + new)
    g2, idx, c2 = gates(tmp)
    if len(g2) < len(g) and all(x.startswith(LIGHT) or x in g for x in g2):
        os.replace(tmp, path); A.log(f"第{n}章 轻修：{len(g)}→{len(g2)}项未过"); return True
    A.log(f"第{n}章 轻修未采用：{'；'.join(g2)[:150]}"); return False

def reset_draft(n, k, st, rec):
    """修满3轮仍不过的草稿：草稿挪到 work/repair/failed/，记重置次数，让 wuye.yml 的写作路从头重写这一章（最多重置2次，之后等人工）。"""
    import queue_status as QS
    r = QS.resets(n)
    if r >= QS.RESET_MAX: return False
    os.makedirs(A.N("work/repair/failed"), exist_ok=True)
    os.replace(A.N(f"work/repair/第{n:03d}章.md"), A.N(f"work/repair/failed/第{n:03d}章.r{r + 1}.md"))
    open(A.N(f"work/repair/第{n:03d}章.reset"), "w", encoding="utf-8").write(f"{r + 1}\n")
    st[str(n)] = {"draft_tries": 0, "resets": r + 1}
    return True

def audit(n, path):
    text = open(path, encoding="utf-8").read()
    prev = A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:] or "（无）"
    p = f"""你是番茄男频{A.GENRE}的责任编辑，严格审第{n}章。只输出一个 JSON，不要别的。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【下一章细纲】\n{A.outline_of(n+1) or '（无）'}
【事实账本】\n{A.LG.summary(A.LG.load(A.FACTS), A.CFG, n)}\n【卷上下文卡】\n{A.rd(A.T('context-card.md'))[:3000]}
【上一章结尾】\n{prev}
{A.cards(n)}
【红线】{A.CFG["redlines"]}
{A.ANTI_COPY}
【本章正文】\n{text}
检查：1偏离细纲或漏掉关键事件 2与上一章/上下文卡/交接卡/人物状态卡矛盾（人名、地点、第几夜、阳寿账、已生效通知、谁死谁活、已见过的人写成初见、换场无过渡） 3违反红线 4情节重复、原地打转、注水 5人物降智或OOC 6明显AI腔（总结升华、排比空话、仿佛/不禁/一丝之类） 7章末没有钩子 8违反【剧情与设定硬要求】（阳寿无来由回填、反噬无声复位、投票/登记当武器、通知越出管辖范围、打脸后无实际收获、配角只当摆设、对手降智）。
{A.plot_rules()}{A.opening(n)}
JSON格式：{{"score":1到10的整数,"verdict":"ok或fix","issues":[{{"type":"上面编号对应的类别","desc":"具体问题，指出原句或段落位置","how":"怎么改"}}]}}
score≥8且无1/2/3类问题时 verdict=ok。"""
    out = A.gemini(p, f"rv{n}_track")   # track 角色：Gemma 优先，额度最宽
    return parse_json(out) or {"score": 0, "verdict": "fix", "issues": [{"type": "解析失败", "desc": out[:200], "how": ""}]}

def repair(n, path, issues, chars, adopt_better=False):
    text = open(path, encoding="utf-8").read()
    title = (re.match(r"#\s*第\d+章\s*(.*)", text) or [None, ""])[1].strip()
    if chars < A.CMIN:   # 2026-12-09 短章先 beat 扩写（只补薄/缺的场景节拍），过门槛项不变多才收，再按问题单修其余问题
        bx = A.beat_expand(n, text, title)
        if bx:
            g0 = gates(path)[0]; tmpx = A.N(f"work/drafts/bx第{n:03d}章.md"); os.makedirs(os.path.dirname(tmpx), exist_ok=True)
            open(tmpx, "w", encoding="utf-8").write(bx); gx, _, cx = gates(tmpx)
            if cx > chars and len(gx) <= len(g0):
                os.replace(tmpx, path); A.log(f"第{n}章 beat 扩写收下 {chars}→{cx}字"); text, chars = bx, cx
                issues = [i for i in issues if "字数不足" not in str(i.get("desc", ""))]
                if not gx and not [i for i in issues if i.get("type") != "门槛"]: return True, cx, gates(path)[1]
    p = f"""下面是本书第{n}章和编辑问题单。按问题单修改，输出修改后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明。
不得删减情节和场景，输出字数不少于原稿的95%（原稿约{chars}字）；剧情走向、人物、章末钩子按细纲保留；与上一章衔接；删除重复段落；正文{A.CHARS}（当前约{chars}字），不写书名，不输出说明、思考过程和英文。{'字数不够：在关键交锋、对白往来、具体物件与动作处扩写成完整场景，不灌水不总结。' if chars < A.CMIN else ''}
分段按番茄长篇手机排版（research/番茄排版规范.md）：基本一句一段，叙事段一般不超过50字、最长不超过100字，几个很短的句子可以两三句并一段，段长错落；台词单独成段，换人换段，“某某说”和他的台词同段；爽点、反转、悬念句单独成段；只在句号/问号/叹号处分段，不在逗号处断行；不要为了分段把句子写成三五字的碎句，句子本身照常长短交错；全章不重复同一句，结尾不复述前文；章末不用套路悬念句，落在具体规则/事件的未完成动作或新信息上。
【本章阳寿账（脚本给定，只能用这些数）】{A.ledger_brief(n)}
对话用全角“”；旁白不用破折号；不写仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、不是A而是B。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【上一章结尾】\n{A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:]}
{A.cards(n)}
【卷上下文卡】\n{A.rd(A.T('context-card.md'))[:2500]}
【反AI味要点】\n{A.rules()[:2000]}{A.opening(n)}
{DE.GUIDE}
{A.ANTI_COPY}
{A.OH.chapter_note("wuye", n)}
【问题单】\n{json.dumps(issues, ensure_ascii=False, indent=1)}
【原稿】\n{text}"""
    new = A.gen_gated(p, f"rv{n}_fix", n, title)
    if not new: return False, chars, 0
    tmp = A.N(f"work/drafts/rv第{n:03d}章.md"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
    open(tmp, "w", encoding="utf-8").write(new)
    g2, idx, c2 = gates(tmp)
    dq = any(DE.PREFIX in str(i.get("desc", "")) for i in issues)
    nw, nwhy = DE.no_worse(text, new, n, "wuye", score=dq)   # 2026-12-08 通顺规则问题不许变多；去味通顺修稿另要人味分不掉
    if not nw: g2 = g2 + ["通顺/人味变差：" + nwhy]
    # 只有新稿过全部收稿门槛才替换（门槛不降）
    if not g2:
        os.replace(tmp, path); return True, c2, idx
    A.log(f"第{n}章修稿未过门槛：{'；'.join(g2)[:200]}")
    if adopt_better:
        # 2026-12-08 体检：待修草稿每轮都从同一份旧稿重来，修不动。新稿未过门槛项比旧稿少就收作新草稿，下一轮在它上面接着修（或逐句轻修）
        g0 = gates(path)[0]
        if len(g2) < len(g0): os.replace(tmp, path); A.log(f"第{n}章 草稿改用修稿（未过项 {len(g0)}→{len(g2)}）")
    return False, c2, idx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=300)
    a = ap.parse_args(); A.VOL = a.vol; A.LOG = A.N(f"work/review/review.vol{a.vol}.log")
    os.environ["WUYE_DEADLINE"] = str(time.time() + a.minutes * 60)
    os.makedirs(A.N("work/review"), exist_ok=True)
    sp = A.N(f"work/review/vol{a.vol}.json")
    st = json.load(open(sp)) if os.path.exists(sp) else {}
    lo, hi = A.VOLS[a.vol - 1]; t0 = time.time()
    cap = int(os.getenv("DEAI_CAP", "2"))   # 2026-12-08 去味通顺体检：本卷每次最多新入队 cap 章进 fixq（通顺问题优先），只入队不卡写作；DEAI_CAP=0 关掉
    if cap > 0:
        got, _ = DE.sync("wuye", a.vol, cap)
        if got: A.log(f"去味通顺体检入队：{got}"); A.push(f"卷{a.vol}去味通顺体检入队{len(got)}章")
    try: leak = {int(x) for x in json.load(open(A.N("work/review/体检漏网.json"), encoding="utf-8"))}
    except Exception: leak = set()
    # 2026-12-08：先修待修草稿（决定能不能完本），再复核已定稿章
    order = [n for n in range(lo, hi + 1) if not os.path.exists(A.N(f"novel/chapters/第{n:03d}章.md"))] + \
            [n for n in range(lo, hi + 1) if os.path.exists(A.N(f"novel/chapters/第{n:03d}章.md"))]
    for n in order:
        if time.time() - t0 > a.minutes * 60: A.log("到时间"); break
        if os.path.exists(A.N("STOP")): break
        path = A.N(f"novel/chapters/第{n:03d}章.md"); draft = A.N(f"work/repair/第{n:03d}章.md")
        A.unstick()
        if not os.path.exists(path):
            # 待修队列里的草稿：最多修3轮，过门槛才转正
            if not os.path.exists(draft): continue
            if QS.fixq_pending(n):   # 2026-12-08 修稿队列（账本回填改数字/漏引号等）：草稿重新给 3 次修稿机会，门槛里已含新账本和引号检查
                st.setdefault(str(n), {})["draft_tries"] = 0; st[str(n)].pop("light_tried", None)
                QS.fixq_tick(n, True, "草稿重新给修稿次数"); json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
            if st.get(str(n), {}).get("draft_tries", 0) >= 3 and not st[str(n)].get("light_tried"):
                st[str(n)]["light_tried"] = True; g = gates(draft)[0]   # 重置前先试一次逐句轻修
                if any(x.startswith(LIGHT) for x in g) and light_fix(n, draft, g) and not gates(draft)[0]:
                    os.replace(draft, path); json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
                    line = f"第{n}章 待修草稿逐句轻修后过门槛，转正"
                    open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章"); continue
            if st.get(str(n), {}).get("draft_tries", 0) >= 3:
                if reset_draft(n, a.vol, st, st.get(str(n), {})):
                    json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
                    line = f"第{n}章 待修草稿修满3轮仍不过，重置（第{st[str(n)]['resets']}次），交写作路从头重写"
                    open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章 重置重写")
                continue
            g, idx, c = gates(draft); rec = st.get(str(n), {"draft_tries": 0}); rec.setdefault("draft_tries", 0); fixed = False
            while not fixed:
                if any(x.startswith(LIGHT) for x in g) and light_fix(n, draft, g):   # 有禁用词/套路钩子：先逐句轻修（不占修稿次数，未过项变少才收）
                    g, idx, c = gates(draft); fixed = not g
                    if fixed: break
                if rec["draft_tries"] >= 3: break
                rec["draft_tries"] += 1
                fixed, c, idx = repair(n, draft, [{"type": "门槛", "desc": x, "how": ""} for x in g], c, adopt_better=True)
                if fixed: break
                g, idx, c = gates(draft)
            st[str(n)] = rec
            if fixed:
                os.replace(draft, path); line = f"第{n}章 待修草稿修过门槛，转正（去味{idx}，{c}字）"
            else:
                line = f"第{n}章 待修草稿修{rec['draft_tries']}轮仍未过门槛：{'；'.join(g)[:120]}"
            json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
            open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章"); continue
        if QS.fixq_pending(n):
            # 2026-12-08 修稿队列：定稿章按队列原因（新阳寿账本改数字、对白漏引号、段落风格）再修一次；新稿过全部门槛才替换
            fq = QS.fixq_load()[str(n)]; g, idx0, chars = gates(path)
            sys.path.insert(0, os.path.join(os.path.dirname(A.ROOT), "tools")); import chapfmt
            issues = [{"type": "修稿队列", "desc": x[:2600 if DE.PREFIX in x else 1500], "how": "按这条改，剧情、人物、章末不变"} for x in fq.get("reasons", [])] + \
                     [{"type": "门槛", "desc": x, "how": ""} for x in g] + [{"type": "段落", "desc": x, "how": ""} for x in chapfmt.para_issues(open(path, encoding="utf-8").read())]
            fixed, c2, idx = repair(n, path, issues, chars)
            QS.fixq_tick(n, fixed, "" if fixed else "；".join(gates(path)[0])[:200])
            line = f"第{n}章 修稿队列第{fq.get('tries', 0) + 1}次：{'已修' if fixed else '新稿未过门槛，原稿保留'}；" + "；".join(x[:30] for x in fq.get("reasons", []))
            open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章 修稿队列"); continue
        old = st.get(str(n))
        if old and n in leak and not old.get("light_rechecked"):
            # 2026-12-08 体检：复核过但按新规则（瞬间硬禁、章末套路补词）漏网的章，只做逐句轻修，不重新审稿
            g, idx0, chars = gates(path); done = light_fix(n, path, g) if any(x.startswith(LIGHT) for x in g) else False
            old["light_rechecked"] = True; old["gates_after"] = gates(path)[0] if done else g
            if old["gates_after"] and not light_only(old["gates_after"]):
                old["tries"] = min(int(old.get("tries", 1)), 2)   # 不只是轻问题（如混入元信息/英文）：放回正常复核流程再修一次
            json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
            line = f"第{n}章 体检漏网复查：{'轻修通过' if done and not old['gates_after'] else ('轻修后仍有：' + '；'.join(old['gates_after'])[:100] if old['gates_after'] else '已无问题')}"
            open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章 轻修")
            if not (old["gates_after"] and not light_only(old["gates_after"])) and not QS.orig_pending(n, old) and not QS.cont_pending(n, old): continue
        on = QS.orig_pending(n, old or {})   # 2026-12-08 原创性待修章：已复核过也要再修一次（换写法），修稿提示词带禁区和必须换写法的句子
        cn = QS.cont_pending(n, old or {})   # 2026-12-08 连贯性审查问题章（continuity/）：已复核过也要按问题单再修
        if old and (not old.get("gates_after") or old.get("tries", 1) >= 3) and not on and not cn: continue   # 过门槛或已修3次的不再修
        g, idx0, chars = gates(path)
        if any(x.startswith(LIGHT) for x in g) and light_fix(n, path, g): g, idx0, chars = gates(path)
        rv = audit(n, path)
        issues = [{"type": "门槛", "desc": x, "how": ""} for x in g] + list(rv.get("issues") or [])
        if on: issues = [{"type": "原创性", "desc": A.OH.chapter_note("wuye", n)[:1500], "how": "这些句子/设定整体换成新的写法和新的细节，剧情不变"}] + issues
        if cn: issues = QS.CH.issues("wuye", n) + issues
        need = on or cn or bool(g) or rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8
        rec = {"score": rv.get("score"), "chars_before": chars, "index_before": idx0, "gates_before": g, "issues": issues, "fixed": False, "tries": (old or {}).get("tries", 0) + 1, "light_rechecked": True}
        for kk in ("orig_tries", "orig_sig_done", "cont_tries", "cont_sig", "cont_sig_done"):
            if (old or {}).get(kk) is not None: rec[kk] = old[kk]
        if need:
            fixed, c2, idx = repair(n, path, issues, chars)
            rec.update(fixed=fixed, chars_after=c2, index_after=idx)
        if on:
            rec["orig_tries"] = int(rec.get("orig_tries", 0)) + 1
            if rec["fixed"]: rec["orig_sig_done"] = A.OH.sig("wuye", n)
        if cn:
            s0 = QS.CH.sig("wuye", n)
            if rec.get("cont_sig") != s0: rec["cont_sig"], rec["cont_tries"] = s0, 0
            rec["cont_tries"] = int(rec.get("cont_tries", 0)) + 1
            if rec["fixed"]: rec["cont_sig_done"] = s0
        rec["gates_after"] = gates(path)[0] if need else g
        st[str(n)] = rec
        json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
        line = f"第{n}章 评分{rec['score']} 去味{idx0} 字数{chars}{'→'+str(rec.get('chars_after')) if need else ''} {'已修' if rec['fixed'] else ('修稿未过门槛，仍待修' if need else '通过')}；" + "；".join(i.get("desc", "")[:40] for i in issues[:4])
        open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line)
        A.push(f"复核第{n}章")

if __name__ == "__main__":
    main()
