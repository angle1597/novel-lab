#!/usr/bin/env python3
"""wuye 新书免费模型写作流水线（从 datang/work/autowrite.py 复制改造，和大唐完全独立）。在 wuye/ 下运行。
书名、章数、分卷、字数、红线等全部读 wuye/book.json，脚本和提示词里不写死书名。
用法: python3 work/autowrite.py --outline-all          # 补全细纲，并尽早写出各卷开卷卡
      python3 work/autowrite.py --vol 1 --max 40       # 只写卷1
每章：取细纲 → 免费模型写初稿 → work/check_chapter.sh 体检 → 不过则按问题单改（最多3轮）
      → 章间查重（13字片段）→ 定稿 → 更新追踪文件 → 只提交 wuye/ 目录。
退出码: 0 正常; 2 细纲缺失/格式错; 3 模型全部失败。
"""
import argparse, json, os, re, subprocess, sys, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N = lambda p: os.path.join(ROOT, p)
CFG = json.load(open(N("book.json"), encoding="utf-8"))
BOOK = CFG["title"]; SLUG = CFG.get("slug", "wuye"); HERO = CFG["protagonist"]; GENRE = CFG["genre"]
LAST = CFG["last"]; VOLS = [tuple(v) for v in CFG["vols"]]
CMIN, CMAX, CHARD = CFG["chars_min"], CFG["chars_max"], CFG["chars_hard_min"]
os.environ.setdefault("LLM_PREFER", CFG.get("llm_prefer", "gemma,groq,zai,lite,flash"))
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
    """只提交 wuye/ 目录，带 rebase 重试。"""
    msg = re.sub(r'["`$\\]', "", msg)
    subprocess.run(["bash", "-c", f'git add -A . && git commit -qm "{SLUG} {msg}" ; for i in 1 2 3 4 5 6; do (git pull -q --rebase -X theirs || {{ git rebase --abort; false; }}) && git push -q && break; sleep $((RANDOM%20+5)); done || true'], cwd=ROOT)

def llm(prompt, tag):
    pf = N(f"work/tmp/{tag}.prompt.txt"); os.makedirs(os.path.dirname(pf), exist_ok=True)
    open(pf, "w", encoding="utf-8").write(prompt)
    role = "plan" if (tag.startswith(("outline", "bible")) or "card" in tag) else "fix" if "_fix" in tag else "track" if "track" in tag else "draft"
    for attempt in range(8):   # 免费额度常被限流：最多等约40分钟再放弃
        r = subprocess.run([sys.executable, N("work/llm.py"), pf], capture_output=True, text=True, timeout=1800, env={**os.environ, "LLM_ROLE": role})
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
    out = []
    for line in rd("novel/02-总纲.md").splitlines():
        m = re.search(r"[（(]\s*(?:第)?(\d+)\s*[–\-—~至到]\s*(\d+)\s*(?:章)?\s*[）)]", line)
        if m and int(m[1]) - 2 <= n <= int(m[2]) + 12: out.append(line)
    return "\n".join(out)

RULES = None
def rules():
    global RULES
    if RULES is None: RULES = rd("novel/05-反AI味手册.md")
    return RULES

def opening(n):
    return f"\n【开篇要求（第1–3章）】{CFG['opening_rule']}" if n <= 3 else ""

def make_outlines(start):
    end = min(start + 9, LAST)
    log(f"生成细纲 第{start}–{end}章")
    ex = outline_of(start - 1) or ""
    p = f"""你是番茄男频网文的主笔（{GENRE}），请为本书第{start}–{end}章写细纲。
{ANTI_COPY}
【种子简报】\n{seed()}
【设定集】\n{rd('novel/01-设定集.md')}
【总纲中相关剧情段】\n{segment_for(start)}\n{segment_for(end)}
【伏笔与时间线】\n{rd('novel/04-伏笔与时间线.md')[-4000:]}
【前情上下文卡】\n{rd(T('context-card.md'))}
【前10章细纲（紧接其后，不得矛盾）】\n{chr(10).join(filter(None,(outline_of(i) for i in range(max(1,start-10),start))))}
{('【格式示例（照这个格式）】' + chr(10) + ex) if ex else ''}
要求：每章{CMIN}–{CMAX}字体量；每章用若干“- ”条目标明：时间地点、本章通知（若有：通知原文一句，用「」括起）、章首钩子、核心事件、目标情绪、主角目标/关键选择（{HERO}要有私心或算错一次）、爽点及其打断点（延迟/不给/代价三选一）、代价（阳寿/反噬/被改通知）、转折、生活细节（{CFG['detail_rule']}）、怪异预算（{CFG['weird_rule']}；一个永不回收的怪细节）、配角自主议题、短剧名场面（每3章至少一个，写明画面）、分场、章尾钩子。
场景集中，便于短剧拍摄。不设系统面板。必须遵守设定集“创作宪法”和红线：{CFG['redlines']}{opening(start)}
{"【终卷要求】这是全书终卷：主线连续推进，第%d章是全书大结局；不写番外、尾声类散章。" % LAST if start >= VOLS[-1][0] else ""}
不要写书名。只输出第{start}–{end}章的细纲，每章以“### 第 N 章：章名”开头，不要其他说明。"""
    out = strip_title(llm(p, f"outline_{start}"))
    out = re.sub(r"^#{1,4}\s*第\s*(\d+)\s*章\s*[：:]", r"### 第 \1 章：", out, flags=re.M)
    if not re.search(rf"### 第 ?{start} ?章", out):
        log("细纲格式不对"); return False
    with open(N("novel/03-细纲.md"), "a", encoding="utf-8") as f:
        f.write(f"\n\n## 第{start}–{end}章细纲（免费模型生成，{datetime.date.today()}）\n\n" + out.strip() + "\n")
    return True

