#!/usr/bin/env python3
"""《大唐》流水线公共函数：读写、日志、git、输出门、字数、体检、细纲读取、JSON 解析。在 datang/ 下运行。"""
import os, re, sys, json, time, subprocess, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, llm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # datang/
N = lambda p: os.path.join(ROOT, p)
LOG = [N("work/logs/pipeline.log")]

def log(msg):
    line = f"[{datetime.datetime.utcnow() + datetime.timedelta(hours=8):%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    os.makedirs(os.path.dirname(LOG[0]), exist_ok=True)
    open(LOG[0], "a", encoding="utf-8").write(line + "\n")

def summary(md):
    """写进 GitHub Actions 的 Step Summary。"""
    p = os.getenv("GITHUB_STEP_SUMMARY")
    if p: open(p, "a", encoding="utf-8").write(md.rstrip() + "\n")

def rd(p, default=""):
    try: return open(N(p), encoding="utf-8").read()
    except FileNotFoundError: return default

sys.path.insert(0, os.path.join(os.path.dirname(ROOT), "tools")); import chapfmt   # 2026-12-08 两书共用格式工具

def wr(p, s):
    os.makedirs(os.path.dirname(N(p)) or ".", exist_ok=True)
    if re.search(r"novel/chapters/第\d{3}章\.md$", p): s = chapfmt.normalize(s)   # 章节落盘前统一章首/空行格式（不改字）
    open(N(p), "w", encoding="utf-8").write(s)

def stopped():
    return os.path.exists(N("STOP"))

def vol_of(n):
    for k, (a, b) in enumerate(cfg.VOLS, 1):
        if a <= n <= b: return k
    return 0

def ch_path(n):
    return f"novel/chapters/第{n:03d}章.md"

def have(n):
    return os.path.exists(N(ch_path(n)))

# ---------------- git：只提交自己的路径；push 失败抛异常让 job 失败 ----------------
class PushFailed(Exception):
    pass

def git(*a, check=False):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=check)

def commit(msg, paths):
    paths = [p for p in paths if os.path.exists(N(p)) or git("ls-files", "--error-unmatch", p).returncode == 0]
    if not paths: return
    git("add", "-A", "--", *paths)
    if git("diff", "--cached", "--quiet").returncode == 0: return
    r = git("commit", "-qm", msg)
    if r.returncode: raise PushFailed(f"commit 失败：{r.stderr[-400:]}")
    push(paths)

SAFE_PUSH = os.path.join(os.path.dirname(ROOT), "tools", "safe_push.sh")

def push(own=()):
    """2026-12-08：改走 tools/safe_push.sh（fetch+rebase 最多5次；冲突时日志行合并、JSON 按键合并、own 用本 job 版本、其他保持远端版本）。
    原来的 pull --rebase 冲突就 abort 重试，同一冲突重试多少次都一样，卷2–5 待修队列因此全挂（run 48047445635）。"""
    if os.getenv("DATANG_NO_PUSH") == "1": return
    args = ["bash", SAFE_PUSH]
    for p in own: args += ["-o", p]
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if r.stderr: print(r.stderr.rstrip(), file=sys.stderr, flush=True)
    if r.returncode: raise PushFailed(f"push 失败：{r.stderr[-600:]}")

# ---------------- 细纲 ----------------
def outline_text(k):
    return rd(f"novel/outline/vol{k}.md")

def outline_of(n):
    s = outline_text(vol_of(n))
    m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", s, re.S | re.M)
    return m.group(0).strip() if m else None

def outline_done(k):
    return k == 1 or os.path.exists(N(f"novel/outline/vol{k}.done"))

def title_of(n):
    ol = outline_of(n) or ""
    m = re.search(r"### 第 ?\d+ ?章[：:]\s*([^（\n(]+)", ol)
    return m.group(1).strip() if m else f"第{n}章"

# ---------------- 字数与输出门 ----------------
def body_of(text):
    return text.split("\n", 1)[1] if text.startswith("# ") and "\n" in text else text

def count_chars(text):
    return len(re.sub(r"\s", "", body_of(text)))

META = re.compile(r"Task[:：]|细纲|爽点|打断点|怪异预算|章首钩子|章尾钩子|目标情绪|配角自主|反直觉选择|延迟伏笔|分场|去味指数|体检|字数|反AI|本章完|（完）|\*\*|^#{2,}\s|^\s*[\*\-•]\s|^\s*\d+[\.、]\s", re.M)
ENGLISH = re.compile(r"[A-Za-z][A-Za-z'’-]*(?:[\s,.:;!?]+[A-Za-z][A-Za-z'’-]*){2,}")

