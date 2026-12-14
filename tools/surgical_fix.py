#!/usr/bin/env python3
"""手术刀修稿（2026-12-10）：只改出问题的那一两句，不整章重写。思路借自编程自动修 bug 项目（只借思路，代码自写），
详见 research/手术刀修稿-借鉴编程修bug.md：
  - Agentless（MIT）：三级定位 卷→章→句；每个问题生成多个候选补丁，先验证再投票选一。
  - SWE-agent / mini-swe-agent（MIT）：小步编辑，一个问题一个补丁，改完立刻检查，坏了就丢。
  - Aider（Apache-2.0，只借格式）：SEARCH/REPLACE 块，SEARCH 必须逐字存在于正文，补丁可机检。
  - SWE-bench：问题条目本身就是“测试”——改后原句不能再原样存在（fail→pass），门禁与局部对账不能多出新问题（pass→pass）。
  - augment-swebench-agent（MIT）：多个候选做集成投票，评委用与出补丁不同族的模型。
  - AutoCodeRover（非 MIT，只借思路）：先排定位优先级再修——硬伤（矛盾/重复/死人开口）先于体验类。
流程（每个问题）：问题带原句 → 在正文定位到句（模糊匹配）→ 取前后几段编号给模型 → 2–3 个不同族模型各出 SEARCH/REPLACE 候选
  → 脚本应用：SEARCH 逐字找不到/不唯一、或改动超本章字数 15% → 淘汰
  → 门禁：硬字数区间、“瞬间”、半角引号/漏引号、长段排版不多于改前；原句已改掉
  → story_walk 局部对账（本章及前后 2 章，经 tools/walk_adapter.local_conflicts：本章冲突不增、无新冲突键）
  → 通过的候选里，异族模型投票选最自然的（评委全失败时取改动最小的）。全淘汰重来，最多 3 轮；还不过返回失败，调用方再整章重写并标记。
需要补交代（兵力减少原因、缺目标/钩子等）用“插入段落块”：SEARCH 填一句锚点原句，REPLACE = 锚点原句 + 新段落，同样受 15% 限量。
每次采用的补丁存 unified diff 到 datang/work/review/patches/NNN-时间.diff。
接口：fix(n, text, issues, tag) → (新正文或 None, 记录 dict)。issues 为 review.py 的问题单（dict: type/desc/how）。
命令行试跑：python3 tools/surgical_fix.py --ch 5 [--dry]（读 work/state/repair/005.json 的 reason 当问题单）"""
import argparse, datetime, difflib, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import heartbeat as HB   # 12-10 18:00 章内心跳

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DT = os.path.join(ROOT, "datang")
for p in (os.path.join(DT, "work"), os.path.join(ROOT, "tools")):
    if p not in sys.path: sys.path.insert(0, p)
PATCHES = os.path.join(DT, "work", "review", "patches")
MAX_RATIO = 0.15
ROUNDS = 3
GEN_FAMILIES = [["gemini"], ["groq"], ["zai"]]   # 三个候选各自把一个族提到链首（llm.py 的 LLM_PREFER），族不可用时自动顺链换
PRIORITY = ["前后矛盾", "重复", "连贯", "死", "兵力", "官职", "时间", "冷读者", "读不懂", "去味", "拖沓", "想弃书"]
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")
BLOCK = re.compile(r"<{5,}\s*SEARCH\s*\n(.*?)\n={5,}\s*\n(.*?)\n>{5,}\s*REPLACE", re.S)

def now(): return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def log(m): print(f"[{now()}] [surgical] {m}", flush=True)
def norm(s): return PUNCT.sub("", s or "")
def fam(model): return (model or "?").split("/")[0].split("#")[0]

# ---------- 定位（Agentless 第三级：句） ----------
def quotes_of(desc):
    qs = re.findall(r"[“\"「]([^”\"」]{6,90})[”\"」]", desc or "")
    return [q for q in qs if not re.fullmatch(r"(目标|阻碍|转折|小兑现|追读钩子)", q)]

def paras(text):
    return text.split("\n")

