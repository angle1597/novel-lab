#!/usr/bin/env python3
"""免费模型写作流水线（省 Hark 额度）。新书《大唐：陛下别撤军，臣能打到扶桑》。在 datang/ 下运行。
用法: python3 work/autowrite.py --max 3
每章：取细纲(缺则先用 Gemini 生成一批) → Gemini 写初稿 → check_chapter.sh 体检
      → 不过则把问题清单交给 Gemini 修改(最多4轮) → 通过后让 Gemini 更新追踪文件 → 更新 progress
      → 累计到5的倍数时发邮件。
退出码: 0 正常; 2 某章4轮仍不过(草稿留在 work/drafts/, 需要人工/Hark 处理); 3 模型全部失败(多半是免费额度用完)。
日志: work/autowrite.log
"""
import argparse, json, os, re, subprocess, sys, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N = lambda p: os.path.join(ROOT, p)
LOG = N("work/autowrite.log")
TO = "2824004875@qq.com"
BOOK = "《大唐：陛下别撤军，臣能打到扶桑》"
LAST = 320
VOLS = [(1,40),(41,80),(81,120),(121,160),(161,200),(201,240),(241,285),(286,320)]
VOL = 0   # 0=顺序模式；1–8=并行模式，只写该卷，追踪文件放 novel/tracking/vol{K}/
def T(name):
    """追踪文件路径：并行模式下每卷独立一套。"""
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

def gemini(prompt, tag):
    pf = N(f"work/tmp/{tag}.prompt.txt"); os.makedirs(os.path.dirname(pf), exist_ok=True)
    open(pf, "w", encoding="utf-8").write(prompt)
    for attempt in range(3):
        role = "plan" if (tag.startswith("outline") or "card" in tag) else "fix" if "_fix" in tag else "track" if "track" in tag else "draft"
        r = subprocess.run([sys.executable, N("work/llm.py"), pf], capture_output=True, text=True, timeout=1500, env={**os.environ, "LLM_ROLE": role})
        if r.returncode == 0 and r.stdout.strip():
            m = re.search(r"model=(\S+)", r.stderr); log(f"gemini ok {tag} {m.group(1) if m else ''}")
            return r.stdout
        log(f"gemini fail {tag}: {r.stderr[-300:]}")
        time.sleep(60 * (attempt + 1))
    log("所有模型失败，停止"); sys.exit(3)

def ensure_dirs():
    os.makedirs(N(T("x")).rsplit("/",1)[0], exist_ok=True)

def unstick():
    """上一次 rebase 冲突卡住时先退出 rebase，避免后面章节提交不上。"""
    subprocess.run(["bash","-c","[ -d \"$(git rev-parse --git-path rebase-merge)\" -o -d \"$(git rev-parse --git-path rebase-apply)\" ] && git rebase --abort; git checkout -q main 2>/dev/null || true"], cwd=ROOT)

def chapter_files():
    os.makedirs(N("novel/chapters"), exist_ok=True)
    return sorted(f for f in os.listdir(N("novel/chapters")) if re.match(r"第\d{3}章\.md$", f))

def outline_of(n):
    s = rd("novel/03-细纲.md")
    m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", s, re.S | re.M)
    return m.group(0).strip() if m else None

def segment_for(n):
    g = rd("novel/02-总纲.md")
    out = []
    for line in g.splitlines():
        m = re.match(r"\d+\. \*\*.*?（(\d+)–(\d+)）", line)
        if m and int(m[1]) - 2 <= n <= int(m[2]) + 12: out.append(line)
    return "\n".join(out)

def shiliao(ol):
    """按细纲“史料锚点”关键词，从史料原文里取片段。通鉴、两唐书优先；每个关键词最多2段，去重，总长≤3000字。"""
    m = re.search(r"史料锚点[：:]\s*([^\n]+)", ol or "")
    if not m: return ""
    import glob
    pri = lambda f: (0 if "资治通鉴" in f else 1 if "唐书" in f else 2, f)
    files = sorted(glob.glob(N("史料/简体/*.txt")), key=pri)
    keys = [k.strip() for k in re.split(r"[、，, ]", m.group(1)) if k.strip()][:5]
    out, seen = [], set()
    for k in keys:
        got = 0
        for f in files:
            t = open(f, encoding="utf-8").read()
            for mm in re.finditer(re.escape(k), t):
                a = max(0, mm.start() - 120) // 200
                if (f, a) in seen: continue
                seen.add((f, a))
                out.append(f"〔{os.path.basename(f)[:-4]}·{k}〕" + t[max(0, mm.start()-120): mm.end()+260].replace("\n", ""))
                got += 1
                if got >= 2: break
            if got >= 2: break
    return "\n".join(out)[:3000]