def gate(raw, n, finish=""):
    """输出门：截掉第一个“# 第N章”之前的内容；元文字/连续英文/截断一律不收。返回 (text 或 None, 原因)。"""
    if finish == "MAX_TOKENS": return None, "finishReason=MAX_TOKENS（被截断）"
    raw = (raw or "").replace("\r", "")
    m = re.search(rf"^#\s*第\s*{n}\s*章[^\n]*$", raw, re.M)
    if not m: return None, f"找不到“# 第{n}章”章头"
    text = raw[m.start():].strip()
    head, _, body = text.partition("\n")
    head = re.sub(r"^#\s*第\s*(\d+)\s*章\s*", lambda x: f"# 第{x.group(1)}章 ", head).strip()
    body = re.sub(r"\n```.*", "", body, flags=re.S).strip()        # 去掉尾巴上的代码块
    body = re.sub(r"\n*[（(](本章完|完|未完待续|待续)[)）]\s*$", "", body).strip()
    if re.search(r"^#\s*第\s*\d+\s*章", body, re.M): return None, "正文里出现第二个章头（多章或重复稿）"
    hit = META.search(body)
    if hit: return None, f"混入元文字：{hit.group(0).strip()[:20]}"
    eng = ENGLISH.search(body)
    if eng: return None, f"混入连续英文：{eng.group(0)[:40]}"
    bad = [w for w in cfg.BANNED_TEXT if w in body and not (w == "全书完" and n == cfg.LAST)]
    if bad: return None, "出现禁用词：" + "、".join(bad)
    if '"' in body: body = re.sub(r'"([^"\n]*)"', r"“\1”", body)
    return head + "\n\n" + body + "\n", "ok"

def in_target(c): return cfg.TARGET[0] <= c <= cfg.TARGET[1]
def in_hard(c): return cfg.HARD[0] <= c <= cfg.HARD[1]

# ---------------- 体检 ----------------
def check(path):
    env = {**os.environ, "CHK_MIN": str(cfg.TARGET[0]), "CHK_MAX": str(cfg.TARGET[1])}
    r = subprocess.run(["bash", N("work/check_chapter.sh"), N(path)], capture_output=True, text=True, timeout=600, env=env)
    out = r.stdout + r.stderr
    ok = "总判定：通过" in out
    idx = re.search(r"index=(\d+)", out)
    issues = [l.strip() for l in out.splitlines() if re.search(r"FAIL|blocking|review_required|WARN|index=|命中", l)]
    return ok, (int(idx.group(1)) if idx else 0), "\n".join(issues[:60])