def volcard(k):
    a, b = VOLS[k-1]
    card = f"novel/tracking/vol{k}/context-card.md"
    if os.path.exists(N(card)): return
    prev_ol = "\n\n".join(filter(None, (outline_of(i) for i in range(max(1,a-15), a))))
    p = f"""你是本书（{GENRE}）的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲和上一卷最后15章细纲，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：{CFG['context_cols']}。不要写书名。只输出卡片正文。
【设定集】\n{rd('novel/01-设定集.md')}
【总纲】\n{rd('novel/02-总纲.md')}
【伏笔与时间线】\n{rd('novel/04-伏笔与时间线.md')[-4000:]}
【上一卷最后15章细纲】\n{prev_ol}"""
    wr(card, f"# 上下文卡（卷{k}开卷，推算）\n" + strip_title(llm(p, f"volcard_{k}")).strip() + "\n")
    push(f"卷{k}开卷卡")

def outline_all():
    """顺序补全细纲（每次10章）；每卷前一章的细纲一出来就写该卷开卷卡，让并行写作尽早开工。"""
    n, fails = 1, 0
    while n <= LAST:
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); return
        for k, (a, b) in enumerate(VOLS, 1):
            if k > 1 and n > a - 1 and outline_of(a - 1): volcard(k)
        if outline_of(n): n += 1; continue
        if not make_outlines(n):
            fails += 1
            if fails > 2: log(f"第{n}章细纲连续失败，停止"); sys.exit(2)
            continue
        push(f"细纲 第{n}章起")
        if not outline_of(n): log(f"第{n}章细纲仍缺，停止"); sys.exit(2)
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
    """章间查重：和已有各章共享13字连续片段的比例，>4% 视为重复。"""
    sys.path.insert(0, N("work")); import dupcheck
    r = dupcheck.against_others(N("novel/chapters"), open(path, encoding="utf-8").read(), n)
    return r

def write_chapter(n):
    ol = outline_of(n)
    if not ol:
        for _ in range(150):
            log(f"第{n}章细纲未就绪，等细纲流水线（60秒后拉取）"); time.sleep(60)
            subprocess.run(["bash","-c","git pull -q --rebase || true"], cwd=ROOT); ol = outline_of(n)
            if ol: break
    if not ol: log(f"第{n}章细纲缺失"); sys.exit(2)
    title = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n]+)", ol).group(1).strip()
    prev = rd(f"novel/chapters/第{n-1:03d}章.md")[-1500:] or ("（上一章尚未写出，这是上一章细纲，按它衔接）\n" + (outline_of(n-1) or "（本章是开篇）"))
    voice = rd("novel/chapters/第001章.md")[:1500] if n > 1 else ""
    base = f"""你是番茄男频网文的主笔（{GENRE}）。写本书第{n}章正文。
{ANTI_COPY}
【设定集】\n{rd('novel/01-设定集.md')}
【前情上下文卡（唯一事实来源，不得矛盾）】\n{rd(T('context-card.md'))}
【伏笔表】\n{rd('novel/04-伏笔与时间线.md')[-3000:]}
【本章细纲】\n{ol}
【上一章结尾】\n{prev}
{('【文风样本（第1章开头，照这个味道写）】' + chr(10) + voice) if voice else ''}
【反AI味手册（必须遵守）】\n{rules()}{opening(n)}
硬性要求：
- 正文{CMIN}–{CMAX}字（汉字为主，绝不少于{CHARD}字），第一行写“# 第{n}章 {title}”，之后直接正文，不要任何说明、小标题、分割线，不写书名。
- 对话用中文全角引号“”，不要用半角引号；旁白不用破折号；不用冒号引出解释。通知原文用「」括起，单独成段。
- 竖屏短段，每段多数20–40字，但别连着出现四五个八个字以内的碎句；每百字5–8个句号。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 用具体动作、物件、对白推剧情；{HERO}嘴毒心软、爱算账、有小算计、会算错；业主各有各的口音和算盘；至少一处与主线无关的闲笔，一个配角在忙自己的事。
- 红线：{CFG['redlines']}
- 章末停在具体动作或台词上，留钩子，不总结不升华。"""
    draft = strip_title(llm(base, f"ch{n}_draft"))
    path = N(f"work/drafts/第{n:03d}章.md"); wr(f"work/drafts/第{n:03d}章.md", draft.strip() + "\n")
    idx = 0
    for rnd in range(1, 4):
        ok, idx, issues = check(path)
        chars = count_chars(path); dup = dup_issue(path, n)
        if dup: ok = False; issues += "\n" + dup
        log(f"第{n}章 第{rnd}轮体检: ok={ok} 去味指数={idx} 字数={chars}{' ' + dup if dup else ''}")
        if ok: break
        if rnd == 3 or (rnd == 2 and chars >= CHARD + 100 and not dup):
            log(f"第{n}章 {rnd}轮未全过，先收下（标记待精修）"); open(N(f"work/待精修.vol{VOL}.txt" if VOL else "work/待精修.txt"),"a",encoding="utf-8").write(f"{n}\n"); break
        fix = f"""下面是本书第{n}章的稿子和自动体检报告。请逐条修掉报告里的问题，输出修改后的完整章节（第一行仍是“# 第{n}章 {title}”）。
只改有问题的句子和段落，剧情、人物、结尾都不变；不要新增套话；不要输出说明；不写书名。
{ANTI_COPY}
字数要求{CMIN}–{CMAX}（当前约{chars}字，硬下限{CHARD}）。{"字数明显不够：必须补到%d字以上，在关键交锋、对白往来、具体物件和动作处扩写成完整场景，不要灌水、不要重复、不要加总结。" % CMIN if chars < CMIN else "多了就删过场。"}
{"查重报告指出和前面章节有大段重复：把重复的句子全部换成新的写法和新的细节。" if dup else ""}
【反AI味要点】\n{rules()[:2500]}
【体检报告】\n{issues}
【当前稿子】\n{open(path, encoding='utf-8').read()}"""
        wr(f"work/drafts/第{n:03d}章.md", strip_title(llm(fix, f"ch{n}_fix{rnd}")).strip() + "\n")
    final = N(f"novel/chapters/第{n:03d}章.md")
    os.replace(path, final)
    return title, idx, count_chars(final)

