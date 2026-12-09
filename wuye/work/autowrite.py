#!/usr/bin/env python3
"""wuye 新书免费模型写作流水线（从 datang/work/autowrite.py 复制改造，和大唐完全独立）。在 wuye/ 下运行。
书名、章数、分卷、字数、代价表等全部读 wuye/book.json，脚本和提示词里不写死书名。
用法: python3 work/autowrite.py --outline-all [--reoutline-from N]   # 串行补细纲（带事实账本校验），并写各卷开卷卡
      python3 work/autowrite.py --vol 1 --max 40                     # 只写卷1
细纲：每批10章，带总纲本卷段+节拍、上一段结尾、事实账本 → 模型输出细纲+逐章账目 JSON
      → ledger.validate 机械检查 + 模型对照总纲复核 → 不合格带问题重生（最多3次，仍不过就停）。
写章：初稿 → 输出门（截掉章标题前内容、元文字/英文思考稿就重写）→ 体检+章间查重 → 按问题改（最多3轮）
      → 定稿立即提交 → 更新卷追踪文件再提交。git 不用 -X theirs，push 失败即退出码4。
退出码: 0 正常; 2 细纲缺失/校验不过; 3 模型全部失败; 4 push 失败。
"""
import argparse, json, os, re, subprocess, sys, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N = lambda p: os.path.join(ROOT, p)
sys.path.insert(0, os.path.join(ROOT, "work"))
import ledger as LG
import qc
CFG = json.load(open(N("book.json"), encoding="utf-8"))
BOOK = CFG["title"]; SLUG = CFG.get("slug", "wuye"); HERO = CFG["protagonist"]; GENRE = CFG["genre"]
LAST = CFG["last"]; VOLS = [tuple(v) for v in CFG["vols"]]
CMIN, CMAX, CHARD, CHMAX = CFG["chars_min"], CFG["chars_max"], CFG["chars_hard_min"], CFG["chars_hard_max"]
CHARS = f"{CMIN}–{CMAX}字（硬区间{CHARD}–{CHMAX}字，超出即不合格）"
FACTS = N("novel/facts.md")
LOG = N("work/autowrite.log")
VOL = 0
ANTI_COPY = ("【原创底线（最高优先级）】本书必须完全原创。严禁照搬、改写或拼接任何已有网文的情节、设定、规则条文、台词和人名，"
             "特别是《恐怖游戏：开局皮嫁骨吓哭全球！》《骇夜》《规则怪谈：无所谓，系统会出手》等热门规则怪谈书，"
             "以及“红色字体规则”“员工守则”“动物园规则”这类网上流传的规则怪谈模板原文。本书的规则只来自主角写的物业通知，"
             "不用“守则第X条”格式，不出现系统。人名、地名、诡异名一律自己起，不借用任何已知作品。")
# 原创性审查（originality/）：竞品撞车禁区 + 多章复用描写，进所有写作/修稿/复核提示词；本章若在待修队列，另加必须换写法的句子
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "originality")); import prompt_hook as OH
ANTI_COPY = ANTI_COPY + "\n" + OH.block("wuye")

def T(name):
    return f"novel/tracking/vol{VOL}/{name}" if VOL else f"novel/tracking/{name}"

def log(msg):
    line = f"[{datetime.datetime.now():%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    open(LOG, "a", encoding="utf-8").write(line + "\n")

def rd(p, default=""):
    try: return open(N(p), encoding="utf-8").read()
    except FileNotFoundError: return default

def wr(p, s):
    os.makedirs(os.path.dirname(N(p)), exist_ok=True)
    open(N(p), "w", encoding="utf-8").write(s)

def strip_title(s):
    """正文和设定里不留书名（书名只在 book.json）。"""
    bare = BOOK.strip("《》")
    return s.replace(BOOK, "本书").replace(bare, "本书") if bare else s

def seed():
    return rd("novel/种子简报.md").replace("{{书名}}", BOOK)

def own_paths():
    """本 job 自己的文件（冲突时用本 job 版本）。按卷跑的写作/复核 job：本卷章节、本卷修稿草稿、本卷日志/进度/报告；
    不按卷的单路 job（骨架、细纲、账本、设定）：整个 wuye/。其余文件冲突时保持远端版本（见 tools/safe_push.py）。"""
    if not VOL: return ["."]
    lo, hi = VOLS[VOL - 1]
    out = [f"novel/chapters/第{n:03d}章.md" for n in range(lo, hi + 1)] + [f"work/repair/第{n:03d}章.*" for n in range(lo, hi + 1)]
    return out + [f"work/*vol{VOL}.*", f"work/review/vol{VOL}.*", f"work/review/*vol{VOL}.*", f"novel/outline/vol{VOL}.*", f"novel/tracking/vol{VOL}/"]

def push(msg):
    """只提交 wuye/ 目录。2026-12-08 改走共用 tools/safe_push.sh：fetch+rebase 最多5次，冲突时日志行合并、JSON 按键合并、
    本卷文件用本 job 版本、别人的文件保持远端版本；5 次都失败则退出码4（显性失败）。"""
    msg = re.sub(r'["`$\\]', "", msg)
    args = ["bash", os.path.join(os.path.dirname(ROOT), "tools", "safe_push.sh"), "-m", f"{SLUG} {msg}"]
    for p in own_paths(): args += ["-o", p]
    r = subprocess.run(args + ["--", "."], cwd=ROOT)
    if r.returncode != 0:
        log(f"push 失败：{msg}"); sys.exit(4)

import llm as LLM
sys.path.append(os.path.join(os.path.dirname(ROOT), "continuity")); import cards as CD   # 2026-12-09 交接卡 + 人物状态卡（只读台账）
sys.path.append(os.path.join(os.path.dirname(ROOT), "tools")); import beat_extend as BX   # 2026-12-09 短章 beat 扩写

def cards(n, ol=None):
    return CD.block("wuye", n, outline_of(n) if ol is None else ol)

def clean_piece(raw):
    """beat 补写段落的门：去章头/代码块，元文字或英文思考稿不收。"""
    s = re.sub(r"```.*?```", "", (raw or "").replace("\r", ""), flags=re.S).strip()
    s = re.sub(r"^#.*\n", "", s).strip()
    if not s or any(w in s for w in META) or len(re.findall(r"[A-Za-z]{3,}", s)) > 5: return None
    return s

def beat_expand(n, text, title, ol=None):
    """字数不足时只补写薄/缺的场景节拍（tools/beat_extend.py），不整章重写。返回新稿或 None。"""
    cnt = lambda t: len(re.sub(r"\s", "", t.split("\n", 1)[-1] if t.startswith("# ") else t))
    c = cnt(text)
    if c >= CMIN: return None
    def aj(p, tg):
        for i in range(2):
            o = parse_json_loose(llm(p + ("" if i == 0 else "\n只输出一个合法 JSON 对象。"), f"{tg}_track"))
            if o: return o
        return None
    try:
        return BX.expand(text, outline_of(n) if ol is None else ol, CMIN + 250 - c, aj, lambda p, tg: llm(p, tg), clean_piece, cnt,
                         n=n, title=title, rules=ANTI_COPY, cards=cards(n, ol), log=log, cap=CMAX + 200)
    except Exception as e:
        log(f"第{n}章 beat 扩写异常：{type(e).__name__} {e}"); return None

def parse_json_loose(s):
    s = re.sub(r"```(?:json)?", "", s or "")
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i: return None
    try: return json.loads(s[i:j + 1])
    except Exception: return None