RULES = None
def rules():
    global RULES
    if RULES is None:
        RULES = rd("novel/05-反AI味手册.md")
    return RULES

def make_outlines(start):
    end = min(start + 9, LAST)
    log(f"生成细纲 第{start}–{end}章")
    tmpl_example = outline_of(start - 1) or outline_of(4) or ""
    p = f"""你是番茄男频网文{BOOK}的主笔，请为第{start}–{end}章写细纲。
【设定集】\n{rd('novel/01-设定集.md')}
【总纲中相关剧情段】\n{segment_for(start)}\n{segment_for(end)}
【伏笔与时间线】\n{rd('novel/04-伏笔与时间线.md')}
【前情上下文卡】\n{rd(T('context-card.md'))}
【前10章细纲（紧接其后，不得矛盾）】\n{chr(10).join(filter(None,(outline_of(i) for i in range(max(1,start-10),start))))}
【格式示例（照这个格式，每章一节）】\n{tmpl_example}
要求：每章3300–3500字体量；每章标明：核心事件、目标情绪、主角目标/关键选择、章首钩子、爽点及其打断点（延迟/不给/代价三选一）、转折、生活细节（一个真实可信的唐代生活小细节，不得灵异，不得出现现代物品或文字）、配角自主议题、分场、章尾钩子。每3章至少一个可拍成短剧的名场面。场景集中，便于短剧拍摄。陆兴汉有私心和小算计、会算错，不是最优解机器。不设系统面板。每章加一行“- 史料锚点：关键词、关键词”（人名或地名，用繁体或简体都行，用于检索史料）。必须遵守设定集“创作宪法”。
{"【终卷要求】这是全书终卷（第286–320章）：主线连续推进，第320章是全书大结局；不写番外、回眸、尾声类散章，不跳回前情。" if start >= 286 else ""}
只输出第{start}–{end}章的细纲，每章以“### 第 N 章：章名”开头，不要其他说明。"""
    out = gemini(p, f"outline_{start}")
    if not re.search(rf"### 第 ?{start} ?章", out):
        log("细纲格式不对"); sys.exit(2)
    with open(N("novel/03-细纲.md"), "a", encoding="utf-8") as f:
        f.write(f"\n\n## 第{start}–{end}章细纲（Gemini 生成，{datetime.date.today()}）\n\n" + out.strip() + "\n")

def outline_all():
    """一次把缺的细纲全部生成（每次10章），再为卷二起每卷写开卷状态卡。"""
    n = 1
    while n <= LAST:
        if n > LAST: break
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); return
        if outline_of(n): n += 1; continue
        make_outlines(n)
        subprocess.run(["bash","-c",f'git add -A && git commit -qm "datang 细纲 第{n}章起" && git pull -q --rebase && git push -q || true'], cwd=ROOT)
        if not outline_of(n): log(f"第{n}章细纲仍缺，停止"); sys.exit(2)
    for k,(a,b) in enumerate(VOLS, 1):
        if k == 1: continue
        card = N(f"novel/tracking/vol{k}/context-card.md")
        if os.path.exists(card): continue
        prev_ol = "\n\n".join(filter(None, (outline_of(i) for i in range(max(1,a-15), a))))
        p = f"""你是{BOOK}的连续性编辑。第{a}章起是新的一卷，前面的章节还在另一条流水线里写。请根据设定集、总纲和上一卷最后15章细纲，推算第{a}章开始时的状态，写一张上下文卡，≤5000字，7栏：①当前时间（贞观纪年与月份）与位置 ②核心人物当前状态（官职、伤病、关系、谁在身边、谁死了） ③兵力物资与数字账 ④活跃伏笔(≤10条) ⑤上一卷结局摘要 ⑥更早内容按卷一句话 ⑦本卷开局承诺与连贯风险。只输出卡片正文。
【设定集】\n{rd('novel/01-设定集.md')}
【总纲】\n{rd('novel/02-总纲.md')}
【伏笔与时间线】\n{rd('novel/04-伏笔与时间线.md')}
【上一卷最后15章细纲】\n{prev_ol}"""
        out = gemini(p, f"volcard_{k}")
        wr(f"novel/tracking/vol{k}/context-card.md", f"# 上下文卡（卷{k}开卷，推算）\n" + out.strip() + "\n")
        subprocess.run(["bash","-c",f'git add -A && git commit -qm "datang 卷{k}开卷卡" && git pull -q --rebase && git push -q || true'], cwd=ROOT)
    log("细纲与开卷卡全部就绪")