def locate(text, quote, thr=0.82):
    """返回原句所在段号（逐字去标点比对，失败再模糊匹配）；找不到 None。"""
    q = norm(quote)
    if len(q) < 6: return None
    ps = paras(text); best = (0.0, None)
    for i, p in enumerate(ps):
        np_ = norm(p)
        if not np_: continue
        if q in np_: return i
        r = difflib.SequenceMatcher(None, q, np_[: len(q) * 2]).ratio() if len(np_) > len(q) else difflib.SequenceMatcher(None, q, np_).ratio()
        if r > best[0]: best = (r, i)
    return best[1] if best[0] >= thr else None

def priority(issue):
    s = f"{issue.get('type', '')}{issue.get('desc', '')}"
    for i, k in enumerate(PRIORITY):
        if k in s: return i
    return len(PRIORITY)

def window(text, idxs, pad=3):
    ps = paras(text); keep = set()
    for i in idxs:
        keep.update(range(max(0, i - pad), min(len(ps), i + pad + 1)))
    if not keep: keep = set(range(max(0, len(ps) - 14), len(ps)))   # 没原句（补钩子/补交代）：给章末
    out, last = [], -2
    for i in sorted(keep):
        if i != last + 1: out.append("……")
        if ps[i].strip(): out.append(ps[i])
        last = i
    return "\n".join(out)

# ---------- 候选（多模型 SEARCH/REPLACE） ----------
def gen_prompt(n, issue, snippet, chars, retry_note):
    lim = int(chars * MAX_RATIO)
    return f"""你是番茄男频历史文《大唐：李二别撤军，我能打到扶桑》的精修编辑，用“手术刀”改第{n}章：只改出问题的那一两句，别的一个字不动。
【问题】{issue.get('type', '')}：{str(issue.get('desc', ''))[:900]}
【改法提示】{str(issue.get('how', ''))[:200] or '最小改动解决问题'}
【相关原文（节选，段落原样）】
{snippet}
输出格式（Aider 风格 SEARCH/REPLACE 块，可 1–3 块，块外不要写任何字）：
<<<<<<< SEARCH
从原文里一字不差复制的一句或一段（必须能在正文里逐字找到，且只出现一次）
=======
改好后的文字
>>>>>>> REPLACE
规矩：
- SEARCH 必须逐字复制原文，含标点；不要省略号、不要改写。
- 需要补交代（比如兵力为什么少了、本章缺目标/阻碍/钩子）：SEARCH 填一句锚点原句，REPLACE 写“锚点原句”+换行+新补的一两段（每段≤50字，一句一段）。
- 全部改动合计不超过 {lim} 字；不新增人物，不改剧情走向，不用“瞬间”，对白用全角引号“”，叙事段≤50字。
{retry_note}"""

def candidates(n, issue, snippet, chars, tag, deadline, retry_note=""):
    import llm as L
    out = []; old = os.environ.get("LLM_PREFER")
    try:
        for g in GEN_FAMILIES:
            os.environ["LLM_PREFER"] = ",".join(g)
            try:
                r = L.generate(gen_prompt(n, issue, snippet, chars, retry_note), role="fix", deadline=deadline, tag=f"{tag}_{g[0]}")
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                log(f"第{n}章 候选 {g[0]} 模型不可用：{e}"); continue
            blocks = [(s, rp) for s, rp in BLOCK.findall(r["text"])]
            out.append({"model": r.get("model"), "blocks": blocks})
    finally:
        if old is None: os.environ.pop("LLM_PREFER", None)
        else: os.environ["LLM_PREFER"] = old
    return out

# ---------- 应用与验证 ----------
def changed_chars(a, b):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False); c = 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal": c += max(i2 - i1, j2 - j1)
    return c

def apply(text, blocks, chars):
    if not blocks: return None, "没有 SEARCH/REPLACE 块"
    t = text
    for s, rp in blocks:
        s = s.strip("\n"); rp = rp.strip("\n")
        if not s.strip(): return None, "SEARCH 为空"
        k = t.count(s)
        if k == 0: return None, f"SEARCH 原文找不到：{s[:30]}"
        if k > 1: return None, f"SEARCH 不唯一（{k}处）：{s[:30]}"
        t = t.replace(s, rp, 1)
    if t == text: return None, "补丁没有改动"
    c = changed_chars(text, t)
    if c > chars * MAX_RATIO: return None, f"改动 {c} 字超过本章 {int(MAX_RATIO * 100)}%（{int(chars * MAX_RATIO)}）"
    return t, f"改动 {c} 字"