def llm(prompt, tag):
    """调免费模型（进程内调用 llm.generate，带熔断/错峰）。截断稿重试；到 deadline 仍无模型可用 → 显性失败（退出码3）。"""
    pf = N(f"work/tmp/{tag}.prompt.txt"); os.makedirs(os.path.dirname(pf), exist_ok=True)
    open(pf, "w", encoding="utf-8").write(prompt)
    role = "plan" if (tag.startswith(("outline", "skel", "bible", "ledger", "judge", "detail")) or "card" in tag) else "fix" if "_fix" in tag else "track" if "track" in tag else "draft"
    dl = min(float(os.getenv("WUYE_DEADLINE") or time.time() + 3600), time.time() + 60 * int(os.getenv("WUYE_CALL_MINUTES", "45")))
    last = None
    for attempt in range(3):
        t0 = time.time()
        try:
            r = LLM.generate(prompt, role=role, deadline=dl, tag=tag)
        except LLM.LLMUnavailable as e:
            log(f"llm 不可用 {tag}：{e}"); log("所有模型失败，停止"); sys.exit(3)
        log(f"llm ok {tag} {r['model']} {int(time.time()-t0)}秒" + ("（被截断，重试）" if r["finish"] == "MAX_TOKENS" else ""))
        last = r["text"]
        if r["finish"] != "MAX_TOKENS": return last
    return last
gemini = llm  # review.py 兼容

def unstick():
    subprocess.run(["bash","-c","[ -d \"$(git rev-parse --git-path rebase-merge)\" -o -d \"$(git rev-parse --git-path rebase-apply)\" ] && git rebase --abort; git checkout -q main 2>/dev/null || true"], cwd=ROOT)

def chapter_files():
    os.makedirs(N("novel/chapters"), exist_ok=True)
    return sorted(f for f in os.listdir(N("novel/chapters")) if re.match(r"第\d{3}章\.md$", f))

def outline_of(n):
    """细纲：第1–20章在 03-细纲.md（老流水线），之后各卷在 novel/outline/volK.md（各写作路自己生成，互不冲突）。"""
    for src in ("novel/03-细纲.md", f"novel/outline/vol{vol_of(n)}.md"):
        s = rd(src)
        m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|^## |\Z)", s, re.S | re.M)
        if m: return m.group(0).strip()
    return None

def segment_for(n):
    """总纲里覆盖第 n 章的卷行和节拍行（“（a–b）”或“**a–b章**”两种写法）。"""
    out = []
    for line in rd("novel/02-总纲.md").splitlines():
        m = re.search(r"[（(]\s*(\d+)\s*[–\-—~至到]\s*(\d+)\s*章?\s*[）)]", line) or re.search(r"\*\*\s*(\d+)\s*[–\-—~]\s*(\d+)\s*章?\s*\*\*", line)
        if m and int(m[1]) <= n <= int(m[2]): out.append(line.strip())
    return "\n".join(out)

RULES = None
def rules():
    global RULES
    if RULES is None: RULES = rd("novel/05-反AI味手册.md")
    return RULES

def plot_rules():
    """2026-12-08 设定与剧情手册的硬要求（work/prompts/plot_rules.md），进骨架、细纲、正文、复核提示词。"""
    return rd("work/prompts/plot_rules.md").strip()

def opening(n):
    """第1–3章：book.json 的开篇要求 + work/prompts/opening_rules.md 黄金三章规则（2026-12-08 读者反馈开头太长太AI）。"""
    if n > 3: return ""
    return f"\n【开篇要求（第1–3章）】{CFG['opening_rule']}\n" + rd("work/prompts/opening_rules.md").strip()

def vol_of(n):
    return LG.vol_of(n, VOLS)

LEDGER_SPEC = """逐章账目 JSON（放在最后一个 ```json 代码块里，是一个数组，每章一个对象）：
[{"n":章号,"day":诡异降临后第几天(整数，不能比上一章小),
  "new_rules":[{"id":"R+数字，全书连续编号，不得与已有编号重复","text":"通知原文一句","scope":"单人/单户/楼层/楼栋/小区/片区/全市 之一","cost_months":按代价表的月数}],
  "ended_rules":["本章失效/被撕/过期的规则编号"],
  "penalty_months":本章反噬扣的阳寿月数(没有填0),"earned_months":本章回填的阳寿月数(没有填0),
  "income":[{"from":"违规者","rule":"他违反的通知编号","months":入账月数,"how":"一句话"}](第INCOME_FROM章起才有，没有填[]),"audit":"对账/追索事件一句话(没有填空)","clawback_months":对账扣回月数(没有填0),
  "gone":["本章死亡或永久退场的角色名"],"once":["本章发生的一次性大事件，一句话，例如“诡异降临”“第一次业主大会”"]}]
阳寿只按代价表记账，细纲正文里提到的阳寿数字必须和账目一致。违规扣寿入账按设定集“违规扣寿归物业”一节。""".replace("INCOME_FROM", str(CFG["ledger"].get("income", {}).get("from_chapter", 9999)))

def parse_batch(out, start, end):
    m = list(re.finditer(r"```json\s*(.*?)```", out, re.S))
    data = None
    if m:
        raw = m[-1].group(1)
        for t in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
            try: data = json.loads(t); break
            except Exception: pass
        text = out[:m[-1].start()]
    else:
        text = out
    if isinstance(data, dict): data = data.get("ledger") or data.get("chapters") or list(data.values())[0]
    text = strip_title(text)
    text = re.sub(r"^#{1,4}\s*第\s*(\d+)\s*章\s*[：:]", r"### 第 \1 章：", text, flags=re.M)
    text = text[text.find("### 第"):] if "### 第" in text else text
    outs = {}
    for n in range(start, end + 1):
        mm = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", text, re.S | re.M)
        if mm: outs[n] = mm.group(0).strip()
    return text.strip(), data if isinstance(data, list) else None, outs

def judge(start, end, text):
    """模型对照总纲复核：偏离总纲/卷节拍、与账本矛盾、规则体系自相矛盾。"""
    p = f"""你是番茄男频责任编辑。对照总纲和事实账本，审第{start}–{end}章细纲，只输出一个 JSON：{{"ok":true或false,"problems":["具体问题，指出章号"]}}
只在以下情况判 false：1 明显偏离总纲本卷核心冲突或节拍（例如提前写了后面卷的内容、卷一就出了小区/片区）；2 与事实账本矛盾（阳寿数字、已失效规则又生效、已退场角色又出场、一次性事件重复）；3 规则机制与设定集规则体系矛盾；4 照搬已知网文；5 违反下面【剧情与设定硬要求】（阳寿无来由回填或清零、投票/登记当武器、通知越出管辖范围生效、打脸无收获、对手降智）。小瑕疵不算。
{plot_rules()}
【设定集·规则体系与代价机制】\n{section('三、规则体系', '五、人物卡')}
【总纲本段】\n{segment_for(start)}\n{segment_for(end)}
【事实账本（本批之前）】\n{LG.summary(LG.load(FACTS), CFG)}
【待审细纲】\n{text}"""
    out = llm(p, f"judge_{start}")
    m = re.search(r"\{.*\}", out, re.S)
    try: d = json.loads(m.group(0))
    except Exception: return []
    return [] if d.get("ok") in (True, "true") else [str(x) for x in (d.get("problems") or [])][:8]

