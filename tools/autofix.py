#!/usr/bin/env python3
"""自动修脚本（2026-12-10，OpenCode 接入，MIT 开源编程 agent，github.com/anomalyco/opencode）。
由 .github/workflows/autofix.yml 调用，替 Hark 做脚本小修小补。只修代码错误（Traceback/SyntaxError/KeyError…），不修限流。

流程：
  1. 取错误：--run-id 给了就读该 run 失败 job 的日志末尾；--selftest-file 给了就 py_compile 这个文件拿报错（测试分支用）。
  2. 生成 OpenCode 系统配置 /etc/opencode/opencode.jsonc（Z.ai / Groq / Gemini 都走 OpenAI 兼容接口，key 只从环境变量读）。
  3. 模型顺序 Z.ai GLM → Groq → Gemini：每个跑一次 `opencode run --standalone --auto --model X 提示`，
     出错/限流/没改动就 git checkout 复原换下一个。
  4. 守门（任一不过就作废复原，换下一个模型）：
       只许改 tools/ supervisor/ .github/workflows/；不许碰 datang/ wuye/ qiusheng/ 书稿；
       改 .github/workflows/ 需要另配 AUTOFIX_WF_TOKEN（GITHUB_TOKEN 无权推工作流文件），没配就交人；
       增删合计 >80 行作废；新增行里出现 continue-on-error、`|| echo`、`|| true` 作废；
       改到的 .py 全部 py_compile；改到的 .yml 全部 yaml 能解析；selftest 文件必须能编译过。
  5. 结果一行写 ops/autofix_log.md（时间｜工作流｜错误类型｜改了哪些文件｜结果）。
     成功：退出码 0，由工作流提交（提交信息 autofix: 开头）、推送、重派原工作流。
     失败：追加 watchdog/alerts.md，退出码 1（失败显性）。
"""
import argparse, json, os, py_compile, re, subprocess, sys, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "supervisor"))

ALLOW = ("tools/", "supervisor/", ".github/workflows/")
DENY = ("datang/", "wuye/", "qiusheng/")
MAX_LINES = 80
BAD_ADD = re.compile(r"continue-on-error|\|\|\s*echo|\|\|\s*true", re.I)
LOG = os.path.join(ROOT, "ops", "autofix_log.md")
ALERTS = os.path.join(ROOT, "watchdog", "alerts.md")
CODE_ERR = re.compile(r"Traceback \(most recent call last\)|\b(SyntaxError|IndentationError|NameError|KeyError|TypeError|AttributeError|"
                      r"ImportError|ModuleNotFoundError|IndexError|ValueError|ZeroDivisionError|UnboundLocalError|JSONDecodeError)\b")
LOG_FILES = ("ops/autofix_log.md",)   # 允许脚本自己写的记录文件（不算模型改动）


def now_bj():
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 8 * 3600))


def sh(*cmd, check=True, **kw):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kw)
    if check and r.returncode: raise RuntimeError(f"{' '.join(cmd)} 失败：{r.stderr[-400:]}")
    return r


def get_error(a):
    if a.selftest_file:
        try:
            py_compile.compile(os.path.join(ROOT, a.selftest_file), doraise=True)
            return "", "无错误"
        except py_compile.PyCompileError as e:
            return str(e), "SyntaxError"
    from common import api, job_log
    jobs = api(f"/actions/runs/{a.run_id}/jobs?per_page=100").get("jobs", [])
    bad = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out")]
    if not bad and a.note.startswith("监工空转体检"):
        # 12-10 18:50：空转体检派来的 run 没有失败 job（不报错、白烧额度），改取已结束 job 里的空转证据行
        tail = ""
        for j in [j for j in jobs if j.get("status") == "completed" and j["name"].split(" ")[0] in ("queue", "review", "write")][:2]:
            ev = [re.sub(r"^\S+Z ", "", l) for l in job_log(j["id"]).splitlines() if re.search(r"评委都不可用|\[llm\] (empty|fail) |Traceback|Error", l)]
            tail += f"=== job {j['name']}（空转证据）===\n" + "\n".join(ev[-150:]) + "\n"
        if not tail.strip(): raise SystemExit(f"run {a.run_id} 没有失败 job，也没找到空转证据")
        return tail[-12000:], "逻辑空转"
    if not bad: raise SystemExit(f"run {a.run_id} 没有失败的 job，不需要修")
    tail = ""
    for j in bad[:2]:
        lines = [re.sub(r"^\S+Z ", "", l) for l in job_log(j["id"]).splitlines()]
        tail += f"=== job {j['name']} ===\n" + "\n".join(lines[-150:]) + "\n"
    m = CODE_ERR.search(tail)
    kind = (m.group(1) or "Traceback") if m else "其他"
    return tail[-12000:], kind