def check(path):
    r = subprocess.run(["bash", N("../work/check_chapter.sh"), path], capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    ok = "总判定：通过" in out
    idx = re.search(r"index=(\d+)", out)
    issues = [l.strip() for l in out.splitlines() if re.search(r"FAIL|blocking|review_required|WARN|字数|index=|命中", l)]
    return ok, (int(idx.group(1)) if idx else 0), "\n".join(issues[:60])

def count_chars(path):
    t = open(path, encoding="utf-8").read().split("\n", 1)[-1]
    return len(re.sub(r"\s", "", t))

def write_chapter(n):
    ol = outline_of(n)
    if not ol and VOL:
        for _ in range(120):
            log(f"第{n}章细纲未就绪，等细纲流水线（60秒后拉取）"); time.sleep(60)
            subprocess.run(["bash","-c","git pull -q --rebase || true"], cwd=ROOT); ol = outline_of(n)
            if ol: break
    if not ol:
        make_outlines(n); ol = outline_of(n)
        if not ol: log(f"第{n}章细纲缺失"); sys.exit(2)
    title = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n]+)", ol).group(1).strip()
    prev = rd(f"novel/chapters/第{n-1:03d}章.md")[-1500:] or ("（上一章尚未写出，这是上一章细纲，按它衔接）\n" + (outline_of(n-1) or ""))
    voice = rd("novel/chapters/第001章.md")[:1800] or rd("novel/文风样本.md")
    base = f"""你是番茄男频网文{BOOK}的主笔。写第{n}章正文。
【设定集】\n{rd('novel/01-设定集.md')}
【前情上下文卡（唯一事实来源，不得矛盾）】\n{rd(T('context-card.md'))}
【伏笔表】\n{rd('novel/04-伏笔与时间线.md')}
【本章细纲】\n{ol}
【相关史料原文（只作背景与细节参考，对白不要文言化；分歧点前战役结果必须按史料）】\n{shiliao(ol)}
【上一章结尾】\n{prev}
【文风样本（第1章开头，照这个味道写）】\n{voice}
【反AI味手册（必须遵守）】\n{rules()}
硬性要求：
- 正文3300–3600字（汉字为主），第一行写“# 第{n}章 {title}”，之后直接正文，不要任何说明、小标题、分割线。
- 对话用中文全角引号“”，不要用半角引号；旁白不用破折号；不用冒号引出解释。
- 竖屏短段，每段多数20–40字，但别连着出现四五个八个字以内的碎句；每百字5–8个句号。
- 绝对不写：仿佛、不禁、一丝、一抹、嘴角勾起、眼中闪过、深吸一口气、瞬间、猛地、这一刻、命运、他知道/他意识到……是、不是A而是B、才刚刚开始。
- 用具体动作、物件、口音对白推剧情；陆兴汉有私心和小算计；古人对白用口语化的唐代军中话，不现代、不文言；至少一处与主线无关的闲笔，一个配角在忙自己的事。
- 章末停在具体动作或台词上，留钩子，不总结不升华。
- 不得出现任何现代蔑称（棒子、鬼子、小日本、倭奴之类），称呼一律用唐人称谓：高句丽人、百济人、倭人/倭国。
- 本书是写实历史文：细纲里的“怪异预算”只能写成一个真实可信的唐代生活小细节（一句带过）；凡细纲里出现灵异、自己发光变字、现代物品、现代文字、未来地图之类，一律不写，换成普通的生活细节。陆兴汉能造的东西以设定集为准，不得凭空出现火枪、现代化火器。"""
    draft = gemini(base, f"ch{n}_draft")
    path = N(f"work/drafts/第{n:03d}章.md"); wr(f"work/drafts/第{n:03d}章.md", draft.strip() + "\n")
    for rnd in range(1, 4):
        ok, idx, issues = check(path)
        chars = count_chars(path)
        log(f"第{n}章 第{rnd}轮体检: ok={ok} 去味指数={idx} 字数={chars}")
        if ok: break
        if rnd == 3 or (rnd == 2 and chars >= 2900):
            log(f"第{n}章 {rnd}轮未全过，先收下（标记待精修），继续冲刺"); open(N(f"work/待精修.vol{VOL}.txt" if VOL else "work/待精修.txt"),"a",encoding="utf-8").write(f"{n}\n"); break
        fix = f"""下面是{BOOK}第{n}章的稿子和自动体检报告。请逐条修掉报告里的问题，输出修改后的完整章节（第一行仍是“# 第{n}章 {title}”）。
只改有问题的句子和段落，剧情、人物、结尾都不变；不要新增套话；不要输出说明。
字数要求3300–3600（当前约{chars}字）。{"字数明显不够：必须补到3300字以上，在关键交锋、人物对白往来、具体物件和动作处扩写成完整场景，不要灌水、不要重复、不要加总结。" if chars < 3000 else "多了就删过场。"}
【反AI味要点】\n{rules()[:2500]}
【体检报告】\n{issues}
【当前稿子】\n{open(path, encoding='utf-8').read()}"""
        wr(f"work/drafts/第{n:03d}章.md", gemini(fix, f"ch{n}_fix{rnd}").strip() + "\n")
    final = N(f"novel/chapters/第{n:03d}章.md")
    os.replace(path, final)
    return title, idx, count_chars(final)

