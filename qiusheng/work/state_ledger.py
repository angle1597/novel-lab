#!/usr/bin/env python3
"""qiusheng 状态先行（2026-12-10，用户 03:59 同意；设计见 research/状态先行设计.md）。
结构化状态账放在 qiusheng/state/：
  deltas/NNN.json   每章“状态变更”（模型抽取 + 脚本校验过的；带正文指纹 fp，正文变了才重抽）——唯一的源头
  ledger.json       快照：按章号顺序重放全部 deltas 得到（任何时候可由 build 重建，写章各卷路不写它，避免并发冲突）
  issues.json / 对账报告.md   硬规则对账结果
  repair_queue.json / 待重修.txt   有问题的章（只修这些章），fix 模式逐章处理
用法（在 qiusheng/ 下）：
  python3 work/state_ledger.py backfill [--minutes M]     从已有正文按章顺序回填（已抽且指纹没变的跳过）
  python3 work/state_ledger.py reconcile [--enqueue]      重放 + 硬规则对账（纯代码，不调模型），--enqueue 把问题写进修稿队列
  python3 work/state_ledger.py fix [--max K] [--minutes M]  逐章修队列里的章（只改出问题的句子），过原门禁 + 状态校验才收
  python3 work/state_ledger.py slice N                    打印第 N 章写前状态切片（调试）
写章流程（autowrite.py）import 本模块：slice_for(n, outline) 进提示；gate_state(n, text) 抽变更+校验；save_delta(n, d) 合法才落账。
硬规则（代码判，模型只抽取）：引文必须在正文里；死人（或已退场未回归的人）不能有动作台词；故事内天数不倒流；
设施等级/员工数减少须有损坏、报废、离园、死亡等事件；资源骤减须有支出事件；一次性事件不重演；没被告知的人不能说出秘密。
退出码：0 正常；3 模型不可用；4 推送失败。离线自测：QS_STATE_FAKE=<目录，放 NNN.json 假抽取> QS_NO_PUSH=1 QS_STATE_DIR=/tmp/x。"""
import argparse, copy, hashlib, json, os, re, subprocess, sys, time, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N = lambda p: os.path.join(ROOT, p)
CFG = json.load(open(N("book.json"), encoding="utf-8"))
HERO = CFG["protagonist"]
SD = os.getenv("QS_STATE_DIR") or N("state")
CHDIR = os.getenv("QS_CHDIR") or N("novel/chapters")
FACS = CFG["state"]["facilities"]; RES = CFG["state"]["resources"]
ALT = os.getenv("QS_STATE_FAMILY", "gemini,groq,modelscope")   # 抽取走异族（写手首选 Z.ai GLM；qiusheng 链里 gemini 只有 Gemma）
HARD = ["死人出场", "退场复出", "时间倒流", "等级倒退", "人数骤减", "数值骤变", "事件重演", "知情越界"]

def now(): return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
def log(m):
    line = f"[{now()}] {m}"; print(line, flush=True)
    os.makedirs(SD, exist_ok=True); open(os.path.join(SD, "state.log"), "a", encoding="utf-8").write(line + "\n")
def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]
PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》【】\[\]…—\-·,.;:?!\"'~～*#]+")
def norm(s): return PUNCT.sub("", s or "")
def body(t): return t.split("\n", 1)[-1] if t.startswith("#") else t
def verify(q, text, min_len=6):
    q = norm(q)
    return len(q) >= min_len and q in norm(text)
