#!/usr/bin/env python3
"""qiusheng（《全民求生：我的领地是座游乐园》）免费模型写作流水线，从 wuye/work/autowrite.py 复制改造，和大唐、诡异小区完全独立。在 qiusheng/ 下运行。
书名、章数、分卷、字数、设施表、台账规则全部读 qiusheng/book.json。
用法: python3 work/autowrite.py --skeleton-all              # 串行：每20章骨架 + 逐章台账（唯一写 facts.md/state.md）
      python3 work/autowrite.py --details-all --vol K        # 按骨架给卷K补齐细纲（novel/outline/volK.md）
      python3 work/autowrite.py --vol 1 --max 40             # 写正文（write 模式，须 qiusheng/WRITE_ENABLED 存在）
退出码: 0 正常; 2 骨架/细纲校验不过; 3 模型全部失败; 4 push 失败; 5 正文未放开。
"""
import argparse, json, os, re, subprocess, sys, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N = lambda p: os.path.join(ROOT, p)
sys.path.insert(0, os.path.join(ROOT, "work"))
import ledger as LG
import qc
import state_ledger as SL   # 2026-12-10 状态先行：写前切片 + 写后状态变更校验（research/状态先行设计.md）
CFG = json.load(open(N("book.json"), encoding="utf-8"))
BOOK = CFG["title"]; SLUG = CFG.get("slug", "qiusheng"); HERO = CFG["protagonist"]; GENRE = CFG["genre"]
LAST = CFG["last"]; VOLS = [tuple(v) for v in CFG["vols"]]
CMIN, CMAX, CHARD, CHMAX = CFG["chars_min"], CFG["chars_max"], CFG["chars_hard_min"], CFG["chars_hard_max"]
CHARS = f"{CMIN}–{CMAX}字（硬区间{CHARD}–{CHMAX}字，超出即不合格）"
FACTS = N("novel/facts.md")
LOG = N("work/autowrite.log")
VOL = 0
ANTI_COPY = ("【原创底线（最高优先级）】本书必须完全原创。严禁照搬、改写或拼接任何已有网文的情节、设定、台词和人名，"
             "特别是游乐园经营/末世游乐园/全民求生领地类热门书。本书没有系统，没有欢乐值，游客不觉醒异能；核心是“契地按原用途运转才有庇护”"
             "“设施升级后契主试乘”“维修工的手艺”。人名、地名、荒兽名一律自己起，不借用任何已知作品和游戏动漫影视IP。")
