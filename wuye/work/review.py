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

def audit(n, path):
    text = open(path, encoding="utf-8").read()
    prev = A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:] or "（无）"
    p = f"""你是番茄男频{A.GENRE}的责任编辑，严格审第{n}章。只输出一个 JSON，不要别的。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【下一章细纲】\n{A.outline_of(n+1) or '（无）'}
【事实账本】\n{A.LG.summary(A.LG.load(A.FACTS), A.CFG, n)}\n【卷上下文卡】\n{A.rd(A.T('context-card.md'))[:3000]}
【上一章结尾】\n{prev}
【红线】{A.CFG["redlines"]}
{A.ANTI_COPY}
【本章正文】\n{text}
检查：1偏离细纲或漏掉关键事件 2与上一章/上下文卡矛盾（人名、地点、第几夜、阳寿账、已生效通知、谁死谁活） 3违反红线 4情节重复、原地打转、注水 5人物降智或OOC 6明显AI腔（总结升华、排比空话、仿佛/不禁/一丝之类） 7章末没有钩子。
JSON格式：{{"score":1到10的整数,"verdict":"ok或fix","issues":[{{"type":"上面编号对应的类别","desc":"具体问题，指出原句或段落位置","how":"怎么改"}}]}}
score≥8且无1/2/3类问题时 verdict=ok。"""
    out = A.gemini(p, f"rv{n}_track")   # track 角色：Gemma 优先，额度最宽
    return parse_json(out) or {"score": 0, "verdict": "fix", "issues": [{"type": "解析失败", "desc": out[:200], "how": ""}]}

def repair(n, path, issues, chars):
    text = open(path, encoding="utf-8").read()
    title = (re.match(r"#\s*第\d+章\s*(.*)", text) or [None, ""])[1].strip()
    p = f"""下面是本书第{n}章和编辑问题单。按问题单修改，输出修改后的完整章节，第一行“# 第{n}章 {title}”，之后直接正文，不要任何说明。
不得删减情节和场景，输出字数不少于原稿的95%（原稿约{chars}字）；剧情走向、人物、章末钩子按细纲保留；与上一章衔接；删除重复段落；正文{A.CHARS}（当前约{chars}字），不写书名，不输出说明、思考过程和英文。{'字数不够：在关键交锋、对白往来、具体物件与动作处扩写成完整场景，不灌水不总结。' if chars < A.CMIN else ''}
分段：叙事段40–120字为主，同一动作同一场景写一段，单句成段不超过15处；全章不重复同一句，结尾不复述前文；章末不用套路悬念句，落在具体规则/事件的未完成动作或新信息上。
【本章阳寿账（脚本给定，只能用这些数）】{A.ledger_brief(n)}
对话用全角“”；旁白不用破折号；不写仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、不是A而是B。
【本章细纲】\n{A.outline_of(n) or '（缺）'}
【上一章结尾】\n{A.rd(f"novel/chapters/第{n-1:03d}章.md")[-1200:]}
【卷上下文卡】\n{A.rd(A.T('context-card.md'))[:2500]}
【反AI味要点】\n{A.rules()[:2000]}
【问题单】\n{json.dumps(issues, ensure_ascii=False, indent=1)}
【原稿】\n{text}"""
    new = A.gen_gated(p, f"rv{n}_fix", n, title)
    if not new: return False, chars, 0
    tmp = A.N(f"work/drafts/rv第{n:03d}章.md"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
    open(tmp, "w", encoding="utf-8").write(new)
    g2, idx, c2 = gates(tmp)
    # 只有新稿过全部收稿门槛才替换（门槛不降）
    if not g2:
        os.replace(tmp, path); return True, c2, idx
    A.log(f"第{n}章修稿未过门槛：{'；'.join(g2)[:200]}")
    return False, c2, idx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); ap.add_argument("--minutes", type=int, default=300)
    a = ap.parse_args(); A.VOL = a.vol; A.LOG = A.N(f"work/review/review.vol{a.vol}.log")
    os.environ["WUYE_DEADLINE"] = str(time.time() + a.minutes * 60)
    os.makedirs(A.N("work/review"), exist_ok=True)
    sp = A.N(f"work/review/vol{a.vol}.json")
    st = json.load(open(sp)) if os.path.exists(sp) else {}
    lo, hi = A.VOLS[a.vol - 1]; t0 = time.time()
    for n in range(lo, hi + 1):
        if time.time() - t0 > a.minutes * 60: A.log("到时间"); break
        if os.path.exists(A.N("STOP")): break
        path = A.N(f"novel/chapters/第{n:03d}章.md"); draft = A.N(f"work/repair/第{n:03d}章.md")
        A.unstick()
        if not os.path.exists(path):
            # 待修队列里的草稿：最多修3轮，过门槛才转正
            if not os.path.exists(draft) or st.get(str(n), {}).get("draft_tries", 0) >= 3: continue
            g, idx, c = gates(draft); rec = st.get(str(n), {"draft_tries": 0})
            for _ in range(3 - rec["draft_tries"]):
                rec["draft_tries"] += 1
                fixed, c, idx = repair(n, draft, [{"type": "门槛", "desc": x, "how": ""} for x in g], c)
                if fixed: break
                g, idx, c = gates(draft)
            st[str(n)] = rec
            if fixed:
                os.replace(draft, path); line = f"第{n}章 待修草稿修过门槛，转正（去味{idx}，{c}字）"
            else:
                line = f"第{n}章 待修草稿修{rec['draft_tries']}轮仍未过门槛：{'；'.join(g)[:120]}"
            json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
            open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line); A.push(f"复核第{n}章"); continue
        old = st.get(str(n))
        if old and (not old.get("gates_after") or old.get("tries", 1) >= 3): continue   # 过门槛或已修3次的不再修
        g, idx0, chars = gates(path)
        rv = audit(n, path)
        issues = [{"type": "门槛", "desc": x, "how": ""} for x in g] + list(rv.get("issues") or [])
        need = bool(g) or rv.get("verdict") != "ok" or int(rv.get("score") or 0) < 8
        rec = {"score": rv.get("score"), "chars_before": chars, "index_before": idx0, "gates_before": g, "issues": issues, "fixed": False, "tries": (old or {}).get("tries", 0) + 1}
        if need:
            fixed, c2, idx = repair(n, path, issues, chars)
            rec.update(fixed=fixed, chars_after=c2, index_after=idx)
        rec["gates_after"] = gates(path)[0] if need else g
        st[str(n)] = rec
        json.dump(st, open(sp, "w"), ensure_ascii=False, indent=1)
        line = f"第{n}章 评分{rec['score']} 去味{idx0} 字数{chars}{'→'+str(rec.get('chars_after')) if need else ''} {'已修' if rec['fixed'] else ('修稿未过门槛，仍待修' if need else '通过')}；" + "；".join(i.get("desc", "")[:40] for i in issues[:4])
        open(A.N(f"work/review/vol{a.vol}.md"), "a", encoding="utf-8").write(line + "\n"); A.log(line)
        A.push(f"复核第{n}章")

if __name__ == "__main__":
    main()