def section(a, b):
    s = rd("novel/01-设定集.md"); i = s.find(a); j = s.find(b)
    return s[i:j] if i >= 0 and j > i else s[:6000]

def make_outlines(start):
    """生成一批细纲，校验通过才写入 03-细纲.md 和 facts.md；不通过带问题重生，3 次不过返回 False。"""
    end = min(start + 9, VOLS[vol_of(start) - 1][1], LAST)   # 不跨卷
    L = LG.load(FACTS); k = vol_of(start); a, b = VOLS[k - 1]
    prev = "\n".join(filter(None, (outline_of(i) for i in range(max(1, start - 3), start))))
    base = f"""你是番茄男频网文的主笔（{GENRE}），请为本书第{start}–{end}章写细纲。这是卷{k}（第{a}–{b}章）的一段，必须严格按总纲本卷的核心冲突和节拍推进，不得提前写后面卷的地盘、对手和事件。
{ANTI_COPY}
【种子简报】\n{seed()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲·本卷与本段节拍（必须遵守）】\n{segment_for(start)}\n{segment_for(end)}
【事实账本（截至第{start-1}章，唯一事实来源）】\n{LG.summary(L, CFG)}
【上一段结尾（前3章细纲，紧接其后，不得矛盾）】\n{prev or '（本书开篇）'}
每章{CHARS}体量；每章用若干“- ”条目标明：时间地点（第几天）、总纲对应（本章落在哪个节拍）、本章通知（若有：编号+原文一句，用「」括起）、章首钩子、核心事件、目标情绪、主角目标/关键选择（{HERO}要有私心或算错一次）、爽点及其打断点（延迟/不给/代价三选一）、代价（阳寿按代价表、反噬、被改通知）、转折、生活细节（{CFG['detail_rule']}）、怪异预算（{CFG['weird_rule']}；一个永不回收的怪细节）、配角自主议题、短剧名场面（每3章至少一个，写明画面）、分场、章尾钩子。
场景集中，便于短剧拍摄。不设系统面板。必须遵守设定集“创作宪法”“规则体系”“代价机制”和红线：{CFG['redlines']}{opening(start)}
{"【终卷要求】这是全书终卷：主线连续推进，第%d章是全书大结局；不写番外、尾声类散章。" % LAST if k == len(VOLS) else ""}
不要写书名。先输出第{start}–{end}章细纲，每章以“### 第 N 章：章名”开头；最后附账目。
{LEDGER_SPEC}"""
    extra = ""
    for t in range(5):
        log(f"生成细纲 第{start}–{end}章（第{t+1}次）")
        out = llm(base + extra, f"outline_{start}_{t}")
        text, data, outs = parse_batch(out, start, end)
        P = [f"缺第{n}章细纲" for n in range(start, end + 1) if n not in outs]
        if data is None: P.append("没有找到账目 JSON 代码块或 JSON 解析失败")
        res = None
        if data is not None:
            P2, res = LG.validate(L, data, start, end, CFG, outs); P += P2
        mech_ok = not P and res is not None
        if not P: P = judge(start, end, text)
        soft = False
        if P and mech_ok and t >= 2:   # 机械校验已过，只剩模型挑刺：第3次起放行并记入待复核队列，避免整条流水线卡死
            soft = True
            with open(N("novel/outline-review_queue.md"), "a", encoding="utf-8") as f:
                f.write(f"- 第{start}–{end}章细纲（{datetime.date.today()}）放行但待复核：" + "；".join(P)[:500] + "\n")
            log(f"细纲 第{start}–{end}章 机械校验已过，模型挑刺{len(P)}条，放行并记入待复核队列"); P = []
        if not P:
            body = "\n\n".join(outs[n] for n in range(start, end + 1))
            with open(N("novel/03-细纲.md"), "a", encoding="utf-8") as f:
                f.write(f"\n\n## 第{start}–{end}章细纲（免费模型生成，账本校验通过，{datetime.date.today()}）\n\n" + body + "\n")
            LG.save(FACTS, LG.apply(L, res, end), CFG)
            log(f"细纲 第{start}–{end}章 校验通过；账本净扣{LG.totals(LG.load(FACTS)):.1f}个月")
            return True
        log(f"细纲 第{start}–{end}章 第{t+1}次不合格：" + "；".join(P)[:800])
        extra = "\n\n【上一次生成被退回，问题如下，这次必须全部改掉】\n- " + "\n- ".join(P[:15])
    return False

def ledger_for_existing(start, end):
    """已有细纲但账本缺账目的章（例如账本上线前写的），补记账目并校验。"""
    L = LG.load(FACTS)
    outs = {n: outline_of(n) for n in range(start, end + 1)}
    p = f"""你是本书的连续性编辑。下面是已经定稿的第{start}–{end}章细纲，请按设定集的代价表为每章补记账目。只输出账目 JSON 代码块。
【设定集·规则体系与代价机制】\n{section('三、规则体系', '五、人物卡')}
【事实账本（截至第{start-1}章）】\n{LG.summary(L, CFG)}
【细纲】\n{chr(10).join(filter(None, outs.values()))}
{LEDGER_SPEC}
若细纲里写的阳寿数字与代价表不符，以代价表为准记账。"""
    extra = ""
    for t in range(3):
        _, data, _ = parse_batch(llm(p + extra, f"ledger_{start}_{t}"), start, end)
        if data is None: P = ["没有找到账目 JSON"]
        else: P, res = LG.validate(L, data, start, end, CFG, {})
        if not P:
            LG.save(FACTS, LG.apply(L, res, end), CFG); log(f"补记账目 第{start}–{end}章 通过"); return True
        log(f"补记账目 第{start}–{end}章 第{t+1}次不合格：" + "；".join(P)[:600])
        extra = "\n\n【上次的问题】\n- " + "\n- ".join(P[:15])
    return False

def volcard(k):
    a, b = VOLS[k-1]
    card = f"novel/tracking/vol{k}/context-card.md"
    if os.path.exists(N(card)): return
    prev_ol = "\n\n".join(filter(None, (outline_of(i) for i in range(max(1,a-15), a))))
    p = f"""你是本书（{GENRE}）的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲、事实账本和上一卷最后15章细纲，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：{CFG['context_cols']}。阳寿与通知清单必须照抄事实账本。不要写书名。只输出卡片正文。
【设定集】\n{rd('novel/01-设定集.md')}
【总纲】\n{rd('novel/02-总纲.md')}
【事实账本（截至第{a-1}章）】\n{LG.summary(LG.load(FACTS), CFG, a - 1)}
【上一卷最后15章细纲】\n{prev_ol}"""
    wr(card, f"# 上下文卡（卷{k}开卷，推算）\n" + strip_title(llm(p, f"volcard_{k}")).strip() + "\n")
    push(f"卷{k}开卷卡")

def reoutline_from(frm):
    txt = rd("novel/03-细纲.md"); m = re.search(rf"^### 第 ?{frm} ?章", txt, re.M)
    if m:
        head = re.sub(r"(\n## [^\n]*\n\s*)+$", "\n", txt[:m.start()].rstrip("\n") + "\n")
        wr("novel/03-细纲.md", head)
    LG.save(FACTS, LG.cut(LG.load(FACTS), frm), CFG)
    for k, (a, b) in enumerate(VOLS, 1):
        if k > 1 and a > frm and os.path.exists(N(f"novel/tracking/vol{k}/context-card.md")):
            os.remove(N(f"novel/tracking/vol{k}/context-card.md"))
    log(f"已删除第{frm}章起的细纲和账目，重新生成"); push(f"删除第{frm}章起细纲重生")

