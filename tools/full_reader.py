#!/usr/bin/env python3
"""通读读者（2026-12-10）：一个“读者”从第1章顺序读到第320章，带滚动“读者记忆”。
和冷读者（tools/cold_reader.py，单章冷读不给前文）互补：这里专抓“跨章”的毛病——前后矛盾、重复事件、人死又活、读着读着想弃书。
每章：读者记忆（人物、时间、已发生大事、悬念）+ 本章正文 → 免费模型输出 JSON：
  issues[{kind: 读不懂|前后矛盾|重复|拖沓|想弃书, quote: 本章原句, earlier: 矛盾/重复时前文原句, desc, fix}]、follow(追读意愿 1–10)、memory(更新后的记忆)。
硬规矩（脚本核对，不信模型自报）：
  - quote 必须在本章正文里（先逐字去标点比对，再模糊匹配 ≥0.85），否则整条丢弃（计 dropped）。
  - 前后矛盾/重复：earlier 必须在前文某一章里找到（同样模糊匹配），找到才算“文本核实”；
    再交 story_walk 账核实（tools/walk_adapter.confirm：账里裁决真/存疑=核实，裁决假=不送修，账里没有=只凭文本核实，报告注明）。
    核实过的写 datang/work/state/repair/NNN.json（reason 前缀“通读读者：”，review.py 手术刀修稿消化）并追加 datang/work/review/待重修.txt。
  - 体验类（读不懂/拖沓/想弃书/未核实的矛盾）写 datang/work/final/reader_report.md。
断点续跑：datang/work/final/reader/state.json 记每章指纹、已读到哪章、每卷末的记忆快照；每读完一卷提交一次（由 --commit-each-vol 调 tools/safe_push.sh）。
修稿后重读：开跑先比对已读章指纹，最早一处改动所在卷起重读（记忆回滚到上一卷末快照）。
失败显性：模型全不可用/连续 3 章 JSON 失败 → 已读的照存，退出码 2，重跑接着读。
用法（仓库根目录）：python3 tools/full_reader.py [--to 320] [--minutes 330] [--commit-each-vol]"""
import argparse, datetime, difflib, hashlib, json, os, re, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DT = os.path.join(ROOT, "datang")
sys.path.insert(0, os.path.join(DT, "work")); sys.path.insert(0, os.path.join(ROOT, "tools"))
import heartbeat as HB   # 2026-12-10 每章心跳，监工按心跳判卡死
OUT = os.path.join(DT, "work", "final", "reader")
STATE = os.path.join(OUT, "state.json")
REPORT = os.path.join(DT, "work", "final", "reader_report.md")
REPAIR = os.path.join(DT, "work", "state", "repair")
QTXT = os.path.join(DT, "work", "review", "待重修.txt")
PREFIX = "通读读者："
VERSION = 1
KINDS = ["读不懂", "前后矛盾", "重复", "拖沓", "想弃书"]
HARD = {"前后矛盾", "重复"}
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")
MEM_MAX = 2600

def now(): return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def log(m): print(f"[{now()}] {m}", flush=True)
def norm(s): return PUNCT.sub("", s or "")
def body(t): return t.split("\n", 1)[1] if t.startswith("#") and "\n" in t else t
def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]
def ch_path(n): return os.path.join(DT, "novel", "chapters", f"第{n:03d}章.md")
def read(n): return open(ch_path(n), encoding="utf-8").read() if os.path.exists(ch_path(n)) else None