def _s(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)

def update_tracking(n, title):
    text = rd(f"novel/chapters/第{n:03d}章.md")
    p = f"""你是本书的连续性编辑。刚定稿第{n}章《{title}》。根据正文更新追踪资料，只输出一个 JSON 对象，不要代码块标记：
{{"summary":"本章摘要≤200字：事件、出场人物、新伏笔、最后一幕状态",
 "facts":["本章新确立的事实，每条一句，以（第{n}章）结尾：第几夜、{HERO}阳寿余额、新贴通知的编号与原文、谁被罚、谁死了、谁知道了什么"],
 "knowledge":"读者/各角色新知道了什么，一两句",
 "weird":"本章的怪异预算细节一句",
 "context_card":"重写后的完整上下文卡，≤6000字，7栏：{CFG['context_cols']}"}}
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
    ap.add_argument("--vol", type=int, default=1); ap.add_argument("--outline-all", action="store_true")
    a = ap.parse_args()
    if a.outline_all:
        LOG = N("work/outline.log"); outline_all(); return
    VOL = a.vol
    LOG = N(f"work/autowrite.vol{VOL}.log")
    os.makedirs(N(f"novel/tracking/vol{VOL}"), exist_ok=True)
    for _ in range(240):
        if os.path.exists(N(T("context-card.md"))): break
        if VOL == 1 and os.path.exists(N("novel/tracking/context-card.md")):
            import shutil; shutil.copy(N("novel/tracking/context-card.md"), N(T("context-card.md"))); break
        log("开卷卡未就绪，等细纲流水线"); time.sleep(60); subprocess.run(["bash","-c","git pull -q --rebase || true"], cwd=ROOT)
    t0 = time.time()
    for _ in range(a.max):
        if a.minutes and time.time() - t0 > a.minutes * 60: log("到时间，交给下一轮"); break
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); break
        lo, hi = VOLS[VOL-1]
        todo = [i for i in range(lo, hi+1) if not os.path.exists(N(f"novel/chapters/第{i:03d}章.md"))]
        if not todo: log(f"卷{VOL}已写完"); break
        n = todo[0]
        unstick()
        title, idx, chars = write_chapter(n)
        update_tracking(n, title)
        files = chapter_files(); total = sum(count_chars(N(f"novel/chapters/{f}")) for f in files)
        open(N(f"work/progress.vol{VOL}.txt"),"a",encoding="utf-8").write(f"第{n}章《{title}》 {chars}字 去味指数{idx}\n")
        s = rd("novel/progress.md", "# 进度\n- 已完成：0章\n")
        s = re.sub(r"- 已完成：.*", f"- 已完成：{len(files)}章，共{total}字（{datetime.datetime.now():%m-%d %H:%M} 更新）", s, count=1)
        wr("novel/progress.md", s)
        log(f"第{n}章《{title}》定稿 {chars}字 去味指数{idx}；累计{len(files)}章 {total}字")
        push(f"第{n}章 {title}")

if __name__ == "__main__":
    main()