# ---------------- JSON ----------------
def parse_json(s, need=None):
    s = re.sub(r"```(?:json)?", "", s or "")
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\{\[]", s):
        frag = s[m.start():]
        for f in (frag, re.sub(r",\s*([}\]])", r"\1", frag)):
            try:
                o, _ = dec.raw_decode(f)
            except Exception:
                continue
            if need is None or (isinstance(o, dict) and all(k in o for k in need)): return o
    return None

def ask(prompt, role, tag, json_mode=False):
    """调模型并把提示词留档（work/tmp 不提交）。"""
    os.makedirs(N("work/tmp"), exist_ok=True)
    open(N(f"work/tmp/{tag}.prompt.txt"), "w", encoding="utf-8").write(prompt)
    r = llm.generate(prompt, role=role, json_mode=json_mode, tag=tag)
    log(f"模型 {tag} → {r['model']} finish={r['finish']}")
    return r

def ask_json(prompt, role, tag, need=None, tries=2):
    for i in range(tries):
        r = ask(prompt + ("" if i == 0 else "\n再次强调：只输出一个合法 JSON 对象，第一个字符必须是 {。"), role, f"{tag}_j{i}", json_mode=True)
        o = parse_json(r["text"], need)
        if o is not None: return o
        log(f"{tag} JSON 解析失败（第{i+1}次）：{r['text'][:120]!r}")
    return None

# ---------------- 收稿质检（正文唯一标准：去味≥MIN_INDEX、自制扫描零 FAIL、无现代物、字数在硬区间、无叙述第一人称、过输出门） ----------------
REFS = os.path.join(os.path.dirname(ROOT), "refs")

def humanizer(path):
    try:
        r = subprocess.run(["node", os.path.join(REFS, "humanizer-novel/engine/cli.js"), N(path), "--model", "claude"], capture_output=True, text=True, timeout=120)
        return json.loads(r.stdout)
    except Exception as e:
        log(f"去味指数计算失败：{e}"); return {"index": 0, "breakdown": [], "modifier_words": []}

def custom_fails(path):
    r = subprocess.run([sys.executable, N("work/custom_scan.py"), N(path)], capture_output=True, text=True, timeout=60)
    return [l.replace("[FAIL]", "").strip() for l in r.stdout.splitlines() if l.startswith("[FAIL]")]

def modern_hits(text):
    b = body_of(text)
    hits = [w for w in cfg.MODERN_HARD if w in b]
    hits += sorted(set(re.findall(cfg.MODERN_RE, b)))
    return hits

def first_person(text):
    return re.sub(r"苏我", "", re.sub(r"“[^”\n]*”", "", body_of(text))).count("我")   # 12-12：“苏我氏”的姓不算第一人称

def qc(text, n):
    """返回 (ok, problems:list[str], idx, hz:dict)。"""
    tmp = f"work/tmp/qc_{n:03d}_{os.getpid()}.md"
    wr(tmp, text)
    probs = []
    g, why = gate(text, n)
    if not g: probs.append("输出门：" + why)
    c = count_chars(text)
    if not in_hard(c): probs.append(f"字数{c}（要求{cfg.HARD[0]}–{cfg.HARD[1]}）")
    probs += ["禁用/句式：" + x for x in custom_fails(tmp)]
    mh = modern_hits(text)
    if mh: probs.append("现代物/现代词：" + "、".join(mh))
    if first_person(text) > 10: probs.append("叙述第一人称")
    # 2026-12-08 体检补：英文、Markdown 星号、提纲/元信息混入正文（第50章“【插入点之前】”、第84章“*路面状况…*”、第124章“merged”）
    b_ = body_of(text); junk = []
    if re.search(r"[A-Za-z]{2,}", b_): junk.append("英文" + "、".join(sorted(set(re.findall(r"[A-Za-z]{2,}", b_)))[:3]))
    if "*" in b_: junk.append("Markdown 星号")
    mm = re.findall(r"插入点|事实账本|细纲|提纲|本章(?:要点|目标|节拍|摘要)|字数[:：]|【[^】\n]{0,12}(?:更新|插入|章节|第\d+章)[^】\n]{0,6}】|^\s*#{1,6}\s", b_, re.M)
    if mm: junk.append("元信息" + "、".join(sorted(set(mm))[:3]))
    # 2026-12-12 总编抽查：282/284/305 章被多轮补丁叠成“两个版本拼一起”——整段重复、正文中间夹章题、末尾堆细纲式概括句
    _ps = [x.strip() for x in b_.split("\n") if len(x.strip()) >= 15]
    _dup = [x for x in set(_ps) if _ps.count(x) > 1]
    if _dup: junk.append(f"整段重复{len(_dup)}段（如：{_dup[0][:16]}…，两个版本拼在一起，只留一版）")
    if re.search(r"^\s*#?\s*第\d+章", b_, re.M): junk.append("正文中间夹章题")
    if junk: probs.append("输出门：正文混入" + "；".join(junk) + "（删掉，只留小说正文）")
    if body_of(text).count("“") < 6: probs.append("输出门：对白缺少全角引号“”（人物说出口的话必须用“”括起来）")
    probs += ["对白：" + x for x in chapfmt.quote_issues(text)]   # 2026-12-08 漏引号检测（第1章开头喊话没加引号）
    try:   # 2026-12-08 结构检查：长段超限（晚间取消“过碎”）、整句重复、非主角视角收尾、套路悬念钩子
        import shape
        probs += shape.probs(text, shape.names_of(outline_of(n)))
    except Exception as e:
        log(f"结构检查出错：{e}")
    hz = humanizer(tmp); idx = int(hz.get("index") or 0)
    if idx < cfg.MIN_INDEX: probs.append(f"去味指数{idx}<{cfg.MIN_INDEX}")
    try: os.remove(N(tmp))
    except OSError: pass
    return (not probs), probs, idx, hz

import ast as _ast
STYLE_BANNED = _ast.literal_eval(re.search(r"banned = (\[.*?\])", open(N("work/custom_scan.py"), encoding="utf-8").read(), re.S).group(1))