def outline_all():
    """按卷串行补细纲；每卷前一章的细纲一出来就写该卷开卷卡，让并行写作尽早开工。"""
    L = LG.load(FACTS); n = 1
    while n <= LAST:
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); return
        for k, (a, b) in enumerate(VOLS, 1):
            if k > 1 and n > a - 1 and outline_of(a - 1): volcard(k)
        if outline_of(n):
            if str(n) not in LG.load(FACTS)["chapters"]:
                e = n
                while e + 1 <= min(n + 9, VOLS[vol_of(n) - 1][1]) and outline_of(e + 1): e += 1
                if not ledger_for_existing(n, e): log(f"第{n}–{e}章补记账目不过，停止"); sys.exit(2)
                push(f"补记账目 第{n}章起"); n = e + 1; continue
            n += 1; continue
        if not make_outlines(n): log(f"第{n}章起细纲三次校验不过，停止"); sys.exit(2)
        push(f"细纲 第{n}章起")
    for k in range(2, len(VOLS) + 1): volcard(k)
    log("细纲与开卷卡全部就绪")

# ======================= 2026-12-08 提速：骨架（串行，带账本）+ 各卷细纲（各写作路按需生成，并行） =======================
# 骨架：每20章一次，一章一行 + 逐章账目 JSON，账本机械校验 + 模型对照总纲复核；最多 TRIES 次，仍不过就收问题最少的一稿，
#       问题记 novel/outline/review_queue.skeleton.md，不卡死。缺行/账目解析不了算硬错，4 次全是硬错才显性失败（退出码2）。
# 细纲：各卷写作路写到某章发现没细纲，就按本卷骨架+账本生成这一段10章细纲，写 novel/outline/volK.md（每卷一个文件，各路互不冲突）。
#       同样最多 TRIES 次、收最优稿、问题进 novel/outline/review_queue.volK.md。放宽只作用于骨架/细纲，正文收稿门槛不变。
TRIES = 4
SKEL_CHUNK = 20
SKEL_FAILED = "novel/outline/skeleton.failed"
ROWRE = re.compile(r"^\s*第\s*(\d+)\s*章\s*[｜|](.*)$", re.M)

def skel_path(k): return f"novel/outline/vol{k}.skeleton.md"

def skel_rows(k):
    rows = {}
    for m in ROWRE.finditer(rd(skel_path(k))):
        rows[int(m.group(1))] = "第%d章｜%s" % (int(m.group(1)), m.group(2).strip())
    return rows

def skel_row(n): return skel_rows(vol_of(n)).get(n)

def queue_review(fname, what, probs):
    p = f"novel/outline/{fname}"
    old = rd(p) or "# 待复核队列（骨架/细纲 4 次校验未全过、放宽收下的稿；复核时逐条处理）\n"
    wr(p, old.rstrip() + f"\n\n## {datetime.datetime.utcnow():%m-%d %H:%M} UTC {what}\n" + "\n".join(f"- {x}" for x in probs[:20]) + "\n")
    log(f"{what}：放宽收下，{len(probs)} 条问题进待复核队列")

def parse_rows(out, start, end):
    rows = {}
    for m in ROWRE.finditer(out):
        n = int(m.group(1)); f = [x.strip() for x in re.split(r"[｜|]", m.group(2))]
        if start <= n <= end and len(f) >= 6 and all(f[:6]): rows[n] = f"第{n}章｜" + "｜".join(f)
    return rows

def make_skeleton(start, end):
    k = vol_of(start); a, b = VOLS[k - 1]; L = LG.load(FACTS)
    prev_rows = [r for i, r in sorted({**skel_rows(k), **(skel_rows(k - 1) if k > 1 else {})}.items()) if i < start][-8:]
    prev = "\n".join(prev_rows) or "\n\n".join(filter(None, (outline_of(i) for i in range(max(1, start - 3), start)))) or "（本书开篇）"
    beat = "\n".join(l for l in rd("novel/02-总纲.md").split("## 四")[0].split("## 三")[-1].splitlines() if l.strip()) if k == 1 else ""
    pace = rd("novel/02-总纲.md").split("## 四")[-1][:2500] if "## 四" in rd("novel/02-总纲.md") else ""
    pos = "本段是卷首，前3章承接上一卷结尾，开出本卷核心冲突" if start == a else ("本段包含卷末：最后5章是本卷卷末高潮、升级/代价兑现、打脸，再给下一卷留钩子（不提前写下一卷的事）" if end == b else "本段是卷中，安排一个小高潮")
    base = f"""你是番茄男频网文的总编（{GENRE}）。为本书卷{k}（第{a}–{b}章）的第{start}–{end}章写章节骨架和逐章账目。{pos}。
{ANTI_COPY}
【种子简报】\n{seed()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲·本卷（必须严格按本卷核心冲突、主要通知、卷末高潮推进，不得提前写后面卷的地盘、对手和事件）】\n{segment_for(start)}
{('【卷一节拍】' + chr(10) + beat) if beat else ''}
【节奏规则】\n{pace}
{plot_rules()}
【事实账本（截至第{start-1}章，唯一事实来源）】\n{LG.summary(L, CFG, start - 1)}
【本卷阳寿预算】卷{k}净扣上限{CFG['ledger']['vol_net_budget_months'][k-1]}个月，本卷到第{start-1}章已净扣{sum(LG.net(e) for kk, e in L['chapters'].items() if a <= int(kk) < start):g}个月；本段规则花费+反噬−回填必须控制在剩余预算内（多用单人/单户/楼层级通知，少用楼栋级以上）。
【紧接其前】\n{prev}
输出格式：先输出骨架，每章一行，8栏用全角竖线分隔，严格是：
第N章｜章名｜第几天（如 第12天）｜场景地点（楼道/电梯/物业办公室/地下车库/业主群之类）｜出场人物（顿号分隔）｜本章通知（编号+「原文一句」，没有写“无”）｜本章发生的具体事（40–80字，含{HERO}的选择与代价、名场面）｜章尾钩子（15–30字）
第{start}章到第{end}章一章不缺，行内不换行。骨架之后只附账目。
要求：每章一份通知原文当钩子（条款藏漏洞或写明代价）；业主请求写成两难；每次动用规则的阳寿代价写进账目、具体可数；打脸当众进行；每3章至少一个可拍短剧的名场面；同一种爽法本段最多两次；{HERO}有私心、会算错一次；
章尾钩子落在具体规则/事件的未完成动作或新信息上，不用套路悬念句，类型按章指定：{"；".join(f"第{i}章 {hook_type(i).split('：')[0]}" for i in range(start, end + 1))}；红线：{CFG['redlines']}{opening(start)}
{"【终卷要求】第%d章是全书大结局，不写番外。" % LAST if end == LAST else ""}
不要写书名。
{LEDGER_SPEC}"""
    extra = ""; best = None
    for t in range(TRIES):
        log(f"骨架 第{start}–{end}章（第{t+1}次）")
        out = strip_title(llm(base + extra, f"skel_{start}_{t}"))
        rows = parse_rows(out, start, end)
        _, data, _ = parse_batch(out, start, end)
        hard = [f"缺第{n}章骨架行（8栏用｜分隔）" for n in range(start, end + 1) if n not in rows]
        if data is None: hard.append("没有找到账目 JSON 代码块或 JSON 解析失败")
        P, res = [], None
        if data is not None:
            P, res = LG.validate(L, data, start, end, CFG, rows)
            hard += [x for x in P if "缺账目" in x or "缺章号" in x]; P = [x for x in P if x not in hard]
        P += [f"第{n}章出现禁用词{w}" for n, r in rows.items() for w in CFG["bad_words"] if w in r]
        if not hard and not P:
            P = judge(start, end, "\n".join(rows[n] for n in range(start, end + 1)))
        if not hard and not P:
            best = (rows, res, []); break
        log(f"骨架 第{start}–{end}章 第{t+1}次不合格：" + "；".join(hard + P)[:700])
        if not hard and (best is None or len(P) < len(best[2])): best = (rows, res, P)
        extra = "\n\n【上一次被退回，问题如下，这次必须全部改掉】\n- " + "\n- ".join((hard + P)[:15])
    if not best:
        wr(SKEL_FAILED, f"{datetime.datetime.utcnow():%m-%d %H:%M} UTC 第{start}–{end}章骨架 {TRIES} 次都缺行/账目解析不了\n")
        log(f"骨架 第{start}–{end}章 {TRIES} 次都是硬错，停止"); push(f"骨架失败 第{start}章起"); sys.exit(2)
    rows, res, P = best
    if P: queue_review("review_queue.skeleton.md", f"第{start}–{end}章骨架", P)
    old = rd(skel_path(k)).rstrip()
    wr(skel_path(k), (old + "\n" if old else f"# 卷{k}骨架（第{a}–{b}章，一章一行；账目在 facts.md）\n") + "\n".join(rows[n] for n in range(start, end + 1)) + "\n")
    LG.save(FACTS, LG.apply(L, res, end), CFG)
    push(f"骨架 第{start}–{end}章" + ("（放宽收下）" if P else ""))
    return True