def gate_counts(t):
    import core, cfg
    b = core.body_of(t)
    return {"瞬间": b.count("瞬间"), "半角引号": b.count('"'), "漏引号": len(core.chapfmt.quote_issues(t)),
            "排版": len(core.chapfmt.para_issues(t)), "字数": core.count_chars(t)}

def _glitch(t):
    """补丁拼接残迹：句号后紧跟逗号、段首标点、只含空白的“段”（12-13：253章被补丁改成“。，转瞬见”、整段换成空格）。"""
    return len(re.findall(r"[。！？]，|\n[，。、；]|\n[ \u3000\t]+(?=\n)", t))

def _dup_clauses(t):
    """长度≥8 的分句在全章重复出现的次数（12-13：253章同一句“他下令焚林，却见浓烟被逆风卷回”被补丁重复写了两遍）。"""
    from collections import Counter
    c = Counter(x.strip() for x in re.split(r"[。！？，；\n]", t) if len(x.strip()) >= 8)
    return sum(v - 1 for v in c.values() if v > 1)

def gates(old, new):
    import core
    if _glitch(new) > _glitch(old): return False, f"补丁拼接残迹 {_glitch(old)}→{_glitch(new)}（。，/段首标点/空白段）"
    if _dup_clauses(new) > _dup_clauses(old): return False, f"补丁新增重复分句 {_dup_clauses(old)}→{_dup_clauses(new)}"
    a, b = gate_counts(old), gate_counts(new)
    if not core.in_hard(b["字数"]): return False, f"字数 {b['字数']} 出硬区间"
    if b["瞬间"] > 0: return False, "含“瞬间”"
    for k in ("半角引号", "漏引号", "排版"):
        if b[k] > a[k]: return False, f"{k} {a[k]}→{b[k]}"
    return True, ""

def walk_local(n, new_text):
    """story_walk 局部对账：本章及前后 2 章。返回 (通过?, 说明)。接口未就绪时返回 (None, 说明)，由调用方只认门禁+原句测试。"""
    try:
        import walk_adapter as WA   # tools/walk_adapter.py → tools/story_walk.py 的状态账
    except Exception as e:
        return None, f"story_walk 不可用（{type(e).__name__}）"
    fn = WA.local_conflicts
    import core
    win = {}
    for c in range(max(1, n - 2), n + 3):
        p = core.ch_path(c)
        t = core.rd(p) if os.path.exists(core.N(p)) else ""
        if t: win[c] = t
    try:
        before = fn(dict(win)); win[n] = new_text; after = fn(win)
    except RuntimeError as e:   # 状态抽取三次不合格/模型不可用：这次对不了账，只认门禁+原句测试，并记下原因
        return None, f"对账跳过：{str(e)[:60]}"
    key = lambda x: (x.get("key") or x.get("desc", ""))[:80] if isinstance(x, dict) else str(x)[:80]
    kb, ka = {key(x) for x in before}, {key(x) for x in after}
    new = ka - kb
    if new: return False, f"新增冲突 {len(new)}：{list(new)[0][:40]}"
    mine_b = [x for x in before if isinstance(x, dict) and n in (x.get("chs") or [x.get("ch")])]
    mine_a = [x for x in after if isinstance(x, dict) and n in (x.get("chs") or [x.get("ch")])]
    if len(mine_a) > len(mine_b): return False, "本章冲突变多"
    return True, f"本章冲突 {len(mine_b)}→{len(mine_a)}"

def test_issue(old, new, issue):
    """SWE-bench 式“该转绿的测试”：问题里点名的原句，改后不能原样留着（插入类问题除外：要求确有新增文字）。"""
    qs = [q for q in quotes_of(issue.get("desc", "")) if norm(q) in norm(old)]
    if qs:
        left = [q for q in qs if norm(q) in norm(new)]
        insert_only = re.search(r"补|缺|交代|钩子", str(issue.get("desc", "")) + str(issue.get("how", "")))
        if left and not insert_only and len(left) == len(qs): return False, "点名的原句一句没改"
        return True, ""
    return (len(norm(new)) > len(norm(old)) or new != old), ""