def fuzzy_find(quote, text, thr=0.85, min_len=6):
    """引文在正文里：先去标点逐字找，再按句子窗口模糊匹配。返回 (相似度, 命中的原文片段) 或 None。"""
    q = norm(quote); b = norm(body(text))
    if len(q) < min_len: return None
    if q in b: return 1.0, quote
    best = (0.0, "")
    for s in re.split(r"(?<=[。！？”])|\n", body(text)):
        for w in (s,):
            ns = norm(w)
            if not ns or abs(len(ns) - len(q)) > max(8, len(q)): continue
            r = difflib.SequenceMatcher(None, q, ns).ratio()
            if r > best[0]: best = (r, w.strip())
    # 引文跨两句时：滑动窗口
    if best[0] < thr and len(q) <= 80:
        L = len(q)
        for i in range(0, max(1, len(b) - L + 1), max(1, L // 4)):
            r = difflib.SequenceMatcher(None, q, b[i:i + L]).ratio()
            if r > best[0]: best = (r, b[i:i + L])
    return best if best[0] >= thr else None

def vols():
    import cfg
    return list(cfg.VOLS)

def vol_of(n):
    for i, (a, b) in enumerate(vols(), 1):
        if a <= n <= b: return i
    return len(vols())

def prompt(n, text, mem):
    return f"""你是番茄小说男频的老读者，正在从第1章开始一口气追读《大唐：陛下别撤军，臣能打到扶桑》（主角陆兴汉，唐初征高句丽的穿越者）。现在读到第{n}章。
下面是你读到这里脑子里记住的东西（读者记忆）。读这一章时，像真读者一样留意：读不懂的地方、和前面对不上的（人名官职、兵力数目、时间季节、地点、谁死谁活、已见过的人又写成初见）、和前面重复的事件或桥段、拖沓注水、让你想弃书的地方。
只输出一个 JSON 对象，第一个字符必须是 {{，格式：
{{"follow":1到10（读完这章还想不想接着追）,
"issues":[{{"kind":"读不懂|前后矛盾|重复|拖沓|想弃书","quote":"本章出问题的原句，逐字照抄8–40字","earlier":"前后矛盾或重复时，填你记得的前文原话或事实（尽量照抄前文原句），其他类填空串","earlier_ch":前文大约第几章（整数，不知道填0）,"desc":"读者视角的问题(≤40字)","fix":"最小改法，只动这一两句(≤40字)"}}],
"memory":{{"人物":"主要人物当前身份/官职/所在/生死/关系，每人一行，≤900字","时间":"故事内当前时间、季节、地点(≤80字)","大事":"到本章为止已发生的大事，按顺序一句一件，≤900字，旧的可合并","悬念":"还没解开的悬念与伏笔，≤400字","兵力":"各方当前兵力与主角所部人数(≤200字)"}},
"one_line":"这章读完的真实感受(≤30字)"}}
规矩：issues 最多 6 条，只写真问题；quote 必须一字不差来自本章正文；没有问题给空数组。memory 必须是读完本章后的完整新记忆（不是增量）。分数要狠：普通网文给 6，签约水准给 8。
【读者记忆（读到第{n - 1}章为止）】
{json.dumps(mem, ensure_ascii=False, indent=0) if mem else "（刚开书，什么都还不知道）"}
【第{n}章正文】
{body(text)}"""

def parse_json(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict) and "memory" in o: return o
            except Exception: continue
    return None

def clip_mem(m):
    out = {}
    for k in ("人物", "时间", "大事", "悬念", "兵力"):
        v = m.get(k, "") if isinstance(m, dict) else ""
        v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        out[k] = v[: {"人物": 900, "大事": 900, "悬念": 400, "兵力": 200, "时间": 80}[k]]
    return out

def find_earlier(n, earlier, hint):
    """在前文找 earlier 引文；先查 hint 附近 ±3 章，再从近到远全查。返回 (章号, 片段) 或 None。"""
    if len(norm(earlier)) < 6: return None
    order = []
    if hint and 0 < hint < n: order += [c for c in range(max(1, hint - 3), min(n, hint + 4))]
    order += [c for c in range(n - 1, 0, -1) if c not in order]
    for c in order:
        t = read(c)
        if t:
            r = fuzzy_find(earlier, t, thr=0.8)
            if r: return c, r[1]
    return None

def walk_confirm(c_old, n, q_old, q_new, desc):
    """story_walk 账核实（另一车道搭的 tools/story_walk.py）。返回 (True/False/None, 说明)；None=接口未就绪。"""
    try:
        import walk_adapter as WA   # tools/walk_adapter.py → story_walk 最近一次对账
    except Exception as e:
        return None, f"story_walk 不可用（{type(e).__name__}），仅文本核实"
    fn = WA.confirm
    try:
        ok, why = fn(c_old, n, q_old, q_new, desc)
        return bool(ok), str(why)[:120]
    except Exception as e:
        return None, f"story_walk.confirm 出错：{type(e).__name__}"

def enqueue(n, items, text):
    os.makedirs(REPAIR, exist_ok=True)
    p = os.path.join(REPAIR, f"{n:03d}.json")
    d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"n": n, "reason": ""}
    old = str(d.get("reason", ""))
    if PREFIX in old: old = old.split(PREFIX, 1)[0].rstrip("｜")
    lines = [PREFIX + f"跨章问题 {len(items)} 条（原句已核对）"]
    for x in items:
        lines.append(f"【{x['kind']}】“{x['quote']}”（对照第{x['earlier_ch']}章“{x['earlier'][:40]}”）→ {x['desc']}；改法：{x['fix']}")
    note = "\n".join(lines)[:2400]
    d.update(n=n, reason=note + (f"｜原队列：{old}" if old else ""), at=now(), rq=0, reader_fp=fp(text))
    open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False) + "\n")
    with open(QTXT, "a", encoding="utf-8") as f: f.write(f"第{n}章：{PREFIX}{'；'.join(x['kind'] + '：' + x['desc'] for x in items)[:200]}\n")

