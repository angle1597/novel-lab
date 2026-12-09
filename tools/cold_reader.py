#!/usr/bin/env python3
"""冷读者逐章终审（2026-12-10，借 long-novel-writer 冷读 / Trama“只认带原文的问题”的思路，自写）。
免费模型以番茄男频读者身份冷读一章（不给前文，只给本章正文和本章细纲），审五项：清晰度、追读、番茄适配、主角主动性、本章兑现。
硬规矩（脚本核对，不信模型自报）：
  - 每个问题必须带逐字原文引用，脚本去空白标点后核对引文确在本章正文里，找不到的整条丢弃（计入 dropped）。
  - 必须给出本章“目标/阻碍/转折/小兑现/追读钩子”五个原句，每句都要核对在正文里；缺一项或引文对不上 → 不过。
  - 追读钩子原句必须落在正文后 30%（否则不算章末钩子 → 不过）。
  - 五项分数：任一项 <6 或均分 <7 → 不过；有核实过的“严重”问题 → 不过。
断点续跑：每章结果存 datang/work/final/cold/NNN.json（记正文指纹与提示词版本），指纹和版本不变就跳过。
不过的章：写进大唐修稿队列 datang/work/state/repair/NNN.json（reason 以“冷读者终审：”开头，review.py 会把问题单和改法交给修稿），
  并在 datang/work/review/待重修.txt 末尾追加一行；同一版正文只送修 1 次。
失败显性：免费模型全不可用 → 已完成的照存，退出码 2；有章 JSON 连续失败 → 退出码 2。
用法（仓库根目录）：LLM_PREFER=groq python3 tools/cold_reader.py --chapters 1-30,vol [--minutes 150] [--enqueue]
  --chapters：逗号分隔，“a-b”范围、单章号、“vol”=各卷首末章。"""
import argparse, datetime, hashlib, json, os, re, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DT = os.path.join(ROOT, "datang")
sys.path.insert(0, os.path.join(DT, "work"))
OUT = os.path.join(DT, "work", "final", "cold")
REPAIR = os.path.join(DT, "work", "state", "repair")
QTXT = os.path.join(DT, "work", "review", "待重修.txt")
VERSION = 1
BEATS = ["目标", "阻碍", "转折", "小兑现", "追读钩子"]
DIMS = ["清晰度", "追读", "番茄适配", "主角主动性", "本章兑现"]
DIM_MIN, MEAN_MIN, HOOK_POS = 6, 7.0, 0.7
PREFIX = "冷读者终审："
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")

def now(): return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def log(m): print(f"[{now()}] {m}", flush=True)
def norm(s): return PUNCT.sub("", s or "")
def body(t): return t.split("\n", 1)[1] if t.startswith("#") and "\n" in t else t
def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]
def ch_path(n): return os.path.join(DT, "novel", "chapters", f"第{n:03d}章.md")

def pos(quote, text, min_len=6):
    """引文在正文里的相对位置（0–1）；不在正文里返回 None。"""
    q = norm(quote); b = norm(body(text))
    if len(q) < min_len: return None
    i = b.find(q)
    return None if i < 0 else (i + len(q)) / max(1, len(b))

def outline_of(n):
    import glob
    hd = re.compile(r"^###\s*第\s*(\d+)\s*章")
    for f in sorted(glob.glob(os.path.join(DT, "novel", "outline", "vol*.md"))):
        if re.search(r"skeleton|start|end|review_queue", f): continue
        cur, buf = None, []
        for line in open(f, encoding="utf-8"):
            m = hd.match(line)
            if m:
                if cur == n: return "".join(buf).strip()
                cur, buf = int(m.group(1)), [line]; continue
            if cur == n: buf.append(line)
        if cur == n: return "".join(buf).strip()
    return ""

def vol_ends():
    import cfg
    out = []
    for a, b in cfg.VOLS: out += [a, b]
    return out

def parse_chapters(s):
    out = []
    for part in [x.strip() for x in s.split(",") if x.strip()]:
        if part == "vol": out += vol_ends()
        elif "-" in part:
            a, b = part.split("-", 1); out += list(range(int(a), int(b) + 1))
        else: out.append(int(part))
    return sorted(set(out))