def gemini_model():
    k = os.environ.get("GEMINI_API_KEY", "")
    if not k: return ""
    try:
        with urllib.request.urlopen(f"https://generativelanguage.googleapis.com/v1beta/models?key={k}&pageSize=200", timeout=30) as r:
            d = json.load(r)
    except Exception as e:
        print(f"[autofix] Gemini 列模型失败：{type(e).__name__}", file=sys.stderr); return ""
    names = [m["name"].split("/", 1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    lite = sorted([n for n in names if "flash-lite" in n and not any(x in n for x in ("image", "tts", "audio", "live"))],
                  key=lambda n: ("preview" in n, "exp" in n, [-ord(c) for c in n]))
    return lite[0] if lite else ""


def write_config():
    gm = gemini_model()
    prov = {}
    if os.environ.get("ZAI_API_KEY"):
        prov["zai"] = {"name": "Z.ai", "env": ["ZAI_API_KEY"], "package": "@opencode/ai/providers/openai-compatible",
                       "settings": {"baseURL": "https://api.z.ai/api/paas/v4"},
                       "models": {"glm-4.7-flash": {"name": "GLM 4.7 Flash"}, "glm-4.5-flash": {"name": "GLM 4.5 Flash"}}}
    if os.environ.get("GROQ_API_KEY"):
        prov["groqfree"] = {"name": "Groq", "env": ["GROQ_API_KEY"], "package": "@opencode/ai/providers/openai-compatible",
                            "settings": {"baseURL": "https://api.groq.com/openai/v1"},
                            "models": {"gpt-oss-120b": {"modelID": "openai/gpt-oss-120b"}, "kimi-k2": {"modelID": "moonshotai/kimi-k2-instruct-0905"}}}
    if gm:
        prov["geminifree"] = {"name": "Gemini", "env": ["GEMINI_API_KEY"], "package": "@opencode/ai/providers/openai-compatible",
                              "settings": {"baseURL": "https://generativelanguage.googleapis.com/v1beta/openai"},
                              "models": {"flash-lite": {"modelID": gm}}}
    cfg = {"$schema": "https://opencode.ai/config.json", "providers": prov,
           "permissions": [
               {"action": "*", "resource": "*", "effect": "allow"},
               {"action": "edit", "resource": "*datang/*", "effect": "deny"},
               {"action": "edit", "resource": "*wuye/*", "effect": "deny"},
               {"action": "edit", "resource": "*qiusheng/*", "effect": "deny"},
               {"action": "shell", "resource": "git push *", "effect": "deny"},
               {"action": "shell", "resource": "git commit *", "effect": "deny"},
               {"action": "shell", "resource": "git reset *", "effect": "deny"},
               {"action": "shell", "resource": "rm -rf *", "effect": "deny"}]}
    d = os.environ.get("OPENCODE_CFG_DIR", "/etc/opencode")
    os.makedirs(d, exist_ok=True)
    json.dump(cfg, open(os.path.join(d, "opencode.jsonc"), "w"), ensure_ascii=False, indent=1)
    order = [m for m in (["zai/glm-4.7-flash", "zai/glm-4.5-flash"] if "zai" in prov else []) +
             (["groqfree/gpt-oss-120b", "groqfree/kimi-k2"] if "groqfree" in prov else []) +
             (["geminifree/flash-lite"] if gm else [])]
    if not order: raise SystemExit("没有任何可用的免费模型 key（ZAI_API_KEY / GROQ_API_KEY / GEMINI_API_KEY）")
    return order


PROMPT = """你是 novel-lab 仓库的修脚本工。下面是一个 GitHub Actions 工作流失败的日志末尾（或一个脚本的编译报错）。
任务：找到导致报错的代码错误，做最小的修改把它修好。
硬规定（违反任何一条，你的改动会被整体作废）：
- 只能改 tools/、supervisor/、.github/workflows/ 下的文件；绝对不碰 datang/、wuye/、qiusheng/ 等书稿和数据。
- 改动总行数不超过 80 行；不重写文件，不顺手重构。
- 不降低任何质量门槛（阈值、字数、检查项不许放宽或删掉）。
- 不加 continue-on-error，不加 `|| echo`、`|| true` 之类吞错误的写法，不用 try/except 把错误吞掉。
- 不要 git commit、不要 git push。改完用 python3 -m py_compile 检查改过的 .py。
- 如果这是限流/网络/额度问题而不是代码错误，什么都不要改，直接说明。
工作流：{wf}
补充说明：{note}
错误类型：{kind}
日志：
{log}
"""


def changed():
    r = sh("git", "status", "--porcelain", "-uall")
    files = []
    for l in r.stdout.splitlines():
        p = l[3:].strip().strip('"')
        if " -> " in p: p = p.split(" -> ")[1]
        if p not in LOG_FILES: files.append(p)
    return files


def numstat():
    sh("git", "add", "-N", ".", check=False)
    tot = 0
    for l in sh("git", "diff", "--numstat").stdout.splitlines():
        a, d, p = l.split("\t", 2)
        if p in LOG_FILES: continue
        tot += (int(a) if a.isdigit() else 999) + (int(d) if d.isdigit() else 999)
    return tot


def added_lines():
    return [l[1:] for l in sh("git", "diff").stdout.splitlines() if l.startswith("+") and not l.startswith("+++")]


def restore():
    """模型的改动全部作废：清 intent-to-add、还原已跟踪文件、删模型新建的文件。"""
    sh("git", "reset", "-q")
    sh("git", "checkout", "--", ".")
    for p in sh("git", "ls-files", "--others", "--exclude-standard").stdout.splitlines():
        if p not in LOG_FILES and os.path.isfile(os.path.join(ROOT, p)): os.remove(os.path.join(ROOT, p))


def verify(files, selftest):
    if not files: return "无改动"
    out = [f for f in files if not f.startswith(ALLOW) or f.startswith(DENY)]
    if out: return f"越界改动 {out[:5]}"
    wf = [f for f in files if f.startswith(".github/workflows/")]
    if wf and not os.environ.get("AUTOFIX_WF_TOKEN"):   # Actions 自带的 GITHUB_TOKEN 推不了工作流文件，没配专用 token 就交人
        return f"要改工作流文件 {wf[:3]}，GITHUB_TOKEN 推不上去，交人处理"
    n = numstat()
    if n > MAX_LINES: return f"改动 {n} 行 > {MAX_LINES}"
    bad = [l for l in added_lines() if BAD_ADD.search(l)]
    if bad: return f"新增了吞错误写法：{bad[0][:80]}"
    import yaml
    for f in files:
        fp = os.path.join(ROOT, f)
        if not os.path.exists(fp): continue
        try:
            if f.endswith(".py"): py_compile.compile(fp, doraise=True)
            elif f.endswith((".yml", ".yaml")): yaml.safe_load(open(fp, encoding="utf-8"))
        except Exception as e:
            return f"自检失败 {f}：{str(e)[:160]}"
    if selftest:
        try: py_compile.compile(os.path.join(ROOT, selftest), doraise=True)
        except py_compile.PyCompileError as e: return f"测试文件仍编译不过：{str(e)[:160]}"
    return ""


def write_alerts(msgs):
    if not msgs: return
    os.makedirs(os.path.dirname(ALERTS), exist_ok=True)
    with open(ALERTS, "a", encoding="utf-8") as f:
        for m in msgs: f.write(f"\n- {now_bj()} 北京 {m}\n")


def log_line(wf, kind, files, result):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    if not os.path.exists(LOG):
        open(LOG, "w", encoding="utf-8").write("# 自动修脚本记录（tools/autofix.py 写，每次一行：时间｜工作流｜错误类型｜改了哪些文件｜结果）\n\n")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"- {now_bj()}｜{wf}｜{kind}｜{','.join(files) or '-'}｜{result}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--selftest-file", default="")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    if not a.run_id and not a.selftest_file: raise SystemExit("--run-id 和 --selftest-file 至少给一个")
    log, kind = get_error(a)
    if kind == "无错误":
        log_line(a.workflow, kind, [], "无需修复"); print("测试文件本来就能编译，无需修复"); return 0
    if kind == "其他":
        log_line(a.workflow, kind, [], "不是代码错误，未修")
        write_alerts([f"autofix：{a.workflow} run {a.run_id} 日志里没找到代码错误（可能是限流/超时），未修，需人看"])
        return 1
    order = write_config()
    prompt = PROMPT.format(wf=a.workflow, note=a.note or "无", kind=kind, log=log)
    tried, later_alerts = [], []
    for model in order:
        print(f"[autofix] 用 {model} 修……", flush=True)
        try:
            r = subprocess.run(["opencode", "run", "--standalone", "--auto", "--archived", "--model", model, prompt],
                               cwd=ROOT, capture_output=True, text=True, timeout=a.timeout)
            tail = (r.stdout + r.stderr)[-1500:]
            print(tail)
            if r.returncode:
                why = "限流" if re.search(r"429|rate.?limit|quota|Too Many|RESOURCE_EXHAUSTED", tail, re.I) else f"退出码{r.returncode}"
                tried.append(f"{model}:{why}"); restore(); continue
        except subprocess.TimeoutExpired:
            tried.append(f"{model}:超时"); restore(); continue
        files = changed()
        bad = verify(files, a.selftest_file)
        if bad:
            tried.append(f"{model}:{bad}")
            restore()
            if bad.startswith("越界"): later_alerts.append(f"autofix 越界：{model} {bad}，已作废")
            continue
        sh("git", "reset", "-q")
        write_alerts(later_alerts)
        log_line(a.workflow, kind, files, f"成功（{model}；先试过 {'；'.join(tried) or '无'}）")
        open(os.path.join(ROOT, ".autofix_files"), "w").write("\n".join(files))
        print(f"[autofix] 修好：{files}"); return 0
    log_line(a.workflow, kind, [], "失败：" + "；".join(tried))
    write_alerts(later_alerts + [f"autofix 修不好 {a.workflow} run {a.run_id or a.selftest_file}（{kind}）：{'；'.join(tried)[:300]}"])
    return 1


if __name__ == "__main__":
    sys.exit(main())