def _s(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)

def update_tracking(n, title):
    text = rd(f"novel/chapters/第{n:03d}章.md")
    p = f"""你是{BOOK}的连续性编辑。刚定稿第{n}章《{title}》。根据正文更新追踪资料，只输出一个 JSON 对象，不要代码块标记：
{{"summary":"本章摘要≤200字：事件、出场人物、新伏笔、最后一幕状态",
 "facts":["本章新确立的事实，每条一句，以（第{n}章）结尾：天数、物资数量、伤势、岛面积、谁死了、谁知道了什么"],
 "knowledge":"读者/各角色新知道了什么，一两句",
 "weird":"本章的怪异预算细节一句",
 "context_card":"重写后的完整上下文卡，≤6000字，7栏：①当前天数与位置 ②核心人物当前状态 ③物资与数字账 ④活跃伏笔(≤10条) ⑤最近3章各150字摘要 ⑥更早内容按剧情段一句话 ⑦下一章承诺与连贯风险"}}
【旧上下文卡】\n{rd(T('context-card.md'))}
【第{n}章正文】\n{text}"""
    raw = gemini(p, f"ch{n}_track")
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
    with open(N(T("weird.md") if VOL else "novel/04-伏笔与时间线.md"), "a", encoding="utf-8") as f:
        f.write(f"\n- 怪异预算 第{n}章：{_s(d.get('weird',''))}\n")
    cc = d.get("context_card")
    if cc and not isinstance(cc, str): cc = json.dumps(cc, ensure_ascii=False, indent=1)
    if cc:
        wr(T("context-card.md"), "# 上下文卡（定长，每章定稿后重写）\n" + cc.strip() + "\n")

def update_progress(n, title, idx, chars):
    s = rd("novel/progress.md")
    files = chapter_files()
    total = sum(count_chars(N(f"novel/chapters/{f}")) for f in files)
    s = re.sub(r"- 已完成：.*", f"- 已完成：{len(files)}章（第1–{len(files)}章），共{total}字", s, count=1)
    s += f"\n  - 第{n}章《{title}》 {chars}字，去味指数{idx}（免费模型流水线）"
    s = re.sub(r"- 下一步：.*", f"- 下一步：第{n+1}章", s, count=1)
    wr("novel/progress.md", s)
    return len(files), total