# 原创性审查（originality/）：竞品撞车禁区 + 多章复用描写，进所有写作/修稿/复核提示词；本章若在待修队列，另加必须换写法的句子
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "originality")); import prompt_hook as OH
ANTI_COPY = ANTI_COPY + "\n" + OH.block("qiusheng")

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
    不按卷的单路 job（骨架、细纲、账本、设定）：整个 qiusheng/。其余文件冲突时保持远端版本（见 tools/safe_push.py）。"""
    if not VOL: return ["."]
    lo, hi = VOLS[VOL - 1]
    out = [f"novel/chapters/第{n:03d}章.md" for n in range(lo, hi + 1)] + [f"work/repair/第{n:03d}章.*" for n in range(lo, hi + 1)]
    out += [f"state/deltas/{n:03d}.json" for n in range(lo, hi + 1)]
    return out + [f"work/*vol{VOL}.*", f"work/review/vol{VOL}.*", f"work/review/*vol{VOL}.*", f"novel/outline/vol{VOL}.*", f"novel/tracking/vol{VOL}/"]

def push(msg):
    """只提交 qiusheng/ 目录。2026-12-08 改走共用 tools/safe_push.sh：fetch+rebase 最多5次，冲突时日志行合并、JSON 按键合并、
    本卷文件用本 job 版本、别人的文件保持远端版本；5 次都失败则退出码4（显性失败）。"""
    msg = re.sub(r'["`$\\]', "", msg)
    args = ["bash", os.path.join(os.path.dirname(ROOT), "tools", "safe_push.sh"), "-m", f"{SLUG} {msg}"]
    for p in own_paths(): args += ["-o", p]
    r = subprocess.run(args + ["--", "."], cwd=ROOT)
    if r.returncode != 0:
        log(f"push 失败：{msg}"); sys.exit(4)

import llm as LLM

def llm(prompt, tag):
    """调免费模型（进程内调用 llm.generate，带熔断/错峰）。截断稿重试；到 deadline 仍无模型可用 → 显性失败（退出码3）。"""
    pf = N(f"work/tmp/{tag}.prompt.txt"); os.makedirs(os.path.dirname(pf), exist_ok=True)
    open(pf, "w", encoding="utf-8").write(prompt)
    role = "plan" if (tag.startswith(("outline", "skel", "bible", "ledger", "judge", "detail")) or "card" in tag) else "fix" if "_fix" in tag else "track" if "track" in tag else "draft"
    dl = min(float(os.getenv("QS_DEADLINE") or time.time() + 3600), time.time() + 60 * int(os.getenv("QS_CALL_MINUTES", "45")))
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

LEDGER_SPEC = """逐章台账 JSON（放在最后一个 ```json 代码块里，是一个数组，每章一个对象；数由脚本算，你只填发生了什么）：
[{"n":章号,"day":荒潮第几天(整数，不能比上一章小；一卷约三十多天),
  "upgrades":[{"facility":"设施名（只能是：FACS）","to":升到几级(只能比当前高1级)}]（本章没有升级填[]，单章最多2次）,
  "test_ride":"升级后第一趟谁坐、坐得怎样（契纸规定契主宗铖试乘；没升级填空）",
  "gain":{"资源名":数量}（本章拿到的材料/吃喝；资源只能是：RES），"spend":{"资源名":数量}（升级以外的消耗：交易付出、修补、赔偿；升级成本和每人每天吃喝脚本自动扣，不要重复写）,
  "staff_delta":本章员工增减人数(整数，没有填0),"threat":本章荒兽/危机威胁等级(0–9),
  "gone":["本章永久离开青禾乐园或退场的角色名"],"once":["本章发生的一次性大事件，一句话，例如“荒潮降临”“第一次换季”"]}]
台账规则：升级只能+1级、不超本卷等级上限；升级成本=每级基数×目标等级（大设施翻倍）；每人每天吃粮食1、净水1；任何资源不能变负；全园用电不能超配电房容量。
细纲正文里提到的设施等级、材料数、员工数必须和台账一致。""".replace("FACS", "、".join(CFG["state"]["facilities"])).replace("RES", "、".join(CFG["state"]["resources"]))

def segments(start, end):
    """总纲里覆盖第 start–end 章任一章的卷行和节拍行（去重保序）。"""
    out = []
    for n in range(start, end + 1):
        for l in segment_for(n).splitlines():
            if l not in out: out.append(l)
    return "\n".join(out)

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
只在以下情况判 false：1 明显偏离总纲本卷核心冲突或节拍（例如提前写了后面卷的地图、对手、设施）；2 与事实账本/领地台账矛盾（设施等级、已退场角色又出场、一次性事件重复、天数倒退）；3 与设定集“契与契界”矛盾（停运的契地还有界、设施升级不试乘、凭空出现材料）；4 照搬已知网文（游乐园系统、欢乐值、游客觉醒异能、门票换庇护）；5 违反下面【剧情与设定硬要求】或政策红线（穿越、重生、感情线/后宫、血腥虐杀、拜金炫富、未成年人担剧情、迷信）。小瑕疵不算。
{plot_rules()}
【设定集·契与契界、设施与升级、代价与限制】\n{section('三、契与契界', '六、人物卡')}
【总纲本段】\n{segments(start, end)}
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
每章{CHARS}体量；每章用若干“- ”条目标明：时间地点（第几天）、总纲对应（本章落在哪个节拍）、本章设施（升级/试乘/派上用场，若有）、章首钩子、核心事件、目标情绪、主角目标/关键选择（{HERO}要较真、抠门或算错一次）、爽点及其打断点（延迟/不给/代价三选一）、代价（材料、伤、设施故障、人心）、转折、生活细节（{CFG['detail_rule']}）、怪异预算（{CFG['weird_rule']}；一个永不回收的怪细节）、配角自主议题、短剧名场面（每3章至少一个，写明画面）、分场、章尾钩子。
场景集中，便于短剧拍摄。不设系统面板。必须遵守设定集“创作宪法”“契与契界”“代价与限制”和红线：{CFG['redlines']}{opening(start)}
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
            log(f"细纲 第{start}–{end}章 校验通过")
            return True
        log(f"细纲 第{start}–{end}章 第{t+1}次不合格：" + "；".join(P)[:800])
        extra = "\n\n【上一次生成被退回，问题如下，这次必须全部改掉】\n- " + "\n- ".join(P[:15])
    return False

def ledger_for_existing(start, end):
    """已有细纲但账本缺账目的章（例如账本上线前写的），补记账目并校验。"""
    L = LG.load(FACTS)
    outs = {n: outline_of(n) for n in range(start, end + 1)}
    p = f"""你是本书的连续性编辑。下面是已经定稿的第{start}–{end}章细纲，请按设定集的代价表为每章补记账目。只输出账目 JSON 代码块。
【设定集·契与契界、设施与升级、代价与限制】\n{section('三、契与契界', '六、人物卡')}
【事实账本（截至第{start-1}章）】\n{LG.summary(L, CFG)}
【细纲】\n{chr(10).join(filter(None, outs.values()))}
{LEDGER_SPEC}
若细纲里写的数字与台账规则不符，以台账规则为准记账。"""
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
    p = f"""你是本书（{GENRE}）的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲、事实账本和上一卷最后15章细纲，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：{CFG['context_cols']}。领地台账（设施等级、资源、员工）必须照抄事实账本。不要写书名。只输出卡片正文。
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

HOOK_LABELS = ["未完成动作", "铭牌改字", "新信息揭露", "两难抛出", "账算错露馅", "敲门或来电", "反转对白", "倒计时", "代价落地",
               "身份松动", "频道新消息", "设施冲突", "物件异常", "未达目标", "真相揭露", "敲门声", "兑现升级", "账算错", "新消息"]
def used_titles(before=None):
    out = []
    for k in range(1, len(VOLS) + 1):
        for m in re.finditer(r"^### 第 ?(\d+) ?章[：:]\s*([^\n（(]+)", rd(f"novel/outline/vol{k}.md"), re.M):
            if before is None or int(m[1]) < before: out.append(m[2].strip())
        for n, r in skel_rows(k).items():
            if before is None or n < before:
                t = r.split("｜")[1].strip() if "｜" in r else ""
                if t and not re.fullmatch(r"第\d+章", t): out.append(t)
    return out

def title_problems(rows, start):
    seen = set(used_titles(start)); P = []
    for n in sorted(rows):
        t = rows[n].split("｜")[1].strip() if "｜" in rows[n] else ""
        if not t or re.fullmatch(r"第\d+章", t) or t in HOOK_LABELS: P.append(f"第{n}章章名“{t}”是钩子类型名/空名，要换成4–10字具体章名")
        elif t in seen: P.append(f"第{n}章章名“{t}”和前面重名")
        seen.add(t)
    return P

def hold_path(k): return f"novel/outline/hold.vol{k}.json"
def hold_load(k):
    try: return json.loads(rd(hold_path(k)) or "{}")
    except Exception: return {}
def hold_add(P):
    """把骨架/细纲/剧情审的问题按章记进 hold.volK.json：正文写到这章先停，repair 模式重做。"""
    by = {}
    for x in P:
        m = re.match(r"第(\d+)章", x)
        if m: by.setdefault(int(m[1]), []).append(x)
    for n, xs in by.items():
        k = vol_of(n); h = hold_load(k); h.setdefault("chapters", {}); cur = h["chapters"].setdefault(str(n), [])
        for x in xs:
            if x not in cur: cur.append(x)
        wr(hold_path(k), json.dumps(h, ensure_ascii=False, indent=1))

def held(n):
    h = hold_load(vol_of(n)); return str(n) in (h.get("chapters") or {}) and str(n) not in (h.get("released") or {})

def make_skeleton(start, end):
    k = vol_of(start); a, b = VOLS[k - 1]; L = LG.load(FACTS)
    prev_rows = [r for i, r in sorted({**skel_rows(k), **(skel_rows(k - 1) if k > 1 else {})}.items()) if i < start][-8:]
    prev = "\n".join(prev_rows) or "\n\n".join(filter(None, (outline_of(i) for i in range(max(1, start - 3), start)))) or "（本书开篇）"
    beat = "\n".join(l for l in rd("novel/02-总纲.md").split("## 四")[0].split("## 三")[-1].splitlines() if l.strip()) if k == 1 else ""
    pace = rd("novel/02-总纲.md").split("## 四")[-1].split("## 五")[0][:2500] if "## 四" in rd("novel/02-总纲.md") else ""
    pos = "本段是卷首，前3章承接上一卷结尾，开出本卷核心冲突" if start == a else ("本段包含卷末：最后5章是本卷卷末高潮、升级/代价兑现、打脸，再给下一卷留钩子（不提前写下一卷的事）" if end == b else "本段是卷中，安排一个小高潮")
    lv0, res0, st0, d0 = LG.state_at(L, CFG, start - 1)
    base = f"""你是番茄男频网文的总编（{GENRE}）。为本书卷{k}（第{a}–{b}章）的第{start}–{end}章写章节骨架和逐章台账。{pos}。
{ANTI_COPY}
【种子简报】\n{seed()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲·本卷与本段节拍（必须严格按本卷核心冲突、主要设施、卷末高潮推进，不得提前写后面卷的地图、对手和设施）】\n{segments(start, end)}
{('【卷一节拍】' + chr(10) + beat) if beat else ''}
【节奏规则】\n{pace}
{plot_rules()}
【事实账本与领地台账（截至第{start-1}章，唯一事实来源）】\n{LG.summary(L, CFG, start - 1)}
【本段台账提醒】本卷设施等级上限{CFG['state']['vol_level_cap'][k-1]}级；当前资源{ {r: round(v) for r, v in res0.items()} }、员工{st0}人、荒潮第{d0:g}天。每多一个员工每天多吃一份粮食一份净水，升级要材料：本段要安排拿材料、拿吃喝的情节（拆废车、捡、种、交易、应急指挥部分配），不能光升级不进货。
【紧接其前】\n{prev}
输出格式：先输出骨架，每章一行，8栏用全角竖线分隔，严格是：
第N章｜章名（4–10字，具体有画面，像“摩天轮停在半空”，全书不重名；绝不能用钩子类型名当章名）｜第几天（如 第12天）｜场景地点（售票亭/摩天轮/鬼屋/碰碰车场/配电房/伙房/园门口/园外某处之类）｜出场人物（顿号分隔）｜本章设施（升级到几级/试乘/派上用场，没有写“无”）｜本章发生的具体事（40–80字，含{HERO}的选择与代价、名场面、本章爽点）｜章尾钩子（15–30字）
第{start}章到第{end}章一章不缺，行内不换行。骨架之后只附台账。
要求：每章有一个明确的爽点（设施派上用场、当众打脸、拿到关键材料、救下人），爽点必须被打断一次（延迟/不给/代价）；请求写成两难；升级要写材料从哪来、谁试乘；打脸当众进行且有收获；每3章至少一个可拍短剧/漫剧的名场面；同一种爽法本段最多两次；{HERO}较真、抠门、恐高、会算错一次；
章名不用“逆袭”“重生”“穿越”“霸总”，不用感叹号堆砌；章尾钩子落在具体动作/新信息/对白上，不用套路悬念句。章尾钩子的写法按章指定（这只是钩子写法，不是章名，章名栏不许写这些词）：{"；".join(f"第{i}章钩子写法={hook_type(i).split('：')[0]}" for i in range(start, end + 1))}；
本段已用过的章名（不得重复）：{"、".join(sorted(set(used_titles())))[:1500]}；红线：{CFG['redlines']}{opening(start)}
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
            fixnotes = LG.autofix(CFG, [e for e in data if isinstance(e, dict)], LG.state_at(L, CFG, start - 1))
            if fixnotes: log(f"骨架 第{start}–{end}章 账目代码修正{len(fixnotes)}处：" + "；".join(fixnotes)[:300])
            P, res = LG.validate(L, data, start, end, CFG, rows)
            P += title_problems(rows, start)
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
    hold_add(P)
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

DETAIL_FIELDS = "时间地点（荒潮第几天）、总纲对应、本章设施（升级到几级、材料从哪来、谁试乘、派上什么用场，没有写无）、章首钩子、核心事件、目标情绪、主角目标/关键选择、爽点及其打断点（延迟/不给/代价三选一）、代价、转折、生活细节、怪异预算、配角自主议题、短剧名场面、分场（2–4场）、章尾钩子"

def make_details(s, e):
    k = vol_of(s); a, b = VOLS[k - 1]; L = LG.load(FACTS)
    rows = skel_rows(k)
    acct = json.dumps([L["chapters"].get(str(n)) for n in range(s, e + 1)], ensure_ascii=False)
    prev = "\n\n".join(filter(None, (outline_of(i) for i in range(max(1, s - 2), s)))) or "\n".join(r for i, r in sorted({**rows, **(skel_rows(k - 1) if k > 1 else {})}.items()) if s - 3 <= i < s)
    base = f"""你是番茄男频网文的主笔（{GENRE}）。按已定稿的卷{k}骨架和逐章账目，为第{s}–{e}章写细纲。骨架里的章名、第几天、地点、人物、设施、事件、钩子必须照着展开，不得改动、不得提前写后面的事。
{ANTI_COPY}
{plot_rules()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲·本卷与本段节拍】\n{segments(s, e)}
【事实账本（截至第{s-1}章）】\n{LG.summary(L, CFG, s - 1)}
【本段逐章台账（已定，细纲里的设施等级、材料数、员工数必须与之一致）】\n{acct}
【卷{k}骨架（已定稿）】\n{chr(10).join(rows[i] for i in sorted(rows))}
【紧接其前】\n{prev}
每章以“### 第 N 章：章名”开头，下面逐条“- 字段：内容”写：{DETAIL_FIELDS}。生活细节：{CFG['detail_rule']}；怪异预算：{CFG['weird_rule']}；{HERO}较真、抠门、恐高、会算错一次。请求写成两难；材料和吃喝写具体数（只用台账里的数）；升级必写试乘；打脸当众进行且有收获。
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
            for u in ent.get("upgrades") or []:
                if isinstance(u, dict) and str(u.get("facility")) not in blk: P.append(f"第{n}章细纲没写台账里的升级：{u.get('facility')}→{u.get('to')}级")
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

def details_all(k, minutes):
    """按骨架给卷 k 补齐细纲（不写正文）。骨架没到的章等骨架流水线；超时就交给下一轮。"""
    global VOL
    VOL = k; a, b = VOLS[k - 1]; t0 = time.time()
    n = a
    while n <= b:
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); return
        if time.time() - t0 > minutes * 60: log("到时间，交给下一轮"); return
        if outline_of(n): n += 1; continue
        if not wait_skeleton(n, max(1, minutes - (time.time() - t0) / 60 - 5)): log("等骨架超时，交给下一轮"); return
        e = n
        while e + 1 <= min(n + 9, b) and not outline_of(e + 1) and skel_row(e + 1): e += 1
        if not make_details(n, e): log(f"第{n}–{e}章细纲生成失败"); sys.exit(2)
        n = e + 1
    log(f"卷{k}细纲齐了")
    audit_vol(k)

def audit_vol(k):
    """细纲齐了就跑剧情审（work/outline_audit.py，纯代码），问题按章进 hold.volK.json，写 audited 标记。"""
    import outline_audit as OA
    a, b = VOLS[k - 1]
    P = OA.audit(a, b)
    hold_add([f"第{n}章" + x for n, xs in P.items() if a <= n <= b for x in xs])
    wr(f"novel/outline/audited.vol{k}", f"{datetime.datetime.utcnow():%m-%d %H:%M} UTC 剧情审完，{len([n for n in P if a <= n <= b])} 章进 hold.vol{k}.json\n")
    log(f"卷{k}剧情审：{len([n for n in P if a <= n <= b])} 章待修")
    push(f"卷{k}剧情审")

# ---------- 2026-12-09 v2 细纲闸门自动闭环：hold 里的章逐章重做，最多3轮（第3轮换模型族），仍不过就“待精修”放行 ----------
def _replace_skel_row(n, row):
    k = vol_of(n); p = skel_path(k); t = rd(p)
    t2, c = re.subn(rf"^\s*第\s*{n}\s*章\s*[｜|].*$", row.replace("\\", ""), t, count=1, flags=re.M)
    if c: wr(p, t2)

def _replace_detail(n, blk):
    k = vol_of(n); p = f"novel/outline/vol{k}.md"; t = rd(p)
    m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", t, re.S | re.M)
    if m: wr(p, t[:m.start()] + blk.strip() + "\n\n" + t[m.end():].lstrip("\n-\n"))

def repair_chapter(n, probs):
    import outline_audit as OA
    k = vol_of(n); L = LG.load(FACTS)
    rows = {**skel_rows(k), **(skel_rows(k - 1) if k > 1 else {}), **(skel_rows(k + 1) if k < len(VOLS) else {})}
    near = "\n".join(rows[i] for i in range(n - 3, n + 4) if i in rows and i != n)
    acct = json.dumps(L["chapters"].get(str(n)), ensure_ascii=False)
    base = f"""你是番茄男频网文的总编（{GENRE}）。第{n}章的骨架和细纲审出问题，请只重做这一章，输出两部分：
1）新骨架一行（8栏，全角竖线分隔）：第{n}章｜章名｜第几天｜场景地点｜出场人物｜本章设施｜本章发生的具体事（40–80字）｜章尾钩子（15–30字）
2）新细纲：以“### 第 {n} 章：章名”开头，下面逐条“- 字段：内容”写：{DETAIL_FIELDS}。
要求：前后章（下面列出）的事和人物去向不能改，本章开头接得上第{n-1}章、结尾接得上第{n+1}章；第几天、设施升级、材料数只按本章台账（脚本已定，不许改数）；
章名4–10字、具体有画面，不能是钩子类型名，不能和这些已用章名重复：{"、".join(sorted(set(used_titles())))[:1800]}；
本书人物不死（荒兽驱赶/困住/击退，人不杀人），没有血腥；章尾钩子不用套路悬念句。
{ANTI_COPY}
{plot_rules()}
红线：{CFG['redlines']}
【要改掉的问题】\n- """ + "\n- ".join(probs) + f"""
【本章台账（已定）】{acct}；{LG.chapter_brief(L, CFG, n)}
【前后章骨架（不改）】\n{near}
【本章旧骨架】\n{rows.get(n, '')}
【本章旧细纲】\n{outline_of(n) or ''}
只输出这两部分，不要解释。"""
    best = None
    for t in range(3):
        if t == 2: os.environ["LLM_PREFER"] = "groq,modelscope,gemini"   # 第3轮换模型族
        out = strip_title(llm(base + (f"\n\n【上一版还有这些问题】\n- " + "\n- ".join(best[2]) if best else ""), f"detail_repair_{n}_{t}"))
        os.environ.pop("LLM_PREFER", None)
        rr = parse_rows(out, n, n); _, _, blks = parse_batch(out, n, n)
        if n not in rr or n not in blks: log(f"第{n}章修细纲 第{t+1}轮解析失败"); continue
        old_row, old_blk = rows.get(n, ""), outline_of(n) or ""
        _replace_skel_row(n, rr[n]); _replace_detail(n, blks[n])
        left = [x for x in OA.audit(n, n).get(n, [])]
        if best is None or len(left) < len(best[2]): best = (rr[n], blks[n], left)
        if not left: break
        _replace_skel_row(n, old_row) if old_row else None; _replace_detail(n, old_blk) if old_blk else None
    if best:
        _replace_skel_row(n, best[0]); _replace_detail(n, best[1])
    return best[2] if best else probs

def repair_all(minutes):
    """mode=repair：逐卷处理 hold.volK.json，修好的放行；3轮仍不过的也放行并记“待精修”（绝不让整本书卡住）。"""
    t0 = time.time(); done = 0
    for k in range(1, len(VOLS) + 1):
        h = hold_load(k); chs = h.get("chapters") or {}; rel = h.setdefault("released", {})
        for sn in sorted(chs, key=int):
            if sn in rel: continue
            n = int(sn)
            if not outline_of(n): continue           # 细纲还没生成的章，等 details
            if os.path.exists(N("STOP")) or time.time() - t0 > minutes * 60: log("到时间/STOP，交给下一轮"); return done
            left = repair_chapter(n, chs[sn])
            h = hold_load(k); h.setdefault("released", {})[sn] = ("已修好" if not left else "待精修：" + "；".join(left)[:200])
            wr(hold_path(k), json.dumps(h, ensure_ascii=False, indent=1))
            if left: open(N("novel/outline/待精修细纲.txt"), "a", encoding="utf-8").write(f"{n} " + "；".join(left) + "\n")
            log(f"第{n}章细纲修复：" + ("通过" if not left else f"3轮仍剩{len(left)}条，放行并记待精修"))
            done += 1
            if done % 5 == 0: push(f"细纲修复 至第{n}章")
    push(f"细纲修复 {done}章")
    return done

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
    p = f"""你是本书（{GENRE}）的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲、事实账本和上一卷最后15章骨架，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：{CFG['context_cols']}。领地台账（设施等级、资源、员工）必须照抄事实账本。不要写书名。只输出卡片正文。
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

def count_chars_text(t):
    return len(re.sub(r"\s", "", t.split("\n", 1)[-1]))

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

HOOKS = ["未完成动作：停在某人正在做、还没做完的具体动作上（拧到一半的螺栓、刚合上的电闸、踩上吊舱的一只脚）",
         "铭牌改字：一块铭牌或契纸背面刚多出一行字，这行字里藏着下一章的麻烦",
         "新信息揭露：一个具体的新事实被看见或说出（瞭望镜里的东西、对讲机里的名字、账本上的数）",
         "两难抛出：员工/邻居当面提出一个请求，答应和拒绝都要付代价，话音刚落",
         "账算错露馅：宗铖算的某笔账（材料/吃喝/电/人数）被发现差了一个具体数",
         "敲门或来电：具体的人在具体时间来售票亭敲窗/对讲机呼叫，只露第一句话",
         "反转对白：一句台词把本章刚定下的事翻过来",
         "倒计时：契界、换季、交易约定写明的期限只剩具体的时间",
         "代价落地：刚付出的代价显出一个具体后果（手肿了、设施冒烟、伙房只剩两袋面）",
         "身份松动：某个人的来历被一个具体细节戳破一角",
         "频道新消息：对讲机公共频道里弹出一条具体的话（谁说的、几个字）",
         "设施冲突：两台设施抢同一路电/同一批材料，当场卡住",
         "物件异常：一件具体物件（钥匙圈、检修本、第七号吊舱的门）出现说不清的变化"]
def hook_type(n): return HOOKS[(n * 5) % len(HOOKS)]   # 相邻三章必不同型

def ledger_brief(n):
    """脚本算好的本章台账；模型只许用这些数。"""
    return LG.chapter_brief(LG.load(FACTS), CFG, n) + "正文里凡写设施等级、材料数、粮食净水、员工人数、用电，只能用上面这些数字，不得自己另算；不确定就不写数字。"

def write_chapter(n):
    ol = ensure_outline(n)
    title = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n]+)", ol).group(1).strip()
    prev = rd(f"novel/chapters/第{n-1:03d}章.md")[-1500:] or ("（上一章尚未写出，这是上一章细纲/骨架，按它衔接）\n" + (outline_of(n-1) or skel_row(n-1) or "（本章是开篇）"))
    voice = rd("novel/chapters/第001章.md")[:1500] if n > 1 else ""
    base = f"""你是番茄男频网文的主笔（{GENRE}）。写本书第{n}章正文。
{ANTI_COPY}
【设定集】\n{rd('novel/01-设定集.md')}
【事实账本与领地台账（截至本章，以此为准）】\n{LG.summary(LG.load(FACTS), CFG, n)}
【前情上下文卡（不得矛盾）】\n{rd(T('context-card.md'))}
{SL.slice_for(n, ol)}
【本章细纲】\n{ol}
【上一章结尾】\n{prev}
{('【文风样本（第1章开头，照这个味道写）】' + chr(10) + voice) if voice else ''}
【反AI味手册（必须遵守）】\n{rules()}{opening(n)}
{plot_rules()}
硬性要求：
- 正文{CHARS}，第一行写“# 第{n}章 {title}”，之后直接正文。不要任何说明、小标题、分割线、思考过程，不写书名，不出现“细纲”二字，不用英文。
- 对话用中文全角引号“”，人物说出口的每句话都要用“”括起（包括开篇第一句喊话），不要用半角引号；旁白不用破折号；不用冒号引出解释。铭牌和契纸原文用「」括起，单独成段。
- 分段按番茄长篇手机排版（research/番茄排版规范.md）：基本一句一段，叙事段一般不超过50字、最长不超过100字，几个很短的句子可以两三句并一段，段长错落；台词单独成段，换人换段，“某某说”和他的台词同段；爽点、反转、悬念句单独成段；只在句号/问号/叹号处分段，不在逗号处断行；不要为了分段把句子写成三五字的碎句，句子本身照常长短交错。每百字5–8个句号。不用markdown。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 用具体动作、物件、对白推剧情；{HERO}较真、抠门、恐高、嘴硬心软、会算错；员工和邻居各有各的口音和算盘；至少一处与主线无关的闲笔，一个配角在忙自己的事。
- 红线：{CFG['redlines']}
- 【本章领地台账（脚本给定）】{ledger_brief(n)}
- 【本书硬要求】本章至少一处检修本记账（材料、扭矩、谁干的）；有升级就写铭牌改字原文（「」单独成段）和宗铖试乘的狼狈；设施派上用场要写清物理过程；请求写成两难；打脸当众进行（对讲机公共频道、售票亭前、园门口），写出旁观者反应，打脸后有收获；荒兽被驱赶/困住/击退，不写血腥；人不杀人；不写感情线、不拜金、不迷信、不写系统提示。
- 单一主角第三人称限知，非主角视角最多一场且不得用它收尾；设定解释每次不超过3句，用冲突和对话带出；同一句话全章不重复，结尾不复述前文句子。
- 【章末】本章结尾方式：{hook_type(n)}。落在具体规则/事件的未完成动作或新信息上，停在动作或台词的半截；禁用固定悬念套话（这只是开始、才刚刚开始、他不知道的是、没有人知道、一场风暴正在酝酿、暗处有一双眼睛、真正的考验、等待他的是、今夜注定、命运），不总结不升华。"""
    rel = f"work/drafts/第{n:03d}章.md"; path = N(rel)
    for fam in (0, 1):                      # v2：第0族写3轮修不过 → 换模型族从头再来一次 → 还不过就“待精修”放行
        if fam: os.environ["LLM_PREFER"] = ALT_FAMILY; log(f"第{n}章换模型族（{ALT_FAMILY}）重写")
        try:
            r = _write_rounds(n, title, base, rel, path, ol, RMAX_FAM[fam])
        finally:
            os.environ.pop("LLM_PREFER", None)
        if r is not None: return r
    log(f"第{n}章两个模型族都没过收稿门槛，草稿存 work/repair/，进待精修队列，继续往下写")
    open(N(f"work/待精修.vol{VOL}.txt"), "a", encoding="utf-8").write(f"{n} 草稿未收：{LAST_WHY.get(n, '')}\n")
    os.makedirs(N("work/repair"), exist_ok=True)
    if os.path.exists(path): os.replace(path, N(f"work/repair/第{n:03d}章.md"))
    return None

ALT_FAMILY = os.getenv("QS_ALT_FAMILY", "gemini,groq,modelscope")   # gemini 在 qiusheng 链里只有 Gemma（谷歌族），与首选 Z.ai GLM 不同族
RMAX_FAM = (None, 1)
LAST_WHY = {}

def scenes_of(ol):
    m = re.search(r"分场\**[：:]?\s*\n?(.*?)(?=^-\s*\**章尾钩子|\Z)", ol, re.S | re.M)
    sc = [re.sub(r"^\s*(?:\d+[.、．]|[-*])\s*", "", x).strip() for x in (m.group(1).splitlines() if m else []) if re.match(r"^\s*(?:\d+[.、．]|[-*])\s*\S", x)]
    return [x for x in sc if len(x) > 4][:4] or ["开场冲突与本章目标", "设施/交锋的主体过程", "代价与章尾钩子"]

def draft_by_scenes(base, n, title, ol):
    """v2：单次初稿字数不够时按细纲“分场”逐场写（免费模型单次常只出一千多字），每场 CMIN/场数 字，拼成整章再过输出门。"""
    sc = scenes_of(ol); per = max(700, CMIN // len(sc) + 150); text = f"# 第{n}章 {title}\n"
    for i, x in enumerate(sc, 1):
        last = i == len(sc)
        p = base + f"""

【分场写作（本次只写一场）】本章共{len(sc)}场，现在只写第{i}场：{x}
【本章已写部分（接着写，不重复、不复述）】\n{text[-2500:] if i > 1 else '（这是第一场）'}
本场写{per}字左右（不少于{int(per*0.85)}字），有动作、物件、你来我往的对白；{'这是最后一场，按【章末】要求收尾。' if last else '本场结尾不要收束全章，停在事情推进中。'}只输出本场正文，不要标题、不要“第几场”字样、不要说明。"""
        part = strip_title(llm(p, f"ch{n}_scene{i}")).strip()
        part = re.sub(rf"^#\s*第\s*{n}\s*章[^\n]*\n", "", part)
        text += "\n" + part + "\n"
    t, why = gate(text, n, title)
    if not t: log(f"第{n}章分场稿输出门退回：{why}")
    return t

def judge_ab(n, a_text, b_text):
    """v2：异族盲比。返回 True=后一版更好。随机打乱 A/B 顺序，评审走与写手不同的模型族。"""
    import random
    flip = random.random() < 0.5; x, y = (b_text, a_text) if flip else (a_text, b_text)
    os.environ["LLM_PREFER"] = ALT_FAMILY
    try:
        out = llm(f"""你是番茄男频责任编辑。下面是同一章的两个版本，盲比哪个更好读：情节清楚、人物有血肉、对白自然、不啰嗦不AI腔、章末有劲。只输出 JSON：{{"better":"A"或"B","why":"一句话"}}
【A】\n{x[:7000]}\n【B】\n{y[:7000]}""", f"judge_ab_{n}")
    finally:
        os.environ.pop("LLM_PREFER", None)
    m = re.search(r'"better"\s*:\s*"([AB])"', out or "")
    if not m: return False
    return (m.group(1) == "A") == flip

def _write_rounds(n, title, base, rel, path, ol, rmax=None):
    draft = gen_gated(base, f"ch{n}_draft", n, title)
    if draft and count_chars_text(draft) < CHARD:
        log(f"第{n}章单次初稿{count_chars_text(draft)}字不够，改按分场逐场写")
        d2 = draft_by_scenes(base, n, title, ol)
        if d2 and count_chars_text(d2) > count_chars_text(draft): draft = d2
    if not draft: LAST_WHY[n] = "初稿过不了输出门"; return None
    wr(rel, draft)
    idx = 0; ACC = CFG.get("accept_min_index", 85); RMAX = rmax if rmax is not None else CFG.get("fix_rounds_max", 3)
    accepted = False; why = ""; best = None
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
        score = (len([x for x in why.split("；") if x]), -idx)
        if best is not None and score > best[0]:
            log(f"第{n}章 修{rnd}轮后反而更差，退回上一版"); wr(rel, best[1]); score, why, issues, chars = best[0], best[2], best[3], best[4]
        elif best is None or score <= best[0]: best = (score, open(path, encoding="utf-8").read(), why, issues, chars)
        log(f"第{n}章 体检(修{rnd}轮后): ok={ok} 去味指数={idx} 字数={chars}{' 禁用词' + str(len(banned)) if banned else ''}{' ' + dup if dup else ''}{' qc:' + '；'.join(x[:30] for x in extra) if extra else ''}")
        if not why: accepted = True; break   # 门槛：去味≥85、禁用词0、字数硬区间、不查重 + qc.py 四项（句级/末尾重复、长段超限、台账数字、套路钩子）全过才收
        if rnd == RMAX: break
        fix = f"""下面是本书第{n}章的稿子和自动体检报告。请逐条修掉报告里的问题，输出修改后的完整章节（第一行仍是“# 第{n}章 {title}”）。
只改有问题的句子和段落，剧情、人物、结尾都不变；不要新增套话；不要输出说明、思考过程；不写书名；不用英文。
{ANTI_COPY}
{OH.chapter_note("qiusheng", n)}
字数要求{CHARS}（当前约{chars}字）。{"字数不够：在关键交锋、对白往来、具体物件和动作处扩写成完整场景，不要灌水、不要重复、不要加总结。" if chars < CMIN else "超长了：删过场和重复的心理描写，压回%d字以内。" % CMAX if chars > CMAX else ""}
{"查重报告指出和前面章节有大段重复：把重复的句子全部换成新的写法和新的细节。" if dup else ""}
{"禁用词必须全部换掉（一个都不能留）：" + "；".join(banned) if banned else ""}
{"长段超限：一口气的长台词拆成你来我往（对方插话、打断），逗号连成的超长句断成两三句；叙事段一般不超过50字。" if any("长段超限" in x for x in extra) else ""}
{"台账数字不对：只能用这些数——" + ledger_brief(n) if any("台账" in x for x in extra) else ""}
{"有重复句：删掉或改写重复的句子，结尾不得复述前文。" if any("重复" in x for x in extra) else ""}
{"章末套路句：删掉，改成“%s”" % hook_type(n) if any("钩子" in x for x in extra) else ""}
【反AI味要点】\n{rules()[:2500]}
【体检报告】\n{issues}
【当前稿子】\n{open(path, encoding='utf-8').read()}"""
        new = gen_gated(fix, f"ch{n}_fix{rnd+1}", n, title)
        if new: wr(rel, new)
    if not accepted:
        log(f"第{n}章修{RMAX}轮仍不达收稿门槛（{why}）")
        LAST_WHY[n] = why
        return None
    sok, swhy = state_rounds(n, title, rel, path)   # 状态先行：原门禁全过之后，再过状态变更校验，合法才落章落账
    if not sok:
        LAST_WHY[n] = "状态账不合法：" + swhy
        return None
    final = N(f"novel/chapters/第{n:03d}章.md")
    os.replace(path, final)
    return title, idx, count_chars(final)

def _gates_ok(path, n):
    """原门禁（体检总判定、去味、禁用词含“瞬间”、半角引号、字数硬区间、查重、qc 四项）。返回问题列表，空=过。"""
    ok, idx, issues = check(path); chars = count_chars(path); dup = dup_issue(path, n)
    extra = qc.issues(open(path, encoding="utf-8").read(), n)
    banned = [l for l in issues.splitlines() if "禁用词" in l or "半角引号" in l]
    return ([f"去味{idx}<{CFG.get('accept_min_index', 85)}"] if idx < CFG.get("accept_min_index", 85) else []) + banned[:3] + \
           ([f"字数{chars}"] if not (CHARD <= chars <= CHMAX) else []) + ([dup] if dup else []) + extra

def state_rounds(n, title, rel, path, tries=3):
    """写完先让异族模型抽“状态变更”JSON，脚本校验（引文在正文里、死人无动作台词、天数不倒流、等级/人数/存量减少须有事件、
    一次性事件不重演、没被告知的人不说秘密）。不合法：抽取问题就重抽，正文问题就打回改那几句（改完原门禁必须仍全过），最多 tries 次。"""
    why = ""
    for r in range(tries):
        text = open(path, encoding="utf-8").read()
        d, probs, textual = SL.gate_state(n, text)
        if d is not None and not probs:
            SL.save_delta(n, d, text); log(f"第{n}章状态变更合法（第{r+1}次），落账 state/deltas/{n:03d}.json"); return True, ""
        why = "；".join(probs)[:300]
        log(f"第{n}章状态校验第{r+1}次不合法：{why}")
        if r == tries - 1 or not textual: continue
        fixp = f"""下面是本书第{n}章的稿子，状态账校验查出它和前文矛盾。只改下面列出的句子（删掉或改成与状态账一致），其余一字不动，输出完整章节，第一行仍是“# 第{n}章 {title}”。不要说明，不用英文，不写“瞬间”，对话用全角“”。
{SL.slice_for(n)}
【矛盾】\n""" + "\n".join("- " + x for x in probs) + f"\n【当前稿子】\n{text}"
        new = gen_gated(fixp, f"ch{n}_statefix{r+1}", n, title)
        if not new: continue
        wr(rel, new); g = _gates_ok(path, n)
        if g: log(f"第{n}章状态改稿后原门禁不过（{'；'.join(x[:20] for x in g)}），退回改前稿"); wr(rel, text)
    return False, why

def queued():
    """待精修队列里“草稿未收”的章号（这些章跳过，后续补；要重写就从队列文件删掉那一行）。"""
    out = set()
    for line in rd(f"work/待精修.vol{VOL}.txt").splitlines():
        m = re.match(r"(\d+) 草稿未收", line)
        if m: out.add(int(m.group(1)))
    return out

def _s(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)

def update_tracking(n, title):
    text = rd(f"novel/chapters/第{n:03d}章.md")
    p = f"""你是本书的连续性编辑。刚定稿第{n}章《{title}》。根据正文更新追踪资料，只输出一个 JSON 对象，不要代码块标记：
{{"summary":"本章摘要≤200字：事件、出场人物、新伏笔、最后一幕状态",
 "facts":["本章新确立的事实，每条一句，以（第{n}章）结尾：荒潮第几天、设施等级与台账（以事实账本为准）、谁入园谁离开、谁知道了什么"],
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
    ap.add_argument("--skeleton-all", action="store_true"); ap.add_argument("--details-all", action="store_true"); ap.add_argument("--repair", action="store_true")
    a = ap.parse_args()
    if a.minutes: os.environ["QS_DEADLINE"] = str(time.time() + a.minutes * 60)
    if a.skeleton_all:
        LOG = N("work/skeleton.log"); skeleton_all(); return
    if a.repair:
        LOG = N("work/repair.log"); repair_all(a.minutes or 300); return
    if a.details_all:
        VOL = a.vol; LOG = N(f"work/details.vol{VOL}.log"); details_all(VOL, a.minutes or 330); return
    if not os.path.exists(N("WRITE_ENABLED")):
        print("正文写作未放开：qiusheng/WRITE_ENABLED 不存在（要等《诡异小区》写完、Hark 确认后再建这个文件）", file=sys.stderr); sys.exit(5)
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
        if held(n): log(f"第{n}章细纲还在 hold（待 repair 重做），本路先停，repair 放行后续跑"); break
        c0 = time.time()
        r = write_chapter(n)
        if r is None:
            skips += 1; push(f"第{n}章草稿 进待精修")
            if skips >= 5: log("连续5章不达收稿门槛（已全部标待精修，继续往下写；监工会看）")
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