def prompt(n, text, outline):
    return f"""你是番茄小说男频的老读者，每天刷几十章历史争霸、穿越爽文，挑剔、没耐心。现在冷读《大唐：陛下别撤军，臣能打到扶桑》第{n}章（不给你前文，只看这一章能不能把你留住）。
主角陆兴汉，唐初征高句丽的穿越者。
只输出一个 JSON 对象，第一个字符必须是 {{，格式：
{{"scores":{{"清晰度":1到10,"追读":1到10,"番茄适配":1到10,"主角主动性":1到10,"本章兑现":1到10}},
"beats":{{"目标":"本章主角想达成什么——逐字照抄正文里最能体现它的一句","阻碍":"挡住他的人或事——逐字照抄一句","转折":"局面翻转的那一下——逐字照抄一句","小兑现":"本章给读者的小爽点/小收获——逐字照抄一句","追读钩子":"让人想点下一章的那句——逐字照抄，应在章末附近"}},
"outline":[{{"point":"细纲要点(≤20字)","done":true或false}}],
"issues":[{{"dim":"清晰度|追读|番茄适配|主角主动性|本章兑现","severity":"严重|一般","quote":"出问题的原句，逐字照抄8–40字","problem":"读者视角的问题(≤30字)","fix":"具体改法(≤40字)"}}],
"one_line":"读完这一章的真实感受(≤30字)"}}
评分口径：
- 清晰度：第一次读也知道谁在哪、要干什么、为什么；人名、官职、地名不乱。
- 追读：读完想不想立刻点下一章。
- 番茄适配：节奏快、冲突早、一句一段好读，开头 300 字内有事发生，不水、不说教、不堆设定。
- 主角主动性：是陆兴汉自己拿主意、出手、承担后果，还是被推着走、别人替他解决。
- 本章兑现：本章有没有交付一个看得见的小结果（打赢、拿到、识破、升官、救下……），而不是全在铺垫。
规矩：
- beats 五项每项都必须是正文里一字不差的原句；这一章确实没有的，就填空字符串 ""，不要编，不要概括。
- issues 最多 6 条，只写真问题，quote 必须逐字照抄正文原句；没有问题就给空数组。
- 分数要狠：普通网文水平给 6，签约后能留住读者给 8，爆款水准才给 9 以上。
【本章细纲】
{outline or "（无）"}
【第{n}章正文】
{body(text)}"""

def parse_json(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict) and "scores" in o: return o
            except Exception: continue
    return None

def judge(n, text, o):
    """脚本核对：引文、五要素、钩子位置、分数门槛。返回结论 dict。"""
    sc = {}
    for d in DIMS:
        try: sc[d] = float((o.get("scores") or {}).get(d))
        except (TypeError, ValueError): sc[d] = None
    beats, why = {}, []
    for b in BEATS:
        q = str((o.get("beats") or {}).get(b) or "").strip()
        p = pos(q, text) if q else None
        beats[b] = {"quote": q[:120], "found": p is not None, "pos": round(p, 3) if p is not None else None}
        if not q: why.append(f"缺“{b}”")
        elif p is None: why.append(f"“{b}”引文不在正文里（按缺项算）")
    h = beats["追读钩子"]
    if h["found"] and h["pos"] < HOOK_POS: why.append(f"追读钩子不在章末（位于全章 {int(h['pos'] * 100)}% 处）")
    kept, dropped = [], 0
    for x in o.get("issues") or []:
        if not isinstance(x, dict): continue
        if pos(str(x.get("quote", "")), text) is None: dropped += 1; continue
        kept.append({k: str(x.get(k, ""))[:120] for k in ("dim", "severity", "quote", "problem", "fix")})
    vals = [v for v in sc.values() if v is not None]
    if len(vals) < len(DIMS): why.append("五项分数不全")
    else:
        lows = [f"{d}{int(v)}" for d, v in sc.items() if v < DIM_MIN]
        if lows: why.append("低分项：" + "、".join(lows))
        mean = sum(vals) / len(vals)
        if mean < MEAN_MIN: why.append(f"均分 {mean:.1f} < {MEAN_MIN}")
    sev = [x for x in kept if x["severity"] == "严重"]
    if sev: why.append(f"严重问题 {len(sev)} 条")
    miss = [str(x.get("point", ""))[:30] for x in (o.get("outline") or []) if isinstance(x, dict) and x.get("done") in (False, "false", "否")]
    return {"pass": not why, "why": why, "scores": sc, "beats": beats, "issues": kept, "dropped": dropped,
            "outline_miss": miss, "one_line": str(o.get("one_line", ""))[:60]}

def fix_note(n, r):
    parts = [PREFIX + "；".join(r["why"])]
    for b in BEATS:
        if not r["beats"][b]["found"]: parts.append(f"【补{b}】本章缺能落到原句的“{b}”，按细纲补一处具体场面" + ("（放在章末最后几段）" if b == "追读钩子" else ""))
    if r["beats"]["追读钩子"]["found"] and r["beats"]["追读钩子"]["pos"] < HOOK_POS:
        parts.append("【钩子后移】章末停在一个具体动作、一句台词或刚冒出的新情况上，不写远眺、命运、暗流")
    for x in r["issues"]:
        parts.append(f"【{x['dim']}·{x['severity']}】“{x['quote']}” → {x['problem']}；改法：{x['fix']}")
    if r["outline_miss"]: parts.append("【细纲未兑现】" + "、".join(r["outline_miss"][:5]))
    return "\n".join(parts)[:2600]