def skeleton_all():
    """全书骨架串行补齐（单写者，唯一改 facts.md 的地方）。已有细纲+账目的章跳过。"""
    while True:
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); return
        L = LG.load(FACTS); n = L["upto"] + 1
        if n > LAST: break
        k = vol_of(n); a, b = VOLS[k - 1]
        if outline_of(n) or skel_row(n):
            log(f"第{n}章已有细纲/骨架但账本只到第{L['upto']}章，补记账目")
            e = n
            while e + 1 <= min(n + 9, b) and (outline_of(e + 1) or skel_row(e + 1)): e += 1
            if not ledger_for_existing(n, e): log(f"第{n}–{e}章补记账目不过，停止"); sys.exit(2)
            push(f"补记账目 第{n}章起"); continue
        e = min(b, n + SKEL_CHUNK - 1)
        if b - e < 8: e = b          # 卷尾不留零头
        make_skeleton(n, e)
    log("全书骨架就绪")

DETAIL_FIELDS = "时间地点（第几天）、总纲对应、本章通知（若有：编号+「原文」）、章首钩子、核心事件、目标情绪、主角目标/关键选择、爽点及其打断点（延迟/不给/代价三选一）、代价、转折、生活细节、怪异预算、配角自主议题、短剧名场面、分场（2–4场）、章尾钩子"

def make_details(s, e):
    k = vol_of(s); a, b = VOLS[k - 1]; L = LG.load(FACTS)
    rows = skel_rows(k)
    acct = json.dumps([L["chapters"].get(str(n)) for n in range(s, e + 1)], ensure_ascii=False)
    prev = "\n\n".join(filter(None, (outline_of(i) for i in range(max(1, s - 2), s)))) or "\n".join(r for i, r in sorted({**rows, **(skel_rows(k - 1) if k > 1 else {})}.items()) if s - 3 <= i < s)
    base = f"""你是番茄男频网文的主笔（{GENRE}）。按已定稿的卷{k}骨架和逐章账目，为第{s}–{e}章写细纲。骨架里的章名、第几天、地点、人物、通知、事件、钩子必须照着展开，不得改动、不得提前写后面的事。
{ANTI_COPY}
{plot_rules()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲·本卷】\n{segment_for(s)}
【事实账本（截至第{s-1}章）】\n{LG.summary(L, CFG, s - 1)}
【本段逐章账目（已定，细纲里的通知编号/原文、阳寿数字必须与之一致）】\n{acct}
【卷{k}骨架（已定稿）】\n{chr(10).join(rows[i] for i in sorted(rows))}
【紧接其前】\n{prev}
每章以“### 第 N 章：章名”开头，下面逐条“- 字段：内容”写：{DETAIL_FIELDS}。生活细节：{CFG['detail_rule']}；怪异预算：{CFG['weird_rule']}；{HERO}要有私心或算错一次。业主请求写成两难；阳寿代价写具体数（只用账目里的数）；打脸当众进行。
章尾钩子落在具体规则/事件的未完成动作或新信息上，不用套路悬念句，类型：{"；".join(f"第{i}章 {hook_type(i)}" for i in range(s, e + 1))}。
红线：{CFG['redlines']}{opening(s)}
只输出第{s}–{e}章细纲，不要书名、不要账目、不要其他说明。"""
    extra = ""; best = None
    for t in range(TRIES):
        out = llm(base + extra, f"detail_{s}_{t}")
        text, _, outs = parse_batch(out, s, e)
        miss = [n for n in range(s, e + 1) if n not in outs]
        P = []
        for n, blk in outs.items():
            ent = L["chapters"].get(str(n)) or {}
            for r in ent.get("new_rules") or []:
                if str(r.get("id")) and str(r.get("id")) not in blk: P.append(f"第{n}章细纲没写账目里的通知{r.get('id')}")
            P += [f"第{n}章出现禁用词{w}" for w in CFG["bad_words"] if w in blk]
            for g, gn in L["gone"].items():
                if n > int(gn) and len(g) >= 2 and g in blk and not re.search(r"回忆|遗物|照片|遗像|想起|提起|生前|悼念", blk):
                    P.append(f"第{n}章出现已退场角色{g}（第{gn}章退场）")
        if not miss and not P: best = (outs, [], []); break
        log(f"细纲 第{s}–{e}章 第{t+1}次不合格：缺{miss}；" + "；".join(P)[:500])
        if outs and (best is None or (len(miss), len(P)) < (len(best[1]), len(best[2]))): best = (outs, miss, P)
        extra = "\n\n【上一次被退回，问题如下，这次必须全部改掉】\n- " + "\n- ".join(([f"缺第{n}章（每章以“### 第 {n} 章：章名”开头）" for n in miss] + P)[:15])
    if not best:
        log(f"细纲 第{s}–{e}章 {TRIES} 次一章都没解析出来"); return False
    outs, miss, P = best
    if miss or P: queue_review(f"review_queue.vol{k}.md", f"第{s}–{e}章细纲", [f"缺第{n}章，下次重生" for n in miss] + P)
    old = rd(f"novel/outline/vol{k}.md").rstrip()
    wr(f"novel/outline/vol{k}.md", (old + "\n\n" if old else f"# 卷{k}细纲（按骨架逐段生成）\n\n") + "\n\n".join(strip_title(outs[n]) for n in sorted(outs)) + "\n")
    push(f"卷{k}细纲 第{min(outs)}–{max(outs)}章")
    return True