def write_report(st):
    chs = st.get("chapters", {})
    done = sorted(int(k) for k in chs)
    L = [f"# 通读读者报告 · 《大唐》（{now()} 北京时间，tools/full_reader.py 生成）", "",
         f"- 已读到第 {st.get('upto', 0)} 章 / 共 {st.get('total', 320)} 章；第 {st.get('pass_no', 1)} 遍；模型调用 {st.get('calls', 0)} 次",
         f"- 核实入修稿队列的跨章问题章：{len(st.get('enqueued', {}))}；丢弃的无原文问题：{sum(chs[k].get('dropped', 0) for k in chs)} 条",
         "- 体验类问题（读不懂/拖沓/想弃书）只记在这里给总编看，不自动修；矛盾/重复类核实过的才进 待重修.txt。", ""]
    if done:
        fs = [chs[str(n)].get("follow") for n in done if isinstance(chs[str(n)].get("follow"), (int, float))]
        if fs: L.append(f"- 追读意愿均分 {sum(fs)/len(fs):.1f}；≤5 分章：{' '.join(str(n) for n in done if (chs[str(n)].get('follow') or 10) <= 5)[:400] or '无'}")
        L += ["", "## 各卷追读意愿", "", "| 卷 | 章数 | 均分 | 最低章 |", "|---|---|---|---|"]
        for i, (a, b) in enumerate(vols(), 1):
            xs = [(n, chs[str(n)].get("follow")) for n in range(a, b + 1) if str(n) in chs and isinstance(chs[str(n)].get("follow"), (int, float))]
            if xs: L.append(f"| {i} | {len(xs)} | {sum(v for _, v in xs)/len(xs):.1f} | 第{min(xs, key=lambda x: x[1])[0]}章({min(v for _, v in xs)}) |")
        L += ["", "## 逐章问题（原文已核对）", ""]
        for n in done:
            r = chs[str(n)]
            if not r.get("issues"): continue
            L.append(f"### 第{n}章 追读{r.get('follow')}｜{r.get('one_line', '')}")
            for x in r["issues"]:
                tag = "已核实→待重修" if x.get("enqueued") else ("文本核实" if x.get("verified") else "")
                L.append(f"- 【{x['kind']}】“{x['quote']}” → {x['desc']}（改法：{x['fix']}）" + (f"〔对照第{x['earlier_ch']}章；{tag}；{x.get('walk', '')}〕" if x['kind'] in HARD else ""))
            L.append("")
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    open(REPORT, "w", encoding="utf-8").write("\n".join(L) + "\n")

