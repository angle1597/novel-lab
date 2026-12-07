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
CFG = json.load(open(N("book.json"), encoding="utf-8"))
BOOK = CFG["title"]; SLUG = CFG.get("slug", "wuye"); HERO = CFG["protagonist"]; GENRE = CFG["genre"]
LAST = CFG["last"]; VOLS = [tuple(v) for v in CFG["vols"]]
CMIN, CMAX, CHARD, CHMAX = CFG["chars_min"], CFG["chars_max"], CFG["chars_hard_min"], CFG["chars_hard_max"]
CHARS = f"{CMIN}–{CMAX}字（硬区间{CHARD}–{CHMAX}字，超出即不合格）"
os.environ.setdefault("LLM_PREFER", CFG.get("llm_prefer", "gemma,groq,zai,lite,flash"))
FACTS = N("novel/facts.md")
LOG = N("work/autowrite.log")
VOL = 0
ANTI_COPY = ("【原创底线（最高优先级）】本书必须完全原创。严禁照搬、改写或拼接任何已有网文的情节、设定、规则条文、台词和人名，"
             "特别是《恐怖游戏：开局皮嫁骨吓哭全球！》《骇夜》《规则怪谈：无所谓，系统会出手》等热门规则怪谈书，"
             "以及“红色字体规则”“员工守则”“动物园规则”这类网上流传的规则怪谈模板原文。本书的规则只来自主角写的物业通知，"
             "不用“守则第X条”格式，不出现系统。人名、地名、诡异名一律自己起，不借用任何已知作品。")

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

def push(msg):
    """只提交 wuye/ 目录；pull --rebase（不用 -X theirs），冲突就放弃本次 rebase 重试，6 次都失败则退出码4。"""
    msg = re.sub(r'["`$\\]', "", msg)
    r = subprocess.run(["bash", "-c", f'git add -A . && (git diff --cached --quiet || git commit -qm "{SLUG} {msg}") ; for i in 1 2 3 4 5 6; do (git pull -q --rebase || {{ git rebase --abort; false; }}) && git push -q && exit 0; sleep $((RANDOM%20+5)); done; exit 1'], cwd=ROOT)
    if r.returncode != 0:
        log(f"push 失败：{msg}"); sys.exit(4)

def llm(prompt, tag):
    pf = N(f"work/tmp/{tag}.prompt.txt"); os.makedirs(os.path.dirname(pf), exist_ok=True)
    open(pf, "w", encoding="utf-8").write(prompt)
    role = "plan" if (tag.startswith(("outline", "bible", "ledger", "judge")) or "card" in tag) else "fix" if "_fix" in tag else "track" if "track" in tag else "draft"
    for attempt in range(8):   # 免费额度常被限流：最多等约40分钟再放弃
        r = subprocess.run([sys.executable, N("work/llm.py"), pf], capture_output=True, text=True, timeout=2400, env={**os.environ, "LLM_ROLE": role})
        if r.returncode == 0 and r.stdout.strip():
            m = re.search(r"model=(\S+)", r.stderr)
            fails = [l[11:90] for l in r.stderr.splitlines() if l.startswith("[llm] fail")]
            log(f"llm ok {tag} {m.group(1) if m else ''}" + (f"（前面失败：{' | '.join(fails[:4])}）" if fails else ""))
            return r.stdout
        log(f"llm fail {tag}（第{attempt+1}次）: " + " | ".join(l[11:120] for l in r.stderr.splitlines() if l.startswith("[llm] fail"))[-600:])
        if os.path.exists(N("STOP")): break
        time.sleep(300)
    log("所有模型失败，停止"); sys.exit(3)
gemini = llm  # review.py 兼容

def unstick():
    subprocess.run(["bash","-c","[ -d \"$(git rev-parse --git-path rebase-merge)\" -o -d \"$(git rev-parse --git-path rebase-apply)\" ] && git rebase --abort; git checkout -q main 2>/dev/null || true"], cwd=ROOT)

def chapter_files():
    os.makedirs(N("novel/chapters"), exist_ok=True)
    return sorted(f for f in os.listdir(N("novel/chapters")) if re.match(r"第\d{3}章\.md$", f))

def outline_of(n):
    s = rd("novel/03-细纲.md")
    m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|^## |\Z)", s, re.S | re.M)
    return m.group(0).strip() if m else None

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