def wait_skeleton(n, minutes):
    """等骨架流水线写到第 n 章。骨架失败标记出现 → 显性失败。"""
    t0 = time.time()
    while not (outline_of(n) or skel_row(n)):
        if os.path.exists(N(SKEL_FAILED)): log("骨架流水线失败（见 novel/outline/skeleton.failed），本路退出"); sys.exit(2)
        if os.path.exists(N("STOP")) or time.time() - t0 > minutes * 60: return False
        log(f"第{n}章骨架未就绪，等骨架流水线（60秒后拉取）"); time.sleep(60)
        subprocess.run(["bash", "-c", "git pull -q --rebase --autostash || { git rebase --abort; false; }"], cwd=ROOT, check=True)
    return True

def ensure_outline(n):
    if outline_of(n): return outline_of(n)
    k = vol_of(n); b = VOLS[k - 1][1]
    for _ in range(2):
        e = n
        while e + 1 <= min(n + 9, b) and not outline_of(e + 1) and skel_row(e + 1): e += 1
        make_details(n, e)
        if outline_of(n): return outline_of(n)
    log(f"第{n}章细纲两轮（{2*TRIES}次）都没生成出来，停止"); sys.exit(2)

def volcard2(k):
    """开卷卡（各写作路自己生成）：上一卷还没写完，用上一卷骨架末15行/细纲 + 账本推算。"""
    a, b = VOLS[k - 1]
    card = f"novel/tracking/vol{k}/context-card.md"
    if os.path.exists(N(card)): return
    pr = skel_rows(k - 1)
    prev = "\n".join(pr[i] for i in sorted(pr) if i >= a - 15) or "\n\n".join(filter(None, (outline_of(i) for i in range(max(1, a - 15), a))))
    p = f"""你是本书（{GENRE}）的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲、事实账本和上一卷最后15章骨架，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：{CFG['context_cols']}。阳寿与通知清单必须照抄事实账本。不要写书名。只输出卡片正文。
【设定集】\n{rd('novel/01-设定集.md')}
【总纲】\n{rd('novel/02-总纲.md')}
【事实账本（截至第{a-1}章）】\n{LG.summary(LG.load(FACTS), CFG, a - 1)}
【上一卷最后15章骨架】\n{prev}"""
    wr(card, f"# 上下文卡（卷{k}开卷，推算）\n" + strip_title(llm(p, f"volcard_{k}")).strip() + "\n")
    push(f"卷{k}开卷卡")