def maybe_email(done, total):
    import shutil
    if not shutil.which("gws"): return  # Actions 里不发邮件，由 Hark 定时从仓库取章节发
    s = rd("novel/progress.md")
    m = re.search(r"已发邮件到第几章：(\d+)", s); sent = int(m.group(1)) if m else 0
    while done - sent >= 5:
        a, b = sent + 1, sent + 5
        body = []
        for i in range(a, b + 1):
            body.append(rd(f"novel/chapters/第{i:03d}章.md"))
        att = N(f"work/tmp/第{a}-{b}章.txt"); open(att, "w", encoding="utf-8").write("\n\n".join(body))
        r = subprocess.run(["gws", "gmail", "+send", "--to", TO, "--subject", f"{BOOK}第{a}–{b}章",
                            "--body", f"第{a}–{b}章，累计{total}字。正文见附件。", "-a", att],
                           capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            log(f"邮件失败: {r.stderr[-300:]}"); return
        log(f"已发邮件 第{a}–{b}章")
        sent = b
        s = re.sub(r"已发邮件到第几章：\d+", f"已发邮件到第几章：{sent}", rd("novel/progress.md"))
        wr("novel/progress.md", s)

def main():
    global VOL, LOG
    ap = argparse.ArgumentParser(); ap.add_argument("--max", type=int, default=3); ap.add_argument("--minutes", type=int, default=0)
    ap.add_argument("--vol", type=int, default=0); ap.add_argument("--outline-all", action="store_true"); ap.add_argument("--reoutline-from", type=int, default=0)
    a = ap.parse_args()
    if a.reoutline_from:
        txt = rd("novel/03-细纲.md"); m = re.search(rf"^### 第 ?{a.reoutline_from} ?章", txt, re.M)
        if m:
            head = re.sub(r"(\n## [^\n]*\n\s*)+$", "\n", txt[:m.start()].rstrip("\n") + "\n")
            wr("novel/03-细纲.md", head); log(f"已删除第{a.reoutline_from}章起的细纲，重新生成")
    if a.outline_all: outline_all(); return
    VOL = a.vol
    if VOL:
        LOG = N(f"work/autowrite.vol{VOL}.log")
        os.makedirs(N(f"novel/tracking/vol{VOL}"), exist_ok=True)
        for _ in range(120):
            if VOL == 1 or os.path.exists(N(T("context-card.md"))): break
            log("开卷卡未就绪，等细纲流水线"); time.sleep(60); subprocess.run(["bash","-c","git pull -q --rebase || true"], cwd=ROOT)
        if VOL == 1 and not os.path.exists(N(T("context-card.md"))):
            import shutil; shutil.copy(N("novel/tracking/context-card.md"), N(T("context-card.md")))
    t0 = time.time()
    for _ in range(a.max):
        if a.minutes and time.time() - t0 > a.minutes * 60: log("到时间，交给下一轮"); break
        if os.path.exists(N("STOP")): log("发现 STOP 文件，停止"); break
        if VOL:
            lo, hi = VOLS[VOL-1]
            todo = [i for i in range(lo, hi+1) if not os.path.exists(N(f"novel/chapters/第{i:03d}章.md"))]
            if not todo: log(f"卷{VOL}已写完"); break
            n = todo[0]
        else:
            n = len(chapter_files()) + 1
            if n > LAST: log("全书已写完"); break
        unstick()
        title, idx, chars = write_chapter(n)
        update_tracking(n, title)
        if VOL:
            files = chapter_files(); done = len(files); total = sum(count_chars(N(f"novel/chapters/{f}")) for f in files)
            open(N(f"work/progress.vol{VOL}.txt"),"a",encoding="utf-8").write(f"第{n}章《{title}》 {chars}字 去味指数{idx}\n")
        else:
            done, total = update_progress(n, title, idx, chars)
        log(f"第{n}章《{title}》定稿 {chars}字 去味指数{idx}；累计{done}章 {total}字")
        maybe_email(done, total)
        subprocess.run(["bash","-c",f'git add -A && git commit -qm "datang 第{n}章 {title}" ; for i in 1 2 3 4 5 6; do (git pull -q --rebase -X theirs || {{ git rebase --abort; false; }}) && git push -q && break; sleep $((RANDOM%20+5)); done || true'], cwd=ROOT)

if __name__ == "__main__":
    main()
