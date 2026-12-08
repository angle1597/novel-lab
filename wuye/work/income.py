#!/usr/bin/env python3
"""wuye 阳寿账本回填修正（2026-12-08，用户批准）。在 wuye/ 下运行：python3 work/income.py [--minutes 300]
问题：骨架账本全书净扣 1658.8 个月，开书只有 600 个月，第201章起余额为负。
做法：新设定“违规业主被规则扣掉的阳寿归物业（沈一）”，作为可数的收入（facts.md 每章 income 条目），带代价和限制：
  来路不正，必须登记来源规则编号才算数；同一违规者只入账一次；单笔/单章有上限；累计入账每跨一条线，几章内必有一次对账/追索（扣回一部分、带出新对手）。
本脚本只做流程和校验，设定、账目来源、细纲句子全部由免费模型生成（Hark 不写内容）：
  1 bible   模型写设定集新节“### 4. 违规扣寿归物业”，插在“## 五、人物卡”之前（只加这一节，不动别处）
  2 ledger  第 from_chapter–320 章每 10 章一批：模型按细纲给每章挑违规者、来源规则、入账月数、对账/追索；
            ledger.validate_income 机械校验 + 脚本算的余额底线（往后看大额花费）；不过带问题重来，最多 4 次，仍不过显性失败（退出码2）
  3 outline 有入账/对账的章，模型给细纲补一行“- 阳寿入账：…”；细纲里写“余额为负”之类与新账本冲突的句子由模型改写
  4 enqueue 已定稿章：有入账/对账，或正文阳寿数字/负余额与新账本不符 → 进复核修稿队列 work/review/fixq.json；待修草稿重新给修稿次数
状态 work/income_state.json（可续跑）。日志 work/income.log。"""
import argparse, json, os, re, sys, time, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
import ledger as LG
import qc
import queue_status as QS

IC = A.CFG["ledger"]["income"]; START = A.CFG["ledger"]["start_lifespan_months"]
SP = A.N("work/income_state.json")
MARK = "<!-- INCOME_RULE -->"
TRIES = 4

def st_load():
    try: return json.load(open(SP, encoding="utf-8"))
    except Exception: return {}