def check(path):
    r = subprocess.run(["bash", N("work/check_chapter.sh"), path], capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    ok = "总判定：通过" in out
    idx = re.search(r"index=(\d+)", out)
    issues = [l.strip() for l in out.splitlines() if re.search(r"FAIL|blocking|review_required|WARN|字数|index=|命中", l)]
    return ok, (int(idx.group(1)) if idx else 0), "\n".join(issues[:60])

def count_chars(path):
    t = open(path, encoding="utf-8").read().split("\n", 1)[-1]
    return len(re.sub(r"\s", "", t))

def dup_issue(path, n):
    import dupcheck
    return dupcheck.against_others(N("novel/chapters"), open(path, encoding="utf-8").read(), n)

META = ["细纲", "字数统计", "以下是", "修改说明", "体检报告", "修改后的", "作者有话", "本章完", "（完）", "核心事件", "章尾钩子", "爽点及其打断点", "Task:", "Draft", "Thinking"]
def gate(raw, n, title):
    """输出门：截掉“# 第N章”之前的内容和末尾说明；元文字/英文思考稿/格式不对返回 (None, 原因)。"""
    m = re.search(rf"^#\s*第\s*{n}\s*章[^\n]*\n", raw, re.M)
    if not m: return None, "没有“# 第N章”标题行"
    body = raw[m.end():]
    body = re.split(r"\n\s*(?:---+|\*\*\*+|＊＊＊)\s*\n(?=[^\n]*(?:说明|修改|字数|注|Note))", body)[0]
    text = qc.chapfmt.normalize(qc.merge_fragments(f"# 第{n}章 {title}\n" + body.strip() + "\n"))   # 排版归并碎段+统一章首格式（不改字）
    hits = [w for w in META if w in body]
    latin = len(re.findall(r"[A-Za-z]{3,}", body))
    if re.search(r"^\s*(Task|Plan|Thinking|Okay|Let me|I will|I'll|Here is|Note)\b", body, re.M | re.I): hits.append("英文思考稿")
    if latin > 25: hits.append(f"英文单词{latin}个")
    if hits: return None, "出现元文字：" + "、".join(hits[:6])
    return text, ""

def gen_gated(prompt, tag, n, title, tries=3):
    why = ""
    for t in range(tries):
        raw = strip_title(llm(prompt + (f"\n\n【上次输出被退回：{why}。只输出正文，第一行是“# 第{n}章 {title}”。】" if why else ""), f"{tag}{'_g'+str(t) if t else ''}"))
        text, why = gate(raw, n, title)
        if text: return text
        log(f"第{n}章输出门退回（{tag}）：{why}")
    return None

HOOKS = ["未完成动作：停在某人正在做、还没做完的具体动作上（伸手、盖章、开门之半）",
         "新通知落地：一条新贴出的通知/规则原文刚出现，条款里藏着下一章的麻烦",
         "新信息揭露：一个具体的新事实被看见或说出（名单、账目、监控画面里的东西）",
         "两难抛出：业主/配角当面提出一个请求，答应和拒绝都要付代价，话音刚落",
         "账算错露馅：沈一算的某笔账（阳寿/物业费/人数）被发现差了一个具体数",
         "敲门或来电：具体的人在具体时间来敲门/打电话/发语音，只露第一句话",
         "反转对白：一句台词把本章刚定下的事翻过来",
         "倒计时：通知或规则里写明的期限只剩具体的时间",
         "代价落地：刚扣的阳寿在身体上显出一个具体症状",
         "身份松动：某个人的身份被一个具体细节戳破一角",
         "业主群新消息：群里弹出一条具体消息（谁发的、几个字）",
         "规则冲突：两条已生效的规则在同一件事上撞了，当场卡住",
         "物件异常：一件具体物件（公章、钥匙、收据）出现与规则相关的变化"]
def hook_type(n): return HOOKS[(n * 5) % len(HOOKS)]   # 相邻三章必不同型

def ledger_brief(n):
    """脚本算好的本章阳寿增量与余额；模型只许用这些数。2026-12-08 起含违规扣寿入账与对账追索。"""
    L = LG.load(FACTS); e = L["chapters"].get(str(n))
    if not e: return "（本章账目缺，正文不写具体阳寿数字）"
    start = CFG["ledger"]["start_lifespan_months"]
    fm = lambda m: f"{m:g}个月" + (f"（约{m*30:.0f}天）" if m < 1 else f"（{m/12:g}年）" if m >= 12 and m % 12 == 0 else "")
    rs = "；".join(f"{r.get('id')}「{r.get('text')}」覆盖{r.get('scope')}，花{fm(LG.num(r.get('cost_months')))}" for r in e.get("new_rules") or []) or "本章不发新通知"
    inc = "；".join(f"{x.get('from')}违反{x.get('rule')}被扣，登记入账{fm(LG.num(x.get('months')))}（{x.get('how','')}）" for x in e.get("income") or [])
    inc = (f"本章违规扣寿入账：{inc}；" if inc else "") + (f"本章对账/追索：{e.get('audit')}，扣回{fm(LG.num(e.get('clawback_months')))}；" if e.get("audit") else "")
    head = f"本章新通知与花费：{rs}；本章反噬扣 {fm(LG.num(e.get('penalty_months')))}；本章回填 {fm(LG.num(e.get('earned_months')))}；{inc}"
    rule = "正文里凡写沈一花/扣/预支/反噬/回填/入账/扣回多少阳寿，只能用上面这些数字（可换算成天/年），不得自己另算；别人欠缴的阳寿不受此限。"
    if start - LG.totals(L, n) <= 0 or start - LG.totals(L, n - 1) <= 0:
        return (head + f"账面余额暂不可用：正文不写{HERO}还剩多少阳寿（不写任何余额数字，更不能写负数），只写他身体上感到的代价。" + rule)
    return (head + f"章前账面余额 {start - LG.totals(L, n - 1):.1f}个月，章后 {start - LG.totals(L, n):.1f}个月（{HERO}自己只知大概，正文若写余额只能写这个数）。" + rule)

def write_chapter(n):
    ol = ensure_outline(n)
    title = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n]+)", ol).group(1).strip()
    prev = rd(f"novel/chapters/第{n-1:03d}章.md")[-1500:] or ("（上一章尚未写出，这是上一章细纲/骨架，按它衔接）\n" + (outline_of(n-1) or skel_row(n-1) or "（本章是开篇）"))
    voice = rd("novel/chapters/第001章.md")[:1500] if n > 1 else ""
    base = f"""你是番茄男频网文的主笔（{GENRE}）。写本书第{n}章正文。
{ANTI_COPY}
【设定集】\n{rd('novel/01-设定集.md')}
【事实账本（截至本章，阳寿和通知以此为准）】\n{LG.summary(LG.load(FACTS), CFG, n)}
【前情上下文卡（不得矛盾）】\n{rd(T('context-card.md'))}
【本章细纲】\n{ol}
【上一章结尾】\n{prev}
{cards(n, ol)}
{('【文风样本（第1章开头，照这个味道写）】' + chr(10) + voice) if voice else ''}
【反AI味手册（必须遵守）】\n{rules()}{opening(n)}
{plot_rules()}
硬性要求：
- 正文{CHARS}，第一行写“# 第{n}章 {title}”，之后直接正文。不要任何说明、小标题、分割线、思考过程，不写书名，不出现“细纲”二字，不用英文。
- 对话用中文全角引号“”，人物说出口的每句话都要用“”括起（包括开篇第一句喊话），不要用半角引号；旁白不用破折号；不用冒号引出解释。通知原文用「」括起，单独成段。
- 分段按番茄长篇手机排版（research/番茄排版规范.md）：基本一句一段，叙事段一般不超过50字、最长不超过100字，几个很短的句子可以两三句并一段，段长错落；台词单独成段，换人换段，“某某说”和他的台词同段；爽点、反转、悬念句单独成段；只在句号/问号/叹号处分段，不在逗号处断行；不要为了分段把句子写成三五字的碎句，句子本身照常长短交错。每百字5–8个句号。不用markdown。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 用具体动作、物件、对白推剧情；{HERO}嘴毒心软、爱算账、有小算计、会算错；业主各有各的口音和算盘；至少一处与主线无关的闲笔，一个配角在忙自己的事。
- 红线：{CFG['redlines']}
- 【本章阳寿账（脚本给定）】{ledger_brief(n)}
- 【诡异小区硬要求】本章至少一份物业通知原文（标题、条款、落款、盖章，用「」单独成段），规则原文本身就是钩子：条款要么藏漏洞、要么写明代价；业主/配角的请求写成两难（答应和拒绝都要付代价）；每次动用规则都写清扣多少阳寿，代价具体可数，不写没有代价的胜利；打脸当众进行（业主群、大堂、电梯），写出旁观者的反应。靠阳寿代价和当众打脸跟同类“保安/登记/投票”型规则小区文拉开差距；诡异只能按已立的规则被击败，新规则前文要有铺垫。
- 单一主角第三人称限知，非主角视角最多一场且不得用它收尾；设定解释每次不超过3句，用冲突和对话带出；同一句话全章不重复，结尾不复述前文句子。
- 【章末】本章结尾方式：{hook_type(n)}。落在具体规则/事件的未完成动作或新信息上，停在动作或台词的半截；禁用固定悬念套话（这只是开始、才刚刚开始、他不知道的是、没有人知道、一场风暴正在酝酿、暗处有一双眼睛、真正的考验、等待他的是、今夜注定、命运），不总结不升华。"""
    draft = gen_gated(base, f"ch{n}_draft", n, title)
    if not draft: log(f"第{n}章初稿三次过不了输出门，停止"); sys.exit(2)
    rel = f"work/drafts/第{n:03d}章.md"; path = N(rel); wr(rel, draft)
    idx = 0; ACC = CFG.get("accept_min_index", 85); RMAX = CFG.get("fix_rounds_max", 3)
    accepted = False; why = ""
    for rnd in range(0, RMAX + 1):          # 第0轮=初稿体检，之后最多修 RMAX 轮
        ok, idx, issues = check(path)
        chars = count_chars(path); dup = dup_issue(path, n)
        banned = [l for l in issues.splitlines() if "禁用词" in l]
        if not (CHARD <= chars <= CHMAX): ok = False; issues += f"\n[FAIL] 字数{chars}，硬区间{CHARD}–{CHMAX}"
        if dup: ok = False; issues += "\n" + dup
        extra = qc.issues(open(path, encoding="utf-8").read(), n)
        if extra: ok = False; issues += "\n" + "\n".join("[FAIL] " + x for x in extra)
        # 收稿门槛：去味指数≥ACC、禁用词0（以 custom_scan 为准）、字数在硬区间、不查重
        why = "；".join(x for x in [f"去味{idx}<{ACC}" if idx < ACC else "", f"禁用词{len(banned)}处" if banned else "",
                                    f"字数{chars}" if not (CHARD <= chars <= CHMAX) else "", "查重" if dup else ""] + [x[:24] for x in extra] if x)
        log(f"第{n}章 体检(修{rnd}轮后): ok={ok} 去味指数={idx} 字数={chars}{' 禁用词' + str(len(banned)) if banned else ''}{' ' + dup if dup else ''}{' qc:' + '；'.join(x[:30] for x in extra) if extra else ''}")
        if not why: accepted = True; break   # 门槛：去味≥85、禁用词0、字数硬区间、不查重 + qc.py 四项（句级/末尾重复、长段超限、阳寿账、套路钩子）全过才收
        if rnd == RMAX: break
        if chars < CMIN:   # 2026-12-09 短章：先 beat 扩写补薄/缺的场景，成了就进下一轮体检，不整章重写
            bx = beat_expand(n, open(path, encoding="utf-8").read(), title, ol)
            if bx: wr(rel, bx); log(f"第{n}章 beat 扩写 {chars}→{count_chars(path)}字"); continue
        fix = f"""下面是本书第{n}章的稿子和自动体检报告。请逐条修掉报告里的问题，输出修改后的完整章节（第一行仍是“# 第{n}章 {title}”）。
只改有问题的句子和段落，剧情、人物、结尾都不变；不要新增套话；不要输出说明、思考过程；不写书名；不用英文。
{ANTI_COPY}
{OH.chapter_note("wuye", n)}
字数要求{CHARS}（当前约{chars}字）。{"字数不够：在关键交锋、对白往来、具体物件和动作处扩写成完整场景，不要灌水、不要重复、不要加总结。" if chars < CMIN else "超长了：删过场和重复的心理描写，压回%d字以内。" % CMAX if chars > CMAX else ""}
{"查重报告指出和前面章节有大段重复：把重复的句子全部换成新的写法和新的细节。" if dup else ""}
{"禁用词必须全部换掉（一个都不能留）：" + "；".join(banned) if banned else ""}
{"长段超限：一口气的长台词拆成你来我往（对方插话、打断），逗号连成的超长句断成两三句；叙事段一般不超过50字。" if any("长段超限" in x for x in extra) else ""}
{"阳寿数字不对：只能用这些数——" + ledger_brief(n) if any("阳寿" in x for x in extra) else ""}
{"有重复句：删掉或改写重复的句子，结尾不得复述前文。" if any("重复" in x for x in extra) else ""}
{"章末套路句：删掉，改成“%s”" % hook_type(n) if any("钩子" in x for x in extra) else ""}
【反AI味要点】\n{rules()[:2500]}
【体检报告】\n{issues}
【当前稿子】\n{open(path, encoding='utf-8').read()}"""
        new = gen_gated(fix, f"ch{n}_fix{rnd+1}", n, title)
        if new: wr(rel, new)
    if not accepted:
        # 不收为定稿：草稿留在 work/drafts/，记入待精修队列，跳过往后写，后续补
        log(f"第{n}章修{RMAX}轮仍不达收稿门槛（{why}），草稿存 work/repair/，进待精修队列，跳过")
        open(N(f"work/待精修.vol{VOL}.txt"), "a", encoding="utf-8").write(f"{n} 草稿未收：{why}\n")
        os.makedirs(N("work/repair"), exist_ok=True); os.replace(path, N(f"work/repair/第{n:03d}章.md"))   # 留稿提交，复核流水线接着修
        return None
    final = N(f"novel/chapters/第{n:03d}章.md")
    os.replace(path, final)
    return title, idx, count_chars(final)