def opening(n):
    return f"\n【开篇要求（第1–3章）】{CFG['opening_rule']}" if n <= 3 else ""

def vol_of(n):
    return LG.vol_of(n, VOLS)

LEDGER_SPEC = """逐章账目 JSON（放在最后一个 ```json 代码块里，是一个数组，每章一个对象）：
[{"n":章号,"day":诡异降临后第几天(整数，不能比上一章小),
  "new_rules":[{"id":"R+数字，全书连续编号，不得与已有编号重复","text":"通知原文一句","scope":"单人/单户/楼层/楼栋/小区/片区/全市 之一","cost_months":按代价表的月数}],
  "ended_rules":["本章失效/被撕/过期的规则编号"],
  "penalty_months":本章反噬扣的阳寿月数(没有填0),"earned_months":本章回填的阳寿月数(没有填0),
  "gone":["本章死亡或永久退场的角色名"],"once":["本章发生的一次性大事件，一句话，例如“诡异降临”“第一次业主大会”"]}]
阳寿只按代价表记账，细纲正文里提到的阳寿数字必须和账目一致。"""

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
只在以下情况判 false：1 明显偏离总纲本卷核心冲突或节拍（例如提前写了后面卷的内容、卷一就出了小区/片区）；2 与事实账本矛盾（阳寿数字、已失效规则又生效、已退场角色又出场、一次性事件重复）；3 规则机制与设定集规则体系矛盾；4 照搬已知网文。小瑕疵不算。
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
    text = f"# 第{n}章 {title}\n" + body.strip() + "\n"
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

def write_chapter(n):
    ol = outline_of(n)
    if not ol:
        for _ in range(150):
            log(f"第{n}章细纲未就绪，等细纲流水线（60秒后拉取）"); time.sleep(60)
            subprocess.run(["bash","-c","git pull -q --rebase || git rebase --abort"], cwd=ROOT); ol = outline_of(n)
            if ol: break
    if not ol: log(f"第{n}章细纲缺失"); sys.exit(2)
    title = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n]+)", ol).group(1).strip()
    prev = rd(f"novel/chapters/第{n-1:03d}章.md")[-1500:] or ("（上一章尚未写出，这是上一章细纲，按它衔接）\n" + (outline_of(n-1) or "（本章是开篇）"))
    voice = rd("novel/chapters/第001章.md")[:1500] if n > 1 else ""
    base = f"""你是番茄男频网文的主笔（{GENRE}）。写本书第{n}章正文。
{ANTI_COPY}
【设定集】\n{rd('novel/01-设定集.md')}
【事实账本（截至本章，阳寿和通知以此为准）】\n{LG.summary(LG.load(FACTS), CFG, n)}
【前情上下文卡（不得矛盾）】\n{rd(T('context-card.md'))}
【本章细纲】\n{ol}
【上一章结尾】\n{prev}
{('【文风样本（第1章开头，照这个味道写）】' + chr(10) + voice) if voice else ''}
【反AI味手册（必须遵守）】\n{rules()}{opening(n)}
硬性要求：
- 正文{CHARS}，第一行写“# 第{n}章 {title}”，之后直接正文。不要任何说明、小标题、分割线、思考过程，不写书名，不出现“细纲”二字，不用英文。
- 对话用中文全角引号“”，不要用半角引号；旁白不用破折号；不用冒号引出解释。通知原文用「」括起，单独成段。
- 竖屏短段，每段多数20–40字，但别连着出现四五个八个字以内的碎句；每百字5–8个句号。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 用具体动作、物件、对白推剧情；{HERO}嘴毒心软、爱算账、有小算计、会算错；业主各有各的口音和算盘；至少一处与主线无关的闲笔，一个配角在忙自己的事。
- 红线：{CFG['redlines']}
- 章末停在具体动作或台词上，留钩子，不总结不升华。"""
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
        # 收稿门槛：去味指数≥ACC、禁用词0（以 custom_scan 为准）、字数在硬区间、不查重
        why = "；".join(x for x in [f"去味{idx}<{ACC}" if idx < ACC else "", f"禁用词{len(banned)}处" if banned else "",
                                    f"字数{chars}" if not (CHARD <= chars <= CHMAX) else "", "查重" if dup else ""] if x)
        log(f"第{n}章 体检(修{rnd}轮后): ok={ok} 去味指数={idx} 字数={chars}{' 禁用词' + str(len(banned)) if banned else ''}{' ' + dup if dup else ''}")
        if ok or not why: accepted = True; break
        if rnd == RMAX: break
        fix = f"""下面是本书第{n}章的稿子和自动体检报告。请逐条修掉报告里的问题，输出修改后的完整章节（第一行仍是“# 第{n}章 {title}”）。
只改有问题的句子和段落，剧情、人物、结尾都不变；不要新增套话；不要输出说明、思考过程；不写书名；不用英文。
{ANTI_COPY}
字数要求{CHARS}（当前约{chars}字）。{"字数不够：在关键交锋、对白往来、具体物件和动作处扩写成完整场景，不要灌水、不要重复、不要加总结。" if chars < CMIN else "超长了：删过场和重复的心理描写，压回%d字以内。" % CMAX if chars > CMAX else ""}
{"查重报告指出和前面章节有大段重复：把重复的句子全部换成新的写法和新的细节。" if dup else ""}
{"禁用词必须全部换掉（一个都不能留）：" + "；".join(banned) if banned else ""}
【反AI味要点】\n{rules()[:2500]}
【体检报告】\n{issues}
【当前稿子】\n{open(path, encoding='utf-8').read()}"""
        new = gen_gated(fix, f"ch{n}_fix{rnd+1}", n, title)
        if new: wr(rel, new)
    if not accepted:
        # 不收为定稿：草稿留在 work/drafts/，记入待精修队列，跳过往后写，后续补
        log(f"第{n}章修{RMAX}轮仍不达收稿门槛（{why}），草稿留 {rel}，进待精修队列，跳过")
        open(N(f"work/待精修.vol{VOL}.txt"), "a", encoding="utf-8").write(f"{n} 草稿未收：{why}\n")
        return None
    final = N(f"novel/chapters/第{n:03d}章.md")
    os.replace(path, final)
    return title, idx, count_chars(final)