def enqueue(n, r, text):
    os.makedirs(REPAIR, exist_ok=True)
    p = os.path.join(REPAIR, f"{n:03d}.json")
    d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"n": n, "reason": ""}
    old = str(d.get("reason", ""))
    if PREFIX in old: old = old.split(PREFIX, 1)[0].rstrip("｜")
    note = fix_note(n, r)
    d.update(n=n, reason=note + (f"｜原队列：{old}" if old else ""), at=now(), rq=0, cold_fp=fp(text))
    open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False) + "\n")
    with open(QTXT, "a", encoding="utf-8") as f: f.write(f"第{n}章：{PREFIX}{'；'.join(r['why'])[:200]}\n")

def write_report(todo, results, failed):
    L = [f"# 冷读者逐章终审 · 《大唐》（{now()} 北京时间，tools/cold_reader.py 生成）", "",
         f"- 门槛：五要素（{'/'.join(BEATS)}）都要有正文原句；钩子在后 {int((1 - HOOK_POS) * 100)}%；任一项 <{DIM_MIN} 或均分 <{MEAN_MIN} 或有严重问题 → 不过。问题引文不在正文里的整条丢弃。",
         f"- 本批 {len(todo)} 章：已审 {len(results)}，通过 {sum(r['pass'] for r in results.values())}，不过 {sum(not r['pass'] for r in results.values())}，未完成 {len(failed)}" + (f"（{' '.join(map(str, failed[:30]))}）" if failed else ""),
         f"- 丢弃的无原文问题：{sum(r['dropped'] for r in results.values())} 条", "",
         "| 章 | 结论 | 清晰 | 追读 | 番茄 | 主动 | 兑现 | 原因 |", "|---|---|---|---|---|---|---|---|"]
    for n in sorted(results):
        r = results[n]; s = r["scores"]
        L.append(f"| {n} | {'过' if r['pass'] else '**不过**'} | " + " | ".join("-" if s.get(d) is None else str(int(s[d])) for d in DIMS) + f" | {'；'.join(r['why'])[:80]} |")
    open(os.path.join(OUT, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chapters", default="1-30,vol"); ap.add_argument("--minutes", type=int, default=150)
    ap.add_argument("--enqueue", action="store_true")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    deadline = time.time() + a.minutes * 60
    os.environ.setdefault("DATANG_DEADLINE", str(int(deadline)))
    import llm as L
    todo = parse_chapters(a.chapters); results, failed, unavailable = {}, [], None
    for n in todo:
        if not os.path.exists(ch_path(n)): log(f"第{n}章不存在"); failed.append(n); continue
        text = open(ch_path(n), encoding="utf-8").read()
        sp = os.path.join(OUT, f"{n:03d}.json")
        old = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
        if old.get("fp") == fp(text) and old.get("v") == VERSION and "result" in old:
            results[n] = old["result"]   # 断点续跑
            if a.enqueue and not old["result"]["pass"] and old.get("enqueued_fp") != fp(text):
                enqueue(n, old["result"], text); old["enqueued_fp"] = fp(text)
                json.dump(old, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); log(f"第{n}章 不过（沿用已审结果），已送修")
            continue
        if unavailable or time.time() > deadline - 60: failed.append(n); continue
        o = None
        for i in range(2):
            try:
                r = L.generate(prompt(n, text, outline_of(n)) + ("" if i == 0 else "\n再次强调：只输出一个合法 JSON 对象。"), role="track", json_mode=True, deadline=deadline, tag=f"cold_{n}")
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                unavailable = str(e); log(f"免费模型不可用：{e}"); break
            o = parse_json(r["text"])
            if o: o["_model"] = r.get("model"); break
            log(f"第{n}章 JSON 解析失败（第{i + 1}次）：{r['text'][:100]!r}")
        if not o: failed.append(n); continue
        res = judge(n, text, o); res["model"] = o.get("_model"); results[n] = res
        rec = {"n": n, "fp": fp(text), "v": VERSION, "at": now(), "result": res}
        if a.enqueue and not res["pass"] and old.get("enqueued_fp") != fp(text):
            enqueue(n, res, text); rec["enqueued_fp"] = fp(text); log(f"第{n}章 不过，已送修：{'；'.join(res['why'])}")
        elif old.get("enqueued_fp"): rec["enqueued_fp"] = old["enqueued_fp"]
        json.dump(rec, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log(f"第{n}章 {'过' if res['pass'] else '不过'}｜{res['model']}｜{res['scores']}｜丢弃无原文问题 {res['dropped']}")
    write_report(todo, results, failed)
    if unavailable or failed:
        log(f"未完成 {len(failed)} 章：{failed}" + (f"；模型不可用：{unavailable}" if unavailable else "") + "（已完成的已保存，重跑接着审）")
        sys.exit(2)

if __name__ == "__main__":
    main()