def queued():
    """待精修队列里“草稿未收”的章号（这些章跳过，后续补；要重写就从队列文件删掉那一行）。"""
    # 2026-12-08：进队次数 > 重置次数（work/repair/第NNN章.reset）才算在队列里；复核脚本重置后这里会从头重写
    import queue_status as QS
    return QS.queued(VOL)

def _s(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)

def update_tracking(n, title):
    text = rd(f"novel/chapters/第{n:03d}章.md")
    p = f"""你是本书的连续性编辑。刚定稿第{n}章《{title}》。根据正文更新追踪资料，只输出一个 JSON 对象，不要代码块标记：
{{"summary":"本章摘要≤200字：事件、出场人物、新伏笔、最后一幕状态",
 "facts":["本章新确立的事实，每条一句，以（第{n}章）结尾：第几天、{HERO}阳寿（以事实账本为准）、新贴通知的编号与原文、谁被罚、谁死了、谁知道了什么"],
 "knowledge":"读者/各角色新知道了什么，一两句",
 "weird":"本章的怪异预算细节一句",
 "context_card":"重写后的完整上下文卡，≤6000字，7栏：{CFG['context_cols']}"}}
【事实账本（截至本章）】\n{LG.summary(LG.load(FACTS), CFG, n)}
【旧上下文卡】\n{rd(T('context-card.md'))}
【第{n}章正文】\n{text}"""
    raw = llm(p, f"ch{n}_track")
    raw = re.sub(r"^```(json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except Exception as e:
        log(f"追踪 JSON 解析失败: {e}"); return
    with open(N(T("summaries.md")), "a", encoding="utf-8") as f:
        f.write(f"\n## 第{n}章 {title}\n{_s(d.get('summary',''))}\n")
    with open(N(T("facts.md")), "a", encoding="utf-8") as f:
        f.write(f"\n## 第{n}章\n" + "\n".join(f"- {_s(x)}" for x in (d.get("facts") or [])) + "\n")
    with open(N(T("knowledge.md")), "a", encoding="utf-8") as f:
        f.write(f"\n- 第{n}章：{_s(d.get('knowledge',''))}\n")
    with open(N(T("weird.md")), "a", encoding="utf-8") as f:
        f.write(f"\n- 怪异预算 第{n}章：{_s(d.get('weird',''))}\n")
    cc = d.get("context_card")
    if cc and not isinstance(cc, str): cc = json.dumps(cc, ensure_ascii=False, indent=1)
    if cc: wr(T("context-card.md"), "# 上下文卡（定长，每章定稿后重写）\n" + strip_title(cc).strip() + "\n")

def main():
    global VOL, LOG
    ap = argparse.ArgumentParser(); ap.add_argument("--max", type=int, default=3); ap.add_argument("--minutes", type=int, default=0)
    ap.add_argument("--vol", type=int, default=1); ap.add_argument("--outline-all", action="store_true"); ap.add_argument("--reoutline-from", type=int, default=0)
    ap.add_argument("--skeleton-all", action="store_true")
    a = ap.parse_args()
    if a.minutes: os.environ["WUYE_DEADLINE"] = str(time.time() + a.minutes * 60)
    if a.skeleton_all:
        LOG = N("work/skeleton.log"); skeleton_all(); return
    if a.outline_all or a.reoutline_from:
        LOG = N("work/outline.log")
        if a.reoutline_from: reoutline_from(a.reoutline_from)
        if a.outline_all: outline_all()
        return
    VOL = a.vol
    LOG = N(f"work/autowrite.vol{VOL}.log")
    os.makedirs(N(f"novel/tracking/vol{VOL}"), exist_ok=True)
    t0 = time.time(); skips = 0; lo, hi = VOLS[VOL-1]
    left = lambda: (a.minutes or 330) - (time.time() - t0) / 60
    if not wait_skeleton(lo if VOL > 1 else max(lo, min([i for i in range(lo, hi + 1) if not os.path.exists(N(f"novel/chapters/第{i:03d}章.md"))] or [lo])), left()):
        log("等骨架超时/STOP，本路退出"); return
    if not os.path.exists(N(T("context-card.md"))):
        if VOL == 1 and os.path.exists(N("novel/tracking/context-card.md")):
            import shutil; shutil.copy(N("novel/tracking/context-card.md"), N(T("context-card.md")))
        elif VOL > 1: volcard2(VOL)
    for _ in range(a.max):
        if a.minutes and time.time() - t0 > a.minutes * 60: log("到时间，交给下一轮"); break
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); break
        todo = [i for i in range(lo, hi+1) if not os.path.exists(N(f"novel/chapters/第{i:03d}章.md")) and i not in queued()]
        if not todo: log(f"卷{VOL}已写完（或剩下的都在待精修队列）"); break
        n = todo[0]
        unstick()
        if not wait_skeleton(n, max(1, left() - 20)): log("等骨架超时，交给下一轮"); break
        c0 = time.time()
        r = write_chapter(n)
        if r is None:
            skips += 1; push(f"第{n}章草稿 进待精修")
            if skips >= 5: log("连续5章不达收稿门槛，本路显性失败，等人工看"); sys.exit(2)
            continue
        skips = 0
        title, idx, chars = r
        open(N(f"work/progress.vol{VOL}.txt"),"a",encoding="utf-8").write(f"第{n}章《{title}》 {chars}字 去味指数{idx} 用时{int((time.time()-c0)/60)}分\n")
        log(f"第{n}章《{title}》定稿 {chars}字 去味指数{idx} 用时{int((time.time()-c0)/60)}分")
        push(f"第{n}章 {title}")          # 定稿立即提交
        update_tracking(n, title)
        push(f"第{n}章 追踪")

if __name__ == "__main__":
    main()