def st_save(s): json.dump(s, open(SP, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def parse_json(out, kind):
    m = list(re.finditer(r"```json\s*(.*?)```", out or "", re.S))
    raws = [m[-1].group(1)] if m else []
    i, j = (out or "").find(kind[0]), (out or "").rfind(kind[1])
    if i >= 0 and j > i: raws.append(out[i:j + 1])
    for raw in raws:
        for t in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
            try: return json.loads(t)
            except Exception: pass
    return None

def bible_section():
    s = A.rd("novel/01-设定集.md")
    i = s.find(MARK)
    if i < 0: return ""
    j = s.find("\n## ", i)
    return s[i:j if j > 0 else len(s)].replace(MARK, "").strip()

# ---------- 1 设定集 ----------
def bible():
    if bible_section(): A.log("设定集已有违规扣寿归物业一节，跳过"); return
    s = A.rd("novel/01-设定集.md")
    sec4 = s[s.find("## 四、"): s.find("## 五、")]
    p = f"""你是番茄男频{A.GENRE}的总编。本书阳寿账超支，需要给设定集“四、代价机制”加一节新设定，标题固定为“### 4. 违规扣寿归物业”，只输出这一节（标题+正文，300–700字），不要别的。
新设定的核心（用户已定，必须写进去）：违规业主被规则扣掉的阳寿，归物业（{A.HERO}）所有，可以回填成{A.HERO}的阳寿，是一笔可数的收入。
但它必须有代价和限制，下面这些是账本脚本机械执行的硬约束，设定里要给出故事层面的理由，数字照写：
- 从第{IC['from_chapter']}章（第六卷开卷）起才入账：{A.HERO}在这时第一次发现/学会把被扣的阳寿收进物业账（写清他是怎么发现的，一句话）
- 来路不正：每一笔都必须登记到物业寿账上，写明违规者、违反的通知编号、扣了多少，不登记就不算数、收不进来
- 同一个违规者只能入账一次（不能养着同一户反复收割）；单笔最多{IC['per_entry_max']}个月，一章合计最多{IC['per_chapter_max']}个月
- 累计每入账{IC['audit_every']}个月，{IC['audit_within']}章之内必有一次“对账/追索”：有人或有东西来查这本寿账、要回一部分（至少{IC['clawback_min']}个月），并带出新的麻烦或对手（由你设计是谁，要与设定集已有的鬼物业、鬼业委会、执笔人、规则破坏者体系相容，或新设一个，但不写系统、不写神佛）
- 它和“3. 公章与阳寿的赚取”里的罚金回收是一回事的加强版，不得与之矛盾；收来的阳寿有一种具体的不适或副作用（身体或心理上的，写一个具体可拍的症状），{A.HERO}嘴毒心软、爱算账，会为收不收某一笔犹豫
- 账面余额全书始终大于0，但常年紧巴巴，不许写成越收越富
红线：{A.CFG['redlines']}
不要书名，不出现“系统”“积分”“宿主”。
【现有“四、代价机制”】
{sec4}"""
    for t in range(TRIES):
        out = A.strip_title(A.llm(p, f"bible_income_{t}") or "").strip()
        out = re.sub(r"^```\w*|```$", "", out, flags=re.M).strip()
        if not out.startswith("### 4"):
            k = out.find("### 4"); out = out[k:] if k >= 0 else out
        P = []
        if not out.startswith("### 4. 违规扣寿归物业"): P.append("第一行必须是“### 4. 违规扣寿归物业”")
        for kw in ("登记", "对账", "一次"):
            if kw not in out: P.append(f"没写到“{kw}”的限制")
        if not (250 <= len(out) <= 1200): P.append(f"长度{len(out)}字，要300–700字")
        if re.search(r"系统|积分|宿主|^## ", out, re.M): P.append("出现系统/积分/宿主或二级标题")
        if not P:
            s = A.rd("novel/01-设定集.md"); k = s.find("## 五、")
            s = s[:k].rstrip() + "\n\n" + MARK + "\n" + out + "\n\n" + s[k:]
            A.wr("novel/01-设定集.md", s); A.log("设定集新增“违规扣寿归物业”一节"); A.push("设定集 新增违规扣寿归物业（账本回填）"); return
        A.log(f"设定集新节第{t+1}次不合格：{'；'.join(P)}")
        p += "\n\n【上一次被退回】" + "；".join(P)
    A.log("设定集新节 4 次都不合格，停止"); sys.exit(2)

# ---------- 2 账本 ----------
def net0(e):
    return LG.chapter_cost(e) + LG.num(e.get("penalty_months")) - LG.num(e.get("earned_months"))

def plan(L):
    """need[n]：第n章后余额至少要多少，往后每章最多入账 per_chapter_max 也不会跌破底线；target[n]：紧张曲线（book.json income.curve）与 need 取大。"""
    last = A.LAST; need = {last: IC["floor"]}
    for n in range(last, IC["from_chapter"] - 1, -1):
        need[n - 1] = max(IC["floor"], need[n] + net0(L["chapters"].get(str(n), {})) - IC["per_chapter_max"])
    pts = IC["curve"]
    def curve(n):
        for (a, va), (b, vb) in zip(pts, pts[1:]):
            if a <= n <= b: return va + (vb - va) * (n - a) / (b - a)
        return pts[-1][1]
    target = {n: min(IC["ceiling"] - 5, max(curve(n), need[n] + 4)) for n in range(IC["from_chapter"] - 1, last + 1)}
    return need, target

def used_sources(L, before):
    return [str(x.get("from")) for k, e in sorted(L["chapters"].items(), key=lambda kv: int(kv[0])) if int(k) < before for x in e.get("income") or []]

def audit_status(L, upto):
    cum = 0; lines = 0; due = []
    for n in range(1, upto + 1):
        e = L["chapters"].get(str(n)) or {}
        if e.get("audit") and LG.num(e.get("clawback_months")) >= IC["clawback_min"] and due: due.pop(0)
        cum += LG.income(e)
        while cum >= (lines + 1) * IC["audit_every"]: lines += 1; due.append(n)
    return cum, lines, due

def active_rules(L, n):
    return [f"{k}「{v['text'][:22]}」({v['scope']})" for k, v in sorted(L["rules"].items(), key=lambda kv: int(kv[0][1:]))
            if int(v["chapter"]) <= n and not (v.get("ended") and int(v["ended"]) < n)]

def batch_prompt(L, s, e, need, target):
    bal = START - LG.totals(L, s - 1)
    cum, lines, due = audit_status(L, s - 1)
    nxt = (lines + 1) * IC["audit_every"]
    rows = []; run = bal
    for n in range(s, e + 1):
        en = L["chapters"].get(str(n), {}); x0 = net0(en); run_t = target[n]
        sug = max(0.0, min(IC["per_chapter_max"], x0 - (run - run_t)))
        run = run - x0 + sug
        rules = "；".join(f"{r.get('id')}（{r.get('scope')}，花{LG.num(r.get('cost_months')):g}月）" for r in en.get("new_rules") or []) or "无新通知"
        rows.append(f"#### 第{n}章｜本章花费：{rules}；反噬{LG.num(en.get('penalty_months')):g}月、回填{LG.num(en.get('earned_months')):g}月 → 不入账时本章净扣{x0:g}月\n"
                    f"脚本建议：本章入账约{sug:.0f}个月（可上下浮动，单章≤{IC['per_chapter_max']}），章后余额目标约{run_t:.0f}个月、硬底线{need[n]:.0f}个月\n"
                    f"细纲：{(A.outline_of(n) or A.skel_row(n) or '（缺）')[:1100]}")
    first = s == IC["from_chapter"]
    return f"""你是本书（{A.GENRE}）的账房编辑。按新设定“违规扣寿归物业”，给第{s}–{e}章逐章记“违规扣寿入账”。只输出一个 ```json 代码块。
{A.ANTI_COPY}
【新设定（必须遵守）】
{bible_section()}
【硬约束（脚本机械校验，不过就退回）】
- 每笔入账：from=违规者（具体人名/户号/诡异名，全书不得重复，已入账过的见下）、rule=他违反的那条通知编号（必须是下面“本章生效的通知”里的编号）、months=你估的数（最终入账数由脚本按余额曲线定，单笔≤{IC['per_entry_max']}）、how=一句话：他怎么违规、被扣、{A.HERO}怎么登记入账（how 里不写任何数字）
- 脚本建议入账多的章（尤其大额花费的前一两章）要安排足够的违规者（每笔最多{IC['per_entry_max']}个月，需要30个月以上的章至少2笔）；建议入账为0的章可以不入账
- 违规者优先用本章细纲里本来就因违规被罚/被清理的人或诡异；细纲里没有的，可以安排一个与本章事件相容的小违规者（会补进细纲），但不改剧情走向
- 一章可以0笔也可以多笔，合计≤{IC['per_chapter_max']}个月；{'本章（第%d章）是全书第一次入账，按新设定写清他第一次发现、第一次登记' % s if first else ''}
- 对账/追索：截至第{s-1}章累计入账{cum:.1f}个月，下一条线是{nxt}个月；{('已经跨线、必须在第%d章（含）之前安排一次对账/追索' % (due[0] + IC['audit_within'])) if due else '本批一旦累计跨过这条线，跨线后' + str(IC['audit_within']) + '章内必须安排一次对账/追索'}：在那一章写 audit=一句话（谁来查账、带出什么新麻烦，不写数字），clawback_months 填{IC['clawback_min']}（脚本定数）；对账不要放在大额花费的那一章或它前一章
- 余额：第{s-1}章后余额{bal:.1f}个月。每章后余额 = 上章余额 − 不入账时净扣 − 扣回 + 入账，必须 ≥ 硬底线、≤ {IC['ceiling']}；尽量贴近目标（要紧张：长期紧巴巴，但不许跌到0以下）
【已入账过的违规者（不得重复）】{'、'.join(used_sources(L, s)) or '无'}
【本批生效的通知（只能用这些编号）】{'；'.join(active_rules(L, e))}
【逐章】
{chr(10).join(rows)}
输出格式（每章一个对象，第{s}到第{e}章一章不缺；没有入账就 income 为 []）：
```json
[{{"n":{s},"income":[{{"from":"违规者","rule":"R0xx","months":12,"how":"一句话"}}],"audit":"","clawback_months":0}}]
```"""

def fit(L, s, e, upd, need, target):
    """2026-12-08 第一次跑在第271–280章卡死（模型算不对余额）：数额改由脚本定。模型只给违规者、来源规则、经过（how 不写数字）和对账事件；
    脚本按紧张曲线 target 与硬底线 need 逐章定入账数（单笔/单章上限内，均分到本章各笔，取整月），有对账的章扣回取下限。"""
    bal = START - LG.totals(L, s - 1)
    for n in range(s, e + 1):
        u = upd.get(n)
        if not isinstance(u, dict): continue
        inc = [x for x in (u.get("income") or []) if isinstance(x, dict) and str(x.get("from", "")).strip()]
        for x in inc: x["how"] = re.sub(r"[，,、]?\s*(?:入账|回填|扣回|扣了|扣掉)?\s*\d+(?:\.\d+)?\s*个?(?:月|年|天)", "", str(x.get("how", ""))).strip("，, ")
        claw = 0.0
        if str(u.get("audit") or "").strip(): claw = float(min(36, max(IC["clawback_min"], round(LG.num(u.get("clawback_months"))))))
        u["clawback_months"] = claw
        base = net0(L["chapters"].get(str(n), {})) + claw
        want = max(0.0, base - (bal - target[n]), base - (bal - need[n]))
        got = min(want, IC["per_chapter_max"], IC["per_entry_max"] * len(inc), IC["ceiling"] - bal + base)
        got = max(0, int(-(-got // 1)))   # 取整月（向上）
        k = len(inc)
        for i, x in enumerate(inc): x["months"] = got // k + (1 if i < got % k else 0) if k else 0
        u["income"] = inc
        bal = bal - base + got
    return upd

def ledger_step(stt, deadline):
    L = LG.load(A.FACTS)
    if L["upto"] < A.LAST: A.log(f"账本只到第{L['upto']}章，骨架未完，先不做"); sys.exit(2)
    need, target = plan(L)
    s = max(IC["from_chapter"], stt.get("ledger_upto", 0) + 1)
    while s <= A.LAST:
        if time.time() > deadline: A.log("到时间，下轮续跑"); return False
        e = min(A.LAST, s + 9)
        L = LG.load(A.FACTS); base = batch_prompt(L, s, e, need, target); extra = ""; ok = False
        for t in range(TRIES):
            data = parse_json(A.llm(base + extra, f"ledger_income_{s}_{t}"), "[]")
            if isinstance(data, dict): data = data.get("chapters") or data.get("ledger") or [data]
            upd = {}
            for x in data or []:
                try: upd[int(x.get("n"))] = x
                except Exception: pass
            P = [f"缺第{n}章" for n in range(s, e + 1) if n not in upd] if data else ["没有解析出 JSON 数组"]
            if not P:
                upd = fit(L, s, e, upd, need, target)
                P, L2 = LG.validate_income(L, A.CFG, s, e, upd)
                for n in range(s, e + 1):
                    b = START - LG.totals(L2, n)
                    if b < need[n] - 1e-6 and b >= IC["floor"]: P.append(f"第{n}章后余额{b:.1f}个月，低于硬底线{need[n]:.0f}（后面有大额花费，现在不多入账以后就会跌破）")
                if not P:
                    LG.save(A.FACTS, L2, A.CFG); stt["ledger_upto"] = e; st_save(stt)
                    A.log(f"入账 第{s}–{e}章 通过：本批入账{sum(LG.income(L2['chapters'][str(n)]) for n in range(s, e+1)):.1f}月，第{e}章后余额{START-LG.totals(L2, e):.1f}月")
                    A.push(f"账本回填 第{s}–{e}章"); ok = True; break
            A.log(f"入账 第{s}–{e}章 第{t+1}次不合格：" + "；".join(P)[:600])
            extra = "\n\n【上一次被退回，问题如下，这次必须全部改掉】\n- " + "\n- ".join(P[:15])
        if not ok:
            A.log(f"入账 第{s}–{e}章 {TRIES} 次不合格，显性失败"); A.push(f"账本回填 第{s}章起失败"); sys.exit(2)
        s = e + 1
    return True

# ---------- 3 细纲 ----------
BAD_LINE = re.compile(r"阳寿[^\n]{0,30}(?:为负|负数|负的|透支到|(?<![\d\w])[-－]\s*\d)|余额为负|(?<![\d\w])[-－]\s*\d+(?:\.\d+)?\s*个月")

def outline_file_of(n):
    for src in ("novel/03-细纲.md", f"novel/outline/vol{A.vol_of(n)}.md"):
        s = A.rd(src)
        m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|^## |\Z)", s, re.S | re.M)
        if m: return src, m.group(0)
    return None, None

def outline_step(stt, deadline):
    L = LG.load(A.FACTS)
    s = max(IC["from_chapter"], stt.get("outline_upto", 0) + 1)
    while s <= A.LAST:
        if time.time() > deadline: A.log("到时间，下轮续跑"); return False
        e = min(A.LAST, s + 9); items = {}
        for n in range(s, e + 1):
            src, blk = outline_file_of(n)
            if not blk or "- 阳寿入账：" in blk: continue
            en = L["chapters"].get(str(n), {})
            bad = [l for l in blk.splitlines() if BAD_LINE.search(l)]
            if en.get("income") or en.get("audit") or bad:
                items[n] = {"账目": {"income": en.get("income") or [], "audit": en.get("audit", ""), "clawback_months": en.get("clawback_months", 0)},
                            "章后余额": round(START - LG.totals(L, n), 1), "要改的细纲句": bad, "细纲": blk[:900]}
        if items:
            p = f"""你是本书的主笔。新设定“违规扣寿归物业”已经定稿（见下），账本已重算。给下面每章细纲补一行入账说明，并改写与新账本冲突的句子。只输出一个 ```json 代码块。
【新设定】\n{bible_section()}
规则：line=一句话（30–80字），写本章谁违反哪条通知被扣、{A.HERO}登记入账多少（数字只用账目里的）；有 audit 的写清对账/追索是谁、扣回多少、带出什么新麻烦；本章没有入账和对账就写空字符串。
fix=把“要改的细纲句”逐句改写成与新账本一致的句子（键是原句原文，值是新句；不再出现负余额，余额只用“章后余额”这个数或只写他感到的代价），其余意思不变。
不写书名，不出现系统、积分、宿主。
{A.ANTI_COPY}
【各章】\n{json.dumps(items, ensure_ascii=False, indent=1)}
输出：```json
{{"第N章的N": {{"line": "…", "fix": {{"原句": "新句"}}}}}}
```"""
            done = False
            for t in range(TRIES):
                o = parse_json(A.llm(p, f"detail_income_{s}_{t}"), "{}")
                if not isinstance(o, dict): A.log(f"细纲入账行 第{s}–{e}章 第{t+1}次 JSON 解析失败"); continue
                P = []
                for n in items:
                    v = o.get(str(n)) or {}
                    if not isinstance(v, dict): P.append(f"第{n}章格式不对"); continue
                    if (items[n]["账目"]["income"] or items[n]["账目"]["audit"]) and len(str(v.get("line") or "")) < 15: P.append(f"第{n}章缺入账行")
                    for old in items[n]["要改的细纲句"]:
                        nv = str((v.get("fix") or {}).get(old) or "")
                        if not nv or BAD_LINE.search(nv): P.append(f"第{n}章冲突句没改好：{old[:30]}")
                    if re.search(r"系统|积分|宿主", json.dumps(v, ensure_ascii=False)): P.append(f"第{n}章出现禁用词")
                if P:
                    A.log(f"细纲入账行 第{s}–{e}章 第{t+1}次不合格：" + "；".join(P)[:400]); p += "\n\n【上一次被退回】" + "；".join(P[:10]); continue
                for n in items:
                    v = o[str(n)]; src, blk = outline_file_of(n); nb = blk
                    for old, nv in (v.get("fix") or {}).items():
                        if old in items[n]["要改的细纲句"]: nb = nb.replace(old, str(nv), 1)
                    line = str(v.get("line") or "").strip().lstrip("- ").replace("\n", " ")
                    if line:
                        nb = nb.rstrip("\n") + f"\n- 阳寿入账：{line}\n" + ("\n" if blk.endswith("\n\n") else "")
                    whole = A.rd(src); A.wr(src, whole.replace(blk, nb, 1))
                done = True; break
            if not done: A.log(f"细纲入账行 第{s}–{e}章 {TRIES} 次不合格，显性失败"); A.push(f"细纲入账行 第{s}章起失败"); sys.exit(2)
            A.log(f"细纲入账行 第{s}–{e}章 补{len(items)}章"); A.push(f"细纲入账行 第{s}–{e}章")
        stt["outline_upto"] = e; st_save(stt); s = e + 1
    return True

# ---------- 4 进修稿队列 ----------
def enqueue_step(stt):
    L = LG.load(A.FACTS); fin = dft = 0
    for n in range(IC["from_chapter"], A.LAST + 1):
        en = L["chapters"].get(str(n), {}); ch = A.N(f"novel/chapters/第{n:03d}章.md"); dr = A.N(f"work/repair/第{n:03d}章.md")
        why = []
        if en.get("income") or en.get("audit"): why.append("账本新增违规扣寿入账/对账：在本章原有违规被罚的情节处补一两句登记入账（谁、违反哪条、入账多少），有对账的写出对账/追索")
        if os.path.exists(ch):
            t = open(ch, encoding="utf-8").read()
            li = qc.ledger_issues(t, n, L) + qc.neg_issues(t)
            if li: why.append("正文阳寿数字与新账本不符：" + "；".join(li)[:300])
            if re.search(r"阳寿[^。\n]{0,20}(?:余额|还剩|剩下|剩余)|(?:余额|还剩|剩下|剩余)[^。\n]{0,12}阳寿", t): why.append("正文提到阳寿余额：改成新账本的章后余额（或只写身体上的代价）")
            if why:
                QS.fixq_add(n, "按新阳寿账本修稿（2026-12-08 违规扣寿归物业）：" + "；".join(why) + "。本章阳寿账：" + A.ledger_brief(n)); fin += 1
        elif os.path.exists(dr):
            QS.fixq_add(n, "按新阳寿账本修稿（草稿）：" + A.ledger_brief(n), draft=True); dft += 1
    stt["enqueued"] = {"final": fin, "drafts": dft, "at": f"{datetime.datetime.utcnow():%m-%d %H:%M} UTC"}; st_save(stt)
    A.log(f"进修稿队列：定稿章{fin}章，待修草稿{dft}章"); A.push(f"账本回填后 {fin} 章定稿+{dft} 章草稿进修稿队列")

def curve_report():
    L = LG.load(A.FACTS); b = [(n, START - LG.totals(L, n)) for n in range(0, A.LAST + 1)]
    lo = min(b[1:], key=lambda x: x[1]); inc, claw = LG.income_totals(L)
    r = f"开书{START}月；最低点第{lo[0]}章后{lo[1]:.1f}月；结尾第{A.LAST}章后{b[-1][1]:.1f}月；累计入账{inc:.1f}月、追索扣回{claw:.1f}月；" + \
        "，".join(f"{n}:{v:.0f}" for n, v in b if n % 20 == 0)
    A.log("余额曲线：" + r); return r

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=int, default=300); a = ap.parse_args()
    A.LOG = A.N("work/income.log"); os.environ["WUYE_DEADLINE"] = str(time.time() + a.minutes * 60)
    deadline = time.time() + (a.minutes - 15) * 60
    stt = st_load()
    if os.path.exists(A.N("STOP")): A.log("STOP"); return
    bible()
    if not ledger_step(stt, deadline): A.push("账本回填 进行中"); return
    if not outline_step(stt, deadline): A.push("细纲入账行 进行中"); return
    if not stt.get("enqueued"): enqueue_step(stt)
    stt["curve"] = curve_report(); stt["done"] = True; st_save(stt); A.push("账本回填完成")

if __name__ == "__main__":
    main()