def commit(msg):
    paths = [os.path.relpath(p, ROOT) for p in (OUT, REPORT, REPAIR, QTXT) if os.path.exists(p)]
    subprocess.run(["git", "add", "-A", *paths], cwd=ROOT, check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode == 0: return
    subprocess.run(["git", "commit", "-qm", msg], cwd=ROOT, check=True)
    subprocess.run(["bash", "tools/safe_push.sh", "-o", "datang/work/final/reader/", "-o", "datang/work/final/reader_report.md"], cwd=ROOT, check=True)

def rewind(st):
    """修稿后重读：已读章里最早一处指纹变化 → 从它所在卷开头重读，记忆回滚到上一卷末快照。"""
    chs = st.get("chapters", {}); first = None
    for k in sorted(chs, key=int):
        t = read(int(k))
        if t is None or fp(t) != chs[k].get("fp"): first = int(k); break
    if first is None: return False
    v = vol_of(first); a = vols()[v - 1][0]
    log(f"第{first}章已改动 → 从卷{v}（第{a}章）重读")
    for k in list(chs):
        if int(k) >= a: del chs[k]
    st["upto"] = a - 1
    st["memory"] = st.get("snapshots", {}).get(str(v - 1), {}) if v > 1 else {}
    st["pass_no"] = int(st.get("pass_no", 1)) + 1
    return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", type=int, default=320); ap.add_argument("--minutes", type=int, default=330)
    ap.add_argument("--commit-each-vol", action="store_true")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    deadline = time.time() + a.minutes * 60
    os.environ.setdefault("DATANG_DEADLINE", str(int(deadline)))
    import llm as L
    st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
    if st.get("v") != VERSION: st = {"v": VERSION, "upto": 0, "memory": {}, "chapters": {}, "snapshots": {}, "enqueued": {}, "calls": 0, "pass_no": 1}
    st["total"] = a.to
    rewind(st)
    fails, unavailable = 0, None
    n = st["upto"] + 1
    while n <= a.to:
        if time.time() > deadline - 90: log("到时间，已读的保存，下轮接着读"); break
        text = read(n)
        if text is None: log(f"第{n}章不存在，停在这里"); break
        o = None
        for i in range(2):
            try:
                r = L.generate(prompt(n, text, st["memory"]) + ("" if i == 0 else "\n再次强调：只输出一个合法 JSON 对象。"), role="track", json_mode=True, deadline=deadline, tag=f"reader_{n}")
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                unavailable = str(e); break
            st["calls"] = st.get("calls", 0) + 1
            o = parse_json(r["text"])
            if o: o["_model"] = r.get("model"); break
            log(f"第{n}章 JSON 解析失败（第{i + 1}次）：{r['text'][:100]!r}")
        if unavailable: log(f"免费模型不可用：{unavailable}"); break
        if not o:
            fails += 1
            if fails >= 3: log("连续 3 章 JSON 失败，停"); break
            continue
        fails = 0
        kept, dropped, hard = [], 0, []
        for x in (o.get("issues") or [])[:6]:
            if not isinstance(x, dict): continue
            k = str(x.get("kind", "")).strip()
            if k not in KINDS: continue
            hit = fuzzy_find(str(x.get("quote", "")), text)
            if not hit: dropped += 1; continue
            it = {"kind": k, "quote": hit[1][:80], "desc": str(x.get("desc", ""))[:80], "fix": str(x.get("fix", ""))[:80],
                  "earlier": str(x.get("earlier", ""))[:80], "earlier_ch": 0, "verified": False}
            if k in HARD:
                try: hint = int(x.get("earlier_ch") or 0)
                except (TypeError, ValueError): hint = 0
                e = find_earlier(n, it["earlier"], hint)
                if e:
                    it.update(earlier_ch=e[0], earlier=e[1][:80], verified=True)
                    ok, why = walk_confirm(e[0], n, e[1], hit[1], it["desc"])
                    it["walk"] = why
                    if ok is not False: hard.append(it)   # story_walk 明确否定的不送修；未就绪时文本核实即可
            kept.append(it)
        if hard and st["enqueued"].get(str(n)) != fp(text):
            enqueue(n, hard, text); st["enqueued"][str(n)] = fp(text)
            for it in hard: it["enqueued"] = True
            log(f"第{n}章 跨章问题 {len(hard)} 条已核实送修")
        st["memory"] = clip_mem(o.get("memory") or st["memory"])
        try: follow = float(o.get("follow"))
        except (TypeError, ValueError): follow = None
        st["chapters"][str(n)] = {"fp": fp(text), "follow": follow, "issues": kept, "dropped": dropped,
                                  "one_line": str(o.get("one_line", ""))[:60], "model": o.get("_model"), "at": now()}
        st["upto"] = n
        HB.beat("full-reader", n)
        log(f"第{n}章 追读{follow}｜{o.get('_model')}｜问题{len(kept)}（丢弃{dropped}）")
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        v = vol_of(n)
        if n == vols()[v - 1][1]:
            st["snapshots"][str(v)] = dict(st["memory"])
            json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            write_report(st)
            if a.commit_each_vol: commit(f"通读读者 大唐 读完卷{v}（第{n}章）")
        n += 1
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    write_report(st)
    if unavailable or fails >= 3:
        log(f"未读完：停在第{st['upto']}章（已读的已保存，重跑接着读）"); sys.exit(2)

if __name__ == "__main__":
    main()