def queued():
    """待精修队列里“草稿未收”的章号（这些章跳过，后续补；要重写就从队列文件删掉那一行）。"""
    q = set()
    for l in rd(f"work/待精修.vol{VOL}.txt").splitlines():
        m = re.match(r"\s*(\d+)\s+草稿未收", l)
        if m: q.add(int(m.group(1)))
    return q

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
    a = ap.parse_args()
    if a.outline_all or a.reoutline_from:
        LOG = N("work/outline.log")
        if a.reoutline_from: reoutline_from(a.reoutline_from)
        if a.outline_all: outline_all()
        return
    VOL = a.vol
    LOG = N(f"work/autowrite.vol{VOL}.log")
    os.makedirs(N(f"novel/tracking/vol{VOL}"), exist_ok=True)
    for _ in range(240):
        if os.path.exists(N(T("context-card.md"))): break
        if VOL == 1 and os.path.exists(N("novel/tracking/context-card.md")):
            import shutil; shutil.copy(N("novel/tracking/context-card.md"), N(T("context-card.md"))); break
        log("开卷卡未就绪，等细纲流水线"); time.sleep(60); subprocess.run(["bash","-c","git pull -q --rebase || git rebase --abort"], cwd=ROOT)
    t0 = time.time(); skips = 0
    for _ in range(a.max):
        if a.minutes and time.time() - t0 > a.minutes * 60: log("到时间，交给下一轮"); break
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); break
        lo, hi = VOLS[VOL-1]
        todo = [i for i in range(lo, hi+1) if not os.path.exists(N(f"novel/chapters/第{i:03d}章.md")) and i not in queued()]
        if not todo: log(f"卷{VOL}已写完（或剩下的都在待精修队列）"); break
        n = todo[0]
        unstick()
        r = write_chapter(n)
        if r is None:
            skips += 1; push(f"第{n}章草稿 进待精修")
            if skips >= 3: log("连续3章不达收稿门槛，停止本卷，等人工看"); break
            continue
        skips = 0
        title, idx, chars = r
        open(N(f"work/progress.vol{VOL}.txt"),"a",encoding="utf-8").write(f"第{n}章《{title}》 {chars}字 去味指数{idx}\n")
        log(f"第{n}章《{title}》定稿 {chars}字 去味指数{idx}")
        push(f"第{n}章 {title}")          # 定稿立即提交
        update_tracking(n, title)
        push(f"第{n}章 追踪")

if __name__ == "__main__":
    main()