# ---------- 投票（异族评委） ----------
def vote(n, old, passed, gen_fams, deadline, tag):
    import llm as L
    if len(passed) == 1: return 0, "唯一通过"
    labels = "ABC"[: len(passed)]
    diffs = []
    for lab, c in zip(labels, passed):
        sm = difflib.SequenceMatcher(None, old, c["text"], autojunk=False); parts = []
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op != "equal": parts.append(f"原：{old[max(0, i1 - 20):i2][:200]}\n改：{c['text'][max(0, j1 - 20):j2][:260]}")
        diffs.append(f"【方案{lab}】\n" + "\n".join(parts[:4]))
    p = f"""下面是《大唐》第{n}章同一处问题的几个修改方案。你是挑剔的番茄老读者，选读起来最自然、最像人写的、和上下文最顺的一个。只输出一个字母（{'/'.join(labels)}）。
""" + "\n\n".join(diffs)
    _fams = [f for f in ("modelscope", "groq", "gemini", "zai") if f != "modelscope" or getattr(L, "MS", None)]   # 魔搭封禁期不当评委
    # 12-11 01:30：候选常来自 gemini+zai（groq 日额度熔断时落回 gemini），异族评委只剩 groq，groq 一熔断整票作废。
    # 改两段：先异族评委；一票没有时退到同族评委（不弃票，结果里标“同族”），仍不行才取改动最小。
    strict = [f for f in _fams if f not in gen_fams]
    loose = [f for f in _fams if f in gen_fams]
    ballots = []; how_note = ""; old_pref = os.environ.get("LLM_PREFER")
    try:
        for stage, judges in (("", strict), ("同族", loose)):
            if ballots: break
            for j in judges[:3]:
                os.environ["LLM_PREFER"] = j
                try:
                    r = L.generate(p, role="track", deadline=min(deadline, time.time() + 120), tag=f"{tag}_vote_{j}", min_len=1,
                                   keep=lambda pv, mm, j=j: pv == j)
                except Exception as e:
                    if type(e).__name__ != "LLMUnavailable": raise
                    log(f"第{n}章 评委 {j} 不可用：{e}"); continue
                if not stage and fam(r.get("model")) in gen_fams: continue   # 异族阶段：评委必须异族
                m = re.search(r"[A-C]", r["text"].upper())
                if m and m.group(0) in labels: ballots.append(m.group(0)); how_note = stage
    finally:
        if old_pref is None: os.environ.pop("LLM_PREFER", None)
        else: os.environ["LLM_PREFER"] = old_pref
    if not ballots:
        i = min(range(len(passed)), key=lambda k: passed[k]["changed"]); return i, "评委都不可用，取改动最小"
    win = max(labels, key=lambda x: (ballots.count(x), -passed[labels.index(x)]["changed"]))
    return labels.index(win), f"{how_note}投票 {''.join(ballots)}"

def save_patch(n, old, new, meta):
    os.makedirs(PATCHES, exist_ok=True)
    ts = (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%m%d-%H%M%S")
    d = difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/第{n:03d}章.md", f"b/第{n:03d}章.md", n=1)
    p = os.path.join(PATCHES, f"{n:03d}-{ts}.diff")
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"# 手术刀补丁 第{n}章 {now()}｜{meta}\n"); f.writelines(d)
    return os.path.relpath(p, DT)