def jload(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except (FileNotFoundError, ValueError): return d
def jsave(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(o, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

CN = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
def cn2i(s):
    s = (s or "").strip()
    if not s: return None
    if s.isdigit(): return int(s)
    tot = sec = cur = 0
    for c in s:
        if c in CN: cur = CN[c]
        elif c == "十": sec += (cur or 1) * 10; cur = 0
        elif c == "百": sec += (cur or 1) * 100; cur = 0
        elif c == "千": sec += (cur or 1) * 1000; cur = 0
        elif c == "万": tot += (sec + cur) * 10000; sec = cur = 0
        else: return None
    return tot + sec + cur
NUM = r"([0-9]+|[零〇一二两三四五六七八九十百千万]+)"

def chapters():
    return sorted(int(m.group(1)) for f in os.listdir(CHDIR) for m in [re.fullmatch(r"第(\d{3})章\.md", f)] if m)
def text_of(n): return open(os.path.join(CHDIR, f"第{n:03d}章.md"), encoding="utf-8").read()
def dpath(n): return os.path.join(SD, "deltas", f"{n:03d}.json")

# ---------------- 状态与重放 ----------------
def empty():
    st = CFG["state"]
    return {"upto": 0, "day": 0, "day_at": 0,
            "people": {HERO: {"status": "在场", "where": "青禾乐园", "injury": "", "at": 0}},
            "facilities": {f: {"level": st["start_levels"].get(f, 0), "state": "正常", "at": 0} for f in FACS},
            "resources": {r: {"value": st["start_resources"].get(r, 0), "at": 0} for r in RES},
            "staff": {"value": st.get("start_staff", 1), "at": 0},
            "items": {}, "events": {}, "foreshadow": {}, "secrets": {}}

TELL = re.compile(r"告诉|告知|说给|透露|讲了|讲给|交代|坦白|解释|听说|听到|听见|偷听|得知|知道了|看到|看见|发现|转告|汇报|报告|提醒|问清")
FAKE_TELL = re.compile(r"早就知道|早知道|门儿清|我知道|心里有数|瞒不过")
def real_reveal(r):
    """被告知必须真有告知/得知动作；“这事我早就知道”之类是自称知情，不算告知。"""
    q = r.get("quote") or ""
    return bool(TELL.search(q)) and not FAKE_TELL.search(q)

def apply(S, n, d):
    """把第 n 章的合法变更并进状态（只并已核对过引文的条目）。"""
    S["upto"] = n
    if isinstance(d.get("day"), int) and d["day"] >= S["day"]: S["day"], S["day_at"] = d["day"], n
    for p in d.get("people") or []:
        nm = p.get("name") or ""
        if len(nm) < 2: continue
        cur = S["people"].setdefault(nm, {"status": "在场", "where": "", "injury": "", "at": n})
        st = p.get("status") or ""
        if st == "返回": st = "在场"
        if st in ("在场", "离园", "失踪", "死亡", "重伤"):
            if not (cur["status"] == "死亡" and st != "死亡"): cur["status"] = "在场" if st == "重伤" else st
            if st == "重伤": cur["injury"] = p.get("injury") or "重伤"
        if p.get("where"): cur["where"] = p["where"]
        if p.get("injury") is not None and st != "重伤": cur["injury"] = p.get("injury") or cur.get("injury", "")
        cur["at"] = n
    for f in d.get("facilities") or []:
        nm = f.get("name")
        if nm not in S["facilities"]: continue
        cur = S["facilities"][nm]
        if isinstance(f.get("level"), int): cur["level"] = f["level"]
        if f.get("state") in ("正常", "损坏", "报废", "修好"): cur["state"] = "正常" if f["state"] == "修好" else f["state"]
        cur["at"] = n
    for r in d.get("resources") or []:
        nm = r.get("name")
        if nm in S["resources"] and isinstance(r.get("value"), (int, float)): S["resources"][nm] = {"value": r["value"], "at": n}
    if isinstance((d.get("staff") or {}).get("value"), int): S["staff"] = {"value": d["staff"]["value"], "at": n}
    for it in d.get("items") or []:
        if it.get("name"): S["items"][it["name"]] = {"holder": it.get("holder", ""), "state": it.get("state", ""), "at": n}
    for e in d.get("events") or []:
        if e.get("once") and e.get("name") and e["name"] not in S["events"]:
            S["events"][e["name"]] = {"n": n, "keys": [k for k in e.get("keys") or [] if k][:5], "quote": e.get("quote", "")}
    for f in d.get("foreshadow_new") or []:
        q = f.get("quote") or ""
        if q: S["foreshadow"][f"F{n:03d}-{len(S['foreshadow'])+1}"] = {"n": n, "quote": q, "status": "open"}
    for f in d.get("foreshadow_closed") or []:
        fid = f.get("id")
        if fid in S["foreshadow"]: S["foreshadow"][fid].update(status="closed", closed_at=n)
    for s in d.get("secrets_new") or []:
        if s.get("content"):
            sid = f"S{n:03d}-{len(S['secrets'])+1}"
            S["secrets"][sid] = {"n": n, "content": s["content"], "keys": [k for k in s.get("keys") or [] if k][:5],
                                 "known_by": sorted(set([x for x in s.get("known_by") or [] if x] + [HERO]))}
    for r in d.get("reveals") or []:
        if not real_reveal(r): continue
        sid = r.get("secret")
        if sid in S["secrets"]: S["secrets"][sid]["known_by"] = sorted(set(S["secrets"][sid]["known_by"]) | set(r.get("to") or []))
    return S

def replay(upto=None, overrides=None):
    """按章号重放 deltas 到 upto（含）。overrides={n: delta} 测评时用埋错章的抽取替换。"""
    S = empty(); dd = os.path.join(SD, "deltas")
    ns = set(int(f[:3]) for f in os.listdir(dd) if re.fullmatch(r"\d{3}\.json", f)) if os.path.isdir(dd) else set()
    for n in sorted(ns | set((overrides or {}).keys())):
        if upto is not None and n > upto: break
        d = (overrides or {}).get(n) or jload(dpath(n), None)
        if d: apply(S, n, d)
    return S

# ---------------- 写前切片 ----------------
def slice_for(n, outline="", S=None):
    """第 n 章写前塞进提示的状态切片：时间、人物存亡位置伤势（细纲提到的人带知情边界）、设施资源、相关物品、一次性事件、未回收伏笔原句。"""
    S = S or replay(n - 1)
    ol = outline or ""
    L = [f"【状态账切片（截至第{S['upto']}章，以此为准，正文不得与之矛盾）】",
         f"- 故事内时间：荒潮第{S['day']}天（第{S['day_at']}章）；本章只能等于或晚于这一天，回忆要写明“那天/当时”。"]
    dead = [k for k, v in S["people"].items() if v["status"] == "死亡"]
    gone = [k for k, v in S["people"].items() if v["status"] in ("离园", "失踪")]
    L.append("- 已死亡（不得有任何动作、台词，只能被回忆提到）：" + ("、".join(dead) or "无"))
    L.append("- 已离园/失踪（要出场必须先写清回来的过程）：" + ("、".join(f"{k}（第{S['people'][k]['at']}章）" for k in gone) or "无"))
    here = [k for k, v in S["people"].items() if v["status"] == "在场" and (k == HERO or k in ol)][:12]
    for k in here:
        v = S["people"][k]
        knows = [s["content"][:30] for s in S["secrets"].values() if k in s["known_by"]][:5]
        L.append(f"- {k}：{v.get('where') or '位置未记'}；伤势：{v.get('injury') or '无'}" + (f"；已知：{'；'.join(knows)}" if knows and k != HERO else ""))
    sec = [s for s in S["secrets"].values() if any(x in ol for x in s["keys"]) or len(S["secrets"]) <= 8][:8]
    for s in sec: L.append(f"- 秘密“{s['content'][:40]}”只有这些人知道：{'、'.join(s['known_by'])}；别人说出口前必须先写被告知。")
    L.append("- 设施等级：" + "、".join(f"{f}{v['level']}级" + ("（" + v["state"] + "）" if v["state"] != "正常" else "") for f, v in S["facilities"].items() if v["level"] or v["state"] != "正常"))
    L.append("- 资源（最近一次正文记数）：" + "、".join(f"{r}{v['value']}" for r, v in S["resources"].items()) + f"；员工{S['staff']['value']}人。数字减少必须写清用在哪。")
    its = [f"{k}（{v['holder']}，{v['state']}）" for k, v in S["items"].items() if k in ol][:8]
    if its: L.append("- 相关物品：" + "、".join(its))
    ev = list(S["events"].items())
    rel = [x for x in ev if any(k and k in ol for k in x[1]["keys"])] + ev[-10:]
    seen = set(); evs = []
    for k, v in rel:
        if k not in seen: seen.add(k); evs.append(f"{k}（第{v['n']}章）")
    L.append("- 已发生的一次性事件（不得再当新鲜事写一遍）：" + ("；".join(evs[:18]) or "无"))
    fo = [f"{fid}“{v['quote'][:50]}”（第{v['n']}章）" for fid, v in S["foreshadow"].items() if v["status"] == "open"][-10:]
    L.append("- 未回收伏笔原句（可回收，回收时写清；不得写成与原句矛盾）：" + ("；".join(fo) or "无"))
    return "\n".join(L)

# ---------------- 抽取（异族模型） ----------------
def extract_prompt(n, text, S, why=""):
    people = "、".join(f"{k}({v['status']})" for k, v in S["people"].items())
    secs = "；".join(f"{sid}:{s['content'][:30]}(知情:{'/'.join(s['known_by'])})" for sid, s in S["secrets"].items()) or "无"
    fos = "；".join(f"{fid}:{v['quote'][:30]}" for fid, v in S["foreshadow"].items() if v["status"] == "open") or "无"
    evs = "；".join(list(S["events"])[-25:]) or "无"
    return f"""你是小说连续性编辑。读第{n}章正文，抽取本章发生的“状态变更”，只输出一个 JSON 对象（第一个字符是 {{），不要解释。
规则：每条都必须带 quote，quote 是从正文原样复制的连续 8–30 字（不改字、不加字）；正文没写的不要编；没有就给空数组或 null。控制篇幅：people、acts 各≤8条，facilities、resources 各≤6条，items、events、foreshadow_new、secrets_new 各≤3条，不输出思考过程。
本书设施只有：{'、'.join(FACS)}；资源只有：{'、'.join(RES)}。
【本章之前的状态】荒潮第{S['day']}天；人物：{people}
已有秘密：{secs}
未回收伏笔：{fos}
已发生一次性事件：{evs}
【输出格式】
{{"day": 本章故事内是荒潮第几天（整数，正文没写就按上文推断，推断不了 null）, "day_quote": "写明天数的原句或空",
 "people": [{{"name":"人名","status":"在场/离园/失踪/死亡/重伤/返回","where":"所在位置","injury":"伤势或空","quote":""}}]  // 只写本章状态有变化或首次出场的人
 "acts": [{{"name":"人名","quote":"他本人在本章说话或做动作的原句"}}]  // 本章亲自说话或行动的具名人物，每人一条
 "facilities": [{{"name":"设施名","level":等级整数或null,"state":"正常/损坏/报废/修好","quote":""}}],
 "resources": [{{"name":"资源名","value":正文写明的当前存量数字或null,"change":本章增减数字或null,"why":"增减原因，没写就空","quote":""}}],
 "staff": {{"value": 员工总数或null, "quote": ""}},
 "items": [{{"name":"关键物品","holder":"在谁手里","state":"状态","quote":""}}],
 "events": [{{"name":"一次性事件，≤20字","keys":["2–4个能认出这件事的关键词"],"once":true,"quote":""}}],  // 只写本章真正发生、全书只该发生一次的事（首次试乘、某设施首次升到某级、某人入园/离园、某次交易成交等）；如果它和“已发生一次性事件”里某件是同一件事，name 照抄那件的名字
 "foreshadow_new": [{{"quote":"埋下伏笔的原句"}}],
 "foreshadow_closed": [{{"id":"上面未回收伏笔的编号","quote":"回收的原句"}}],
 "secrets_new": [{{"content":"只有部分人知道的事实","keys":["2–4个关键词"],"known_by":["知情人"],"quote":""}}],
 "reveals": [{{"secret":"已有秘密编号","to":["新知情人"],"quote":"被告知的原句"}}],
 "uses_knowledge": [{{"who":"人名","secret":"已有秘密编号","quote":"他说出或用到这个秘密的原句"}}]}}
{('【上次抽取被退回：' + why + '】') if why else ''}
【第{n}章正文】
{body(text)}"""

def parse_json(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict): return o
            except ValueError:
                continue
    return None

def call_llm(prompt, tag):
    if os.getenv("QS_STATE_FAKE"):
        n = int(re.search(r"(\d+)", tag).group(1)); return json.dumps(jload(os.path.join(os.getenv("QS_STATE_FAKE"), f"{n:03d}.json"), {}), ensure_ascii=False)
    sys.path.insert(0, N("work")); import llm as L
    old = os.environ.get("LLM_PREFER"); os.environ["LLM_PREFER"] = ALT
    try:
        dl = min(float(os.getenv("QS_DEADLINE") or time.time() + 3600), time.time() + 60 * int(os.getenv("QS_CALL_MINUTES", "30")))
        r = None
        for i in range(2):
            try: r = L.generate(prompt + ("" if not i else "\n只输出一个合法 JSON 对象。"), role="track", json_mode=True, deadline=dl, tag=tag)
            except L.LLMUnavailable as e:
                log(f"模型不可用 {tag}：{e}"); sys.exit(3)
            if r.get("finish") != "MAX_TOKENS": log(f"抽取 {tag} {r['model']}"); return r["text"]
        return r["text"]
    finally:
        if old is None: os.environ.pop("LLM_PREFER", None)
        else: os.environ["LLM_PREFER"] = old

def clean(d, text):
    """丢掉引文对不上原文的条目（防模型编造），返回 (干净的变更, 被丢条目说明)。"""
    bad = []; day = d.get("day")
    if isinstance(day, str): day = cn2i(day)
    out = {"day": day if isinstance(day, int) else None, "day_quote": d.get("day_quote") or ""}
    if out["day_quote"] and not verify(out["day_quote"], text, 4): out["day_quote"] = ""
    for k in ("people", "acts", "facilities", "resources", "items", "events", "foreshadow_new", "foreshadow_closed", "secrets_new", "reveals", "uses_knowledge"):
        keep = []
        for x in d.get(k) or []:
            if not isinstance(x, dict): continue
            if verify(x.get("quote", ""), text): keep.append(x)
            else: bad.append(f"{k}:{str(x.get('name') or x.get('content') or x.get('who') or '')[:10]} 引文不在正文“{str(x.get('quote') or '')[:20]}”")
        out[k] = keep
    for r in out["resources"]:
        for f in ("value", "change"):
            if isinstance(r.get(f), str): r[f] = cn2i(r[f].lstrip("+-")) if r[f] else None
    for f in out["facilities"]:
        if isinstance(f.get("level"), str): f["level"] = cn2i(f["level"])
    st = d.get("staff") or {}
    if isinstance(st, dict) and isinstance(st.get("value"), str): st["value"] = cn2i(st["value"])
    out["staff"] = st if isinstance(st, dict) and isinstance(st.get("value"), int) and verify(st.get("quote", ""), text) else {}
    return out, bad

def extract(n, text, S, why=""):
    d = parse_json(call_llm(extract_prompt(n, text, S, why), f"state_{n:03d}"))
    if d is None: return None, ["输出不是 JSON"]
    return clean(d, text)

# ---------------- 硬规则 ----------------
SPEAK = r"(?:说|道|问|喊|叫|骂|笑|答|嚷|吼|嘟囔|点头|摇头|走|跑|站|蹲|坐|抬|伸手|拿|递|拍|冲|挤|推|拉|扛|拧|接过|转身|回头|开口|挥手|凑|看了|盯着|探|搁|把)"
NOT_NOW = re.compile(r"想起|回想|记得|回忆|当初|那时|那天|当时|曾经|生前|遗物|遗照|照片|梦|如果|要是|假如|名字|名单|墓|坟|纪念|以前|从前|之前|若是|倘若|悼")
RES_RE = re.compile("(" + "|".join(RES) + r")[^。！？\n“”，]{0,8}?(?:只剩下|只剩|还剩下|还剩|剩下|剩了|剩|还有|只有|存量|库存|共有)(?:了)?" + NUM + r"(?![半成部点些])")
DAY_RE = re.compile(r"荒潮(?:降临|爆发)?(?:后|以来)?的?第" + NUM + r"天|今天是第" + NUM + r"天")
DAY_RE2 = re.compile(r"荒潮[^。！？\n]{0,14}?(?:过去|过了)(?:了)?" + NUM + r"天")
BACK_RE = re.compile(r"回来|回到|归来|返回|回园|进园|入园|走进园|找回|救回|带回|赶回|回了|重新进|又进了|折返|回乐园")
SPEND_OK = lambda old, ch, v: isinstance(ch, (int, float)) and abs(old + ch - v) <= max(2, abs(old) * 0.2)
def nums_of(s): return re.findall(r"[0-9]+|[一二两三四五六七八九十]+级", s or "")
def diff_event(a, b):
    """两个事件名明显不是同一件：数字/等级不同、提到的设施不同、入/离方向相反。"""
    if nums_of(a) and nums_of(b) and nums_of(a) != nums_of(b): return True
    fa = {f for f in FACS if f in a}; fb = {f for f in FACS if f in b}
    if fa and fb and not (fa & fb): return True
    if (("入" in a or "进" in a) and "离" in b) or (("入" in b or "进" in b) and "离" in a): return True
    return False
DAY_NOT = re.compile(r"日期|合同|签|约定|起算|开始算|那会儿|那天|那时|当时|想起|回想|记得|以前|之前|曾|到第|等到|撑到|熬到|再过|之后|以后|还有|前的|那一天|回忆|计划|预计")

def sents(t): return [x for x in re.split(r"(?<=[。！？!?])|\n", body(t)) if x and x.strip()]
def paras(t): return [x for x in body(t).split("\n") if x.strip()]

def acts_of(name, text):
    """name 在本章亲自说话/动作的原句（排除回忆、假设、只提名字）。"""
    out = []
    for p in paras(text):
        if name not in p: continue
        for s in re.split(r"(?<=[。！？!?])", p):
            if name not in s or NOT_NOW.search(s): continue
            i = s.find(name); tail = s[i + len(name): i + len(name) + 8]
            if tail.startswith(("的", "们", "那", "这")): continue
            if re.match(r"[^。！？“”]{0,6}?" + SPEAK, tail) or re.match(r"\s*[：:]\s*“", tail) or re.search("”[^。“]{0,4}" + re.escape(name) + r"(?:说|道|问|喊)", s):
                out.append(s.strip()[:40])
    return out

def bigr(s): s = norm(s); return {s[i:i+2] for i in range(len(s) - 1)}
def sim(a, b):
    A, B = bigr(a), bigr(b)
    return len(A & B) / max(1, min(len(A), len(B)))

def check_chapter(n, text, d, S):
    """第 n 章对照“本章前状态 S”的硬规则问题列表；每条 {n,kind,desc,quote}。纯代码，不调模型。"""
    P = []
    def add(kind, desc, quote): P.append({"n": n, "kind": kind, "desc": desc, "quote": re.sub(r"\s+", "", quote or "")[:60]})
    d = d or {}
    has = lambda k: d.get(k) or []
    # 1 死人出场 / 退场复出：模型 acts + 代码正文扫描，两路任一命中
    back = {p.get("name") for p in has("people") if p.get("status") in ("返回", "在场")
            and (BACK_RE.search(p.get("quote") or "") or any(p.get("name", "") in s and BACK_RE.search(s) for s in sents(text)))}
    for nm, v in S["people"].items():
        if v["status"] not in ("死亡", "离园", "失踪") or len(nm) < 2: continue
        q = [a.get("quote") for a in has("acts") if a.get("name") == nm] + acts_of(nm, text)
        if not q: continue
        if v["status"] == "死亡": add("死人出场", f"{nm}第{v['at']}章已死，本章又有动作/台词", q[0])
        elif nm not in back: add("退场复出", f"{nm}第{v['at']}章已{v['status']}，本章没写回来就出场", q[0])
    # 2 时间倒流
    days = []
    for s in sents(text):
        for m in DAY_RE.finditer(s):
            v = cn2i(m.group(1) or m.group(2) or "")
            if v is not None and not DAY_NOT.search(s): days.append((v, s.strip()[:40]))
        for m in DAY_RE2.finditer(s):
            v = cn2i(m.group(1) or "")
            if v is not None and not re.search(r"那会儿|那天|那时|当时|想起|回想|记得|以前|曾|等到|撑到|熬到|再过|计划|预计", s): days.append((v, s.strip()[:40]))
    if d.get("day") is not None and d.get("day_quote"):
        ctx = next((x for x in sents(text) if norm(d["day_quote"])[:8] in norm(x)), d["day_quote"])
        if not DAY_NOT.search(ctx): days.append((d["day"], d["day_quote"]))
    for v, q in days:
        if v < S["day"] - 1: add("时间倒流", f"前文第{S['day_at']}章已是荒潮第{S['day']}天，本章写成第{v}天", q); break
    # 3 等级倒退（设施等级只升不降，除非本章写了损坏/报废/降级）
    broke = {f.get("name") for f in has("facilities") if f.get("state") in ("损坏", "报废")}
    for f in FACS:
        lv = S["facilities"][f]["level"]
        if lv <= 0 or S["facilities"][f]["state"] == "报废": continue
        cand = [(x.get("level"), x.get("quote")) for x in has("facilities") if x.get("name") == f and isinstance(x.get("level"), int)]
        for m in re.finditer(re.escape(f) + r"[^。！？\n“”，]{0,8}?" + NUM + r"\s*级", body(text)):
            cand.append((cn2i(m.group(1)), m.group(0)))
        for v, q in cand:
            if v is not None and v < lv and f not in broke and not re.search(re.escape(f) + r"[^。]{0,12}(?:报废|降级|塌|烧毁|拆)", text):
                add("等级倒退", f"{f}第{S['facilities'][f]['at']}章已是{lv}级，本章写成{v}级且没有损坏/降级事件", q); break
    # 4 人数骤减（员工减少须有人离园/失踪/死亡）
    sv = (d.get("staff") or {}).get("value")
    if isinstance(sv, int) and sv < S["staff"]["value"] and S["staff"]["at"] > 0:
        lost = [p for p in has("people") if p.get("status") in ("离园", "失踪", "死亡")]
        if len(lost) < S["staff"]["value"] - sv - 1: add("人数骤减", f"员工从{S['staff']['value']}人变成{sv}人，本章只交代了{len(lost)}人离开", d["staff"].get("quote"))
    # 5 数值骤变（资源存量骤减须有支出事件）
    whych = {}   # 模型说的支出：只有“旧存量+本章增减≈新存量”时才算交代了去向
    for r in has("resources"):
        # 写明存量的那条（value 有数）里的 change 多是模型倒推的，不算支出交代；只算单独写支出的条目
        if (r.get("why") or "").strip() and isinstance(r.get("change"), (int, float)) and r["change"] < 0 and not isinstance(r.get("value"), (int, float)):
            whych[r.get("name")] = whych.get(r.get("name"), 0) + r["change"]
    cand = [(r.get("name"), r.get("value"), r.get("quote")) for r in has("resources") if isinstance(r.get("value"), (int, float))]
    for s in sents(text):
        if NOT_NOW.search(s): continue
        for m in RES_RE.finditer(s): cand.append((m.group(1), cn2i(m.group(2)), s.strip()[:40]))
    seen = set()
    for nm, v, q in cand:
        if nm not in S["resources"]: continue
        old = S["resources"][nm]["value"]
        if nm in seen or v is None or not isinstance(old, (int, float)) or S["resources"][nm]["at"] == 0: continue
        if nm in whych and SPEND_OK(old, whych[nm], v): continue
        if old - v >= 8 and v < old * 0.4 and not re.search(re.escape(nm) + r"[^。]{0,15}(?:用掉|用了|花了|耗|扣|交出|换|送|分给|运走|被抢|丢|烧|淹|坏)", text):
            seen.add(nm); add("数值骤变", f"{nm}第{S['resources'][nm]['at']}章记为{old}，本章变成{v}，没写用在哪", q)
    # 6 事件重演：模型认定本章发生的一次性事件与前文同名/关键词重合；或正文几乎原样复述前文一次性事件
    for e in has("events"):
        if not e.get("once"): continue
        for k, v in S["events"].items():
            ks = [x for x in v["keys"] if x]; ek = [x for x in e.get("keys") or [] if x]
            ov = len(set(ks) & set(ek))
            if e.get("name") != k and diff_event(e.get("name", ""), k): continue
            if e.get("name") == k or sim(e.get("name", ""), k) >= 0.7 or (ks and ek and ov >= max(2, min(len(ks), len(ek)) - 1)):
                add("事件重演", f"“{e.get('name')}”与第{v['n']}章“{k}”是同一件一次性事件", e.get("quote")); break
    for k, v in S["events"].items():   # 正文把前文一次性事件的名字原样当成“此刻发生”写
        if len(norm(k)) < 4 or diff_event(k, k + "x") : continue
        for s in sents(text):
            if norm(k) in norm(s) and not NOT_NOW.search(s) and not re.search(r"之后|以后|过后|后[，,]|上次|那次|上回|那回|又一次|再次|跟.{0,4}一样|像.{0,6}那样|没.{0,2}再|别再|防止|万一|准备|计划|如果|担心|怕", s):
                add("事件重演", f"第{v['n']}章已发生的“{k}”又被当成本章新发生的事写了一遍", s.strip()); break
    for k, v in S["events"].items():
        oq = norm(v.get("quote", ""))
        if len(oq) < 10: continue
        for s in sents(text):
            if len(norm(s)) >= max(8, len(oq) * 0.6) and not NOT_NOW.search(s) and sim(s, oq) >= 0.75:
                add("事件重演", f"正文几乎原样又写了一遍第{v['n']}章的“{k}”", s.strip()); break
    # 7 知情越界：不在知情名单、本章也没被告知的人说出秘密
    told = {(r.get("secret"), t) for r in has("reveals") if real_reveal(r) for t in r.get("to") or []}
    for u in has("uses_knowledge"):
        s = S["secrets"].get(u.get("secret"))
        if s and u.get("who") not in s["known_by"] and (u.get("secret"), u.get("who")) not in told:
            add("知情越界", f"{u.get('who')}不在“{s['content'][:20]}”的知情人里，本章也没被告知", u.get("quote"))
    for sid, s in S["secrets"].items():
        ks = [x for x in s["keys"] if x]
        if not ks: continue
        need = 1 if len(ks) == 1 else 2
        for p in paras(text):
            hit = False
            for m in re.finditer(r"“([^”]{4,})”", p):
                cov = len(bigr(s["content"]) & bigr(m.group(1))) / max(1, len(bigr(s["content"])))
                if sum(k in m.group(1) for k in ks) < need and cov < 0.7: continue
                pre = p[:m.start()][-14:] + p[m.end():m.end() + 8]
                who = [nm for nm in S["people"] if len(nm) >= 2 and nm in pre and nm not in s["known_by"] and (sid, nm) not in told]
                if who: add("知情越界", f"{who[0]}不在“{s['content'][:20]}”的知情人里，却说出了它", m.group(0)); hit = True; break
            if hit: break
    out, k = [], set()
    for x in P:
        key = (x["kind"], norm(x["quote"])[:16])
        if key not in k: k.add(key); out.append(x)
    return out

def reconcile(overrides=None, texts=None):
    """重放全部章：每章先对照“本章前状态”查硬规则，再并入。返回 (问题, 最终状态)。纯代码。"""
    S = empty(); P = []
    for n in sorted(set(chapters()) | set((overrides or {}).keys())):
        d = (overrides or {}).get(n) or jload(dpath(n), None)
        t = (texts or {}).get(n) or (text_of(n) if os.path.exists(os.path.join(CHDIR, f"第{n:03d}章.md")) else "")
        if not t: continue
        P += check_chapter(n, t, d, S)
        if d: apply(S, n, d)
    return P, S

# ---------------- 写章时的状态闸门 ----------------
def gate_state(n, text, S=None):
    """抽本章状态变更并校验。返回 (delta 或 None, 问题列表[str], 是否正文问题)。
    引文对不上的条目丢掉（≥3 条算抽取不合格，需重抽）；硬规则问题算正文问题（打回改稿）。"""
    S = S or replay(n - 1)
    d, bad = extract(n, text, S)
    if d is None: return None, bad, False
    if len(bad) >= 3: return None, [f"抽取引文对不上 {len(bad)} 条：" + "；".join(bad[:3])], False
    P = check_chapter(n, text, d, S)
    if P: return d, [f"{x['kind']}：{x['desc']}｜原句“{x['quote'][:30]}”" for x in P], True
    return d, [], False

def save_delta(n, d, text):
    d = dict(d); d["fp"] = fp(text); d["n"] = n; d["at"] = now()
    jsave(dpath(n), d)

def build():
    S = replay(); S["built_at"] = now(); jsave(os.path.join(SD, "ledger.json"), S); return S

# ---------------- 回填 ----------------
def push(msg, own=()):
    if os.getenv("QS_NO_PUSH"): return
    args = ["bash", os.path.join(os.path.dirname(ROOT), "tools", "safe_push.sh"), "-m", f"qiusheng {msg}"]
    for o in own: args += ["-o", o]
    r = subprocess.run(args + ["--", "."], cwd=ROOT)
    if r.returncode != 0: log(f"推送失败：{msg}"); sys.exit(4)

def _skip(n, why):
    p = os.path.join(SD, "skipped.json"); s = jload(p, {}); s[str(n)] = why; jsave(p, s)

def backfill(minutes):
    t0 = time.time(); done = 0
    for n in chapters():
        t = text_of(n); old = jload(dpath(n), None)
        if old and old.get("fp") == fp(t): continue
        if minutes and time.time() - t0 > minutes * 60: log("到时间，回填交给下一轮"); break
        S = replay(n - 1)
        d, bad = extract(n, t, S)
        if d is None:
            d, bad = extract(n, t, S, "上次输出不是合法 JSON")
            if d is None: log(f"第{n}章抽取两次都不是 JSON，记入 skipped.json"); _skip(n, "抽取失败"); continue
        d["dropped"] = bad[:20]; save_delta(n, d, t); done += 1
        log(f"第{n}章回填：人物{len(d['people'])} 动作{len(d['acts'])} 设施{len(d['facilities'])} 资源{len(d['resources'])} 事件{len(d['events'])} 伏笔{len(d['foreshadow_new'])} 秘密{len(d['secrets_new'])}，丢弃引文不符{len(bad)}条")
        if done % 5 == 0: build(); push(f"状态账回填到第{n}章", ["state/"])
    build()
    left = [n for n in chapters() if (jload(dpath(n), {}) or {}).get("fp") != fp(text_of(n))]
    log(f"回填结束：本轮新抽{done}章，仍缺{len(left)}章{left[:10]}")
    return left

def write_reconcile(P, enqueue):
    hard = [x for x in P if x["kind"] in HARD]
    jsave(os.path.join(SD, "issues.json"), {"at": now(), "count": len(hard), "issues": hard})
    by = {}
    for x in hard: by[x["kind"]] = by.get(x["kind"], 0) + 1
    L = [f"# 游乐园状态账硬规则对账（{now()} 北京时间，work/state_ledger.py reconcile）", "",
         f"- 章数：{len(chapters())}；已回填：{len([n for n in chapters() if os.path.exists(dpath(n))])}；问题 {len(hard)} 条：" + ("、".join(f"{k}{v}" for k, v in by.items()) or "无"), ""]
    L += [f"- 第{x['n']}章 {x['kind']}：{x['desc']}｜“{x['quote'][:40]}”" for x in sorted(hard, key=lambda y: y["n"])] or ["- 无"]
    open(os.path.join(SD, "对账报告.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    if enqueue:
        q = jload(os.path.join(SD, "repair_queue.json"), {"items": {}})
        cur = {f"{x['kind']}：{x['desc']}｜原句“{x['quote']}”" for x in hard}
        for k, it in q["items"].items():   # 规则改过后不再成立的旧问题清掉，免得拿误报去改正文
            if it["status"] == "待修":
                it["issues"] = [i for i in it["issues"] if i in cur]
                if not it["issues"]: it["status"] = "已消失"
        for x in hard:
            it = q["items"].setdefault(str(x["n"]), {"issues": [], "tries": 0, "status": "待修"})
            line = f"{x['kind']}：{x['desc']}｜原句“{x['quote']}”"
            if line not in it["issues"]:
                it["issues"].append(line)
                if it["status"] in ("已修", "已消失"): it["status"] = "待修"
        jsave(os.path.join(SD, "repair_queue.json"), q)
        open(os.path.join(SD, "待重修.txt"), "w", encoding="utf-8").write(
            "".join(f"{k} {v['status']} 已试{v['tries']}次：{'；'.join(v['issues'])[:300]}\n" for k, v in sorted(q["items"].items(), key=lambda y: int(y[0]))))
    return hard

# ---------------- 修稿（只改出问题的章） ----------------
def fix(maxn, minutes):
    sys.path.insert(0, N("work")); import autowrite as AW
    q = jload(os.path.join(SD, "repair_queue.json"), {"items": {}}); t0 = time.time(); did = 0
    for k in sorted(q["items"], key=int):
        it = q["items"][k]; n = int(k)
        if it["status"] != "待修" or did >= maxn: continue
        if minutes and time.time() - t0 > minutes * 60: break
        if os.path.exists(N("STOP")): log("STOP"); break
        path = os.path.join(CHDIR, f"第{n:03d}章.md"); orig = open(path, encoding="utf-8").read()
        title = re.match(r"#\s*第\s*\d+\s*章\s*(.*)", orig).group(1).strip()
        probs = list(it["issues"]); ok = False
        tmp = N(f"work/tmp/state_fix_{n:03d}.md"); os.makedirs(os.path.dirname(tmp), exist_ok=True)
        for r in range(3):
            it["tries"] += 1
            p = f"""下面是本书第{n}章定稿和状态账对账查出的硬伤。只改出问题的句子（删掉或改写成与状态账一致），其余一字不动，输出完整章节，第一行仍是“# 第{n}章 {title}”。不要说明，不用英文，不写“瞬间”，对话用全角“”。
{slice_for(n)}
【硬伤】
""" + "\n".join("- " + x for x in probs) + f"\n【当前章节】\n{orig}"
            new = AW.gen_gated(p, f"state_fix{n}_{r}", n, title)
            if not new: probs = it["issues"] + ["上次输出没过输出门"]; continue
            open(tmp, "w", encoding="utf-8").write(new)
            g = AW._gates_ok(tmp, n)
            if g: probs = it["issues"] + ["上次改稿没过原门禁：" + "；".join(x[:30] for x in g[:4])]; continue
            d, sp, _ = gate_state(n, new)
            if d is None or sp: probs = it["issues"] + sp[:4]; continue
            open(path, "w", encoding="utf-8").write(new); save_delta(n, d, new); ok = True; break
        it["status"] = "已修" if ok else "待精修"; it["fp"] = fp(open(path, encoding="utf-8").read()); did += 1
        jsave(os.path.join(SD, "repair_queue.json"), q)
        if not ok: open(N("work/待精修.state.txt"), "a", encoding="utf-8").write(f"{n} 状态硬伤3次没修好（正文未动）：{'；'.join(it['issues'])[:200]}\n")
        log(f"第{n}章状态修稿：{'已修' if ok else '3次不过，标待精修（正文不动）'}")
        push(f"第{n}章状态修稿 {'已修' if ok else '待精修'}", ["state/", f"novel/chapters/第{n:03d}章.md", "work/待精修.state.txt"])
    return did

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["backfill", "reconcile", "fix", "slice", "build"])
    ap.add_argument("n", nargs="?", type=int); ap.add_argument("--minutes", type=int, default=0); ap.add_argument("--max", type=int, default=20)
    ap.add_argument("--enqueue", action="store_true")
    a = ap.parse_args()
    if a.minutes: os.environ["QS_DEADLINE"] = str(time.time() + (a.minutes + (45 if a.cmd == "fix" else 0)) * 60)   # fix：到点不再开新章，已开的章多给45分钟收尾
    if a.cmd == "backfill":
        left = backfill(a.minutes)
        if left and not a.minutes: sys.exit(f"回填后仍缺 {len(left)} 章：{left[:10]}")
        return
    if a.cmd == "reconcile":
        P, S = reconcile(); build(); h = write_reconcile(P, a.enqueue); print(f"硬规则问题 {len(h)} 条"); return
    if a.cmd == "fix": print(f"处理 {fix(a.max, a.minutes)} 章"); return
    if a.cmd == "build": build(); return
    print(slice_for(a.n or 1))

if __name__ == "__main__":
    main()