# ---------- 主流程 ----------
def fix_one(n, text, issue, tag, deadline):
    import core
    chars = core.count_chars(text)
    idxs = [i for i in (locate(text, q) for q in quotes_of(issue.get("desc", ""))) if i is not None]
    snippet = window(text, idxs)
    note, tried = "", []
    for rnd in range(1, ROUNDS + 1):
        if time.time() > deadline - 120: return None, {"why": "到时间", "tried": tried}
        cands = candidates(n, issue, snippet, chars, f"{tag}_r{rnd}", deadline, note)
        passed, fails = [], []
        for c in cands:
            t, why = apply(text, c["blocks"], chars)
            if t is None: fails.append(f"{fam(c['model'])}:{why}"); continue
            ok, why2 = gates(text, t)
            if not ok: fails.append(f"{fam(c['model'])}:门禁 {why2}"); continue
            ok, why3 = test_issue(text, t, issue)
            if not ok: fails.append(f"{fam(c['model'])}:{why3}"); continue
            w, why4 = walk_local(n, t)
            if w is False: fails.append(f"{fam(c['model'])}:对账 {why4}"); continue
            passed.append({"text": t, "model": c["model"], "changed": changed_chars(text, t), "walk": why4})
        tried.append({"round": rnd, "candidates": len(cands), "passed": len(passed), "fails": fails[:6]})
        if passed:
            i, how = vote(n, text, passed, {fam(c["model"]) for c in cands}, deadline, tag)
            w = passed[i]
            return w["text"], {"model": w["model"], "changed": w["changed"], "vote": how, "walk": w["walk"], "round": rnd, "tried": tried}
        note = "【上一轮候选全被淘汰，原因】" + "；".join(fails[:4])[:400] + "\n这次务必逐字复制 SEARCH，改动更小。"
        log(f"第{n}章 第{rnd}轮候选全淘汰：{'；'.join(fails[:3])}")
    return None, {"why": "3 轮候选全淘汰", "tried": tried}

def fix(n, text, issues, tag="sf", deadline=None):
    """逐个问题小步修（先硬伤后体验）。返回 (新正文或 None, 记录)。新正文为 None 表示一个问题都没修成，调用方可整章重写。
    记录里 failed 列出没修成的问题，调用方据此决定是否对剩余问题整章重写并标记。"""
    deadline = deadline or float(os.getenv("DATANG_DEADLINE") or (time.time() + 3600))
    cur = text; rec = {"fixed": [], "failed": [], "patches": []}
    for issue in sorted([x for x in issues if isinstance(x, dict)], key=priority)[:8]:
        if time.time() > deadline - 180: rec["failed"].append({"issue": str(issue.get("desc", ""))[:60], "why": "到时间"}); continue
        t, info = fix_one(n, cur, issue, tag, deadline)
        if t is None:
            rec["failed"].append({"issue": str(issue.get("desc", ""))[:60], **info}); continue
        meta = f"{issue.get('type', '')}｜{info['model']}｜{info['vote']}｜改{info['changed']}字｜第{info['round']}轮｜{info['walk']}"
        rec["patches"].append(save_patch(n, cur, t, meta)); rec["fixed"].append({"issue": str(issue.get("desc", ""))[:60], **{k: v for k, v in info.items() if k != "tried"}})
        log(f"第{n}章 补丁收下：{meta}")
        HB.pulse(f"第{n}章手术刀补丁{len(rec['patches'])}")   # 12-10 18:00 章内心跳，防长章被监工误杀
        cur = t
    # 累计改动再兜一次：整章合计改动不超过 2×15%，超了就只当失败（避免“手术刀”累积成重写）
    if cur != text and changed_chars(text, cur) > 2 * MAX_RATIO * len(text):
        rec["why"] = "累计改动超过 30%，不收"; return None, rec
    return (cur if cur != text else None), rec

def issues_from_reason(reason):
    out = []
    for line in str(reason).split("｜原队列：")[0].split("\n"):
        line = line.strip()
        if line.startswith("【"): out.append({"type": re.sub(r"^【([^】]+)】.*", r"\1", line), "desc": line, "how": ""})
    return out or [{"type": "待修", "desc": str(reason)[:800], "how": ""}]

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--ch", type=int, required=True); ap.add_argument("--dry", action="store_true")
    ap.add_argument("--minutes", type=int, default=30)
    a = ap.parse_args()
    import core
    os.environ.setdefault("DATANG_DEADLINE", str(time.time() + a.minutes * 60))
    rp = core.N(f"work/state/repair/{a.ch:03d}.json")
    reason = json.load(open(rp, encoding="utf-8")).get("reason", "") if os.path.exists(rp) else ""
    text = core.rd(core.ch_path(a.ch))
    new, rec = fix(a.ch, text, issues_from_reason(reason), tag=f"sfcli{a.ch}")
    print(json.dumps(rec, ensure_ascii=False, indent=1)[:4000])
    if new and not a.dry: core.wr(core.ch_path(a.ch), new); print("已写回正文")
