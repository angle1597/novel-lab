#!/usr/bin/env python3
"""hani 单车道顺序写作（2026-12-19）。一次只写“下一章”，写完→体检→校账→入库→提交，再写下一章。
每章写前读：账本当前状态、时间线本章行、人物生死/登场表、上一章末 500 字、本章细纲（+下一章细纲只作衔接）。
每章最多重写 3 次（初稿+3），仍不过：写 hani/work/state/BLOCKED.md 并以非零退出，绝不跳章。
BLOCKED.md 存在时直接非零退出，需人工处理后删除。
用法：python3 write.py --chapters 3 --minutes 300 [--commit]"""
import os, re, sys, json, time, argparse, subprocess, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon, gates, audit, llm

ROOT = os.path.dirname(canon.H)
BLOCKED = os.path.join(canon.STATE, "BLOCKED.md")
MAX_FIX = 3

def log(m):
    print(f"[{datetime.datetime.utcnow()+datetime.timedelta(hours=8):%H:%M:%S}] {m}", flush=True)

def sh(*a):
    r = subprocess.run(a, cwd=ROOT, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f"{' '.join(a)} 失败：{r.stderr[-500:]}")
    return r.stdout

def commit(msg):
    sh("git", "add", "hani")
    if not subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode: return
    sh("git", "commit", "-q", "-m", msg)
    for i in range(4):
        r = subprocess.run(["git", "pull", "-q", "--rebase"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode: raise RuntimeError("pull --rebase 失败：" + r.stderr[-400:])
        r = subprocess.run(["git", "push", "-q"], cwd=ROOT, capture_output=True, text=True)
        if not r.returncode: return
        time.sleep(5 + 5 * i)
    raise RuntimeError("push 连续失败：" + r.stderr[-400:])

def last_chapter():
    n = 0
    while os.path.exists(canon.chapter_path(n + 1)): n += 1
    return n

def timeline_rows(n):
    md = canon.read("04-时间线.md"); out = []
    for l in md.splitlines():
        c = [x.strip() for x in l.strip("|").split("|")]
        if len(c) >= 4 and re.fullmatch(r"\d+(?:[–-]\d+)?", c[2] or ""):
            a = [int(x) for x in re.split(r"[–-]", c[2])]
            lo, hi = a[0], a[-1]
            if lo <= n <= hi or lo == n + 1: out.append(l.strip())
    return "\n".join(out) or "（时间线无本章行）"

def cast_info(o, P):
    md = canon.read("02-人物.md")
    names = [x for x in P if x in (o.get("cast", "") + o.get("events", "") + o.get("hook", ""))]
    rows = []
    for nm in names:
        cand = [l.strip() for l in md.splitlines() if l.startswith("|") and f"**{nm}**" in l] or \
               [l.strip() for l in md.splitlines() if l.startswith("|") and l.split("|")[1].strip() == nm]
        if cand: rows.append(cand[0])
    return "\n".join(rows)

def fmt_ledger(d):
    return "、".join(f"{k}{d[k]}" for k in canon.STD if k in d and (d[k] or k in ("人口", "寨丁", "粮储")))

def build_prompt(n, o, onext, cur, exp, prev_tail, P, chapter_time):
    rules = canon.read("07-写作规范.md")
    rules = rules.split("## 四、")[0] + "## 五、" + rules.split("## 五、")[1] if "## 五、" in rules else rules
    red = canon.section(canon.read("00-定位.md"), "五、")
    hero = canon.section(canon.read("02-人物.md"), "一、")
    culture = canon.section(canon.read("01-史实底座.md"), "十一、")
    banned = canon.section(canon.read("06-发展路线.md"), "三、") + "\n" + canon.section(canon.read("06-发展路线.md"), "四、")
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    future = [k for k, d in P.items() if k != canon.HERO and min([x for x in (d.get("appear"), d.get("mention_from")) if x is not None] or [0]) > n]
    allowed = [k for k in P if k not in future and k not in dead]
    first = ""
    if n == 1:
        first = ("【第一章特别要求】开头的现代部分（卢青禾，二〇二六年七月暴雨夜查沟遇塌方）不超过四百字，三五段带过，不写回忆杀；"
                 "第三百字以内必须出现核心冲突（明天交租、账上“人头一口”）。之后用朗冲的身体醒来，用他的眼睛看寨子。"
                 "穿越要交代清楚：读者要明白他是谁、魂到了谁身上、现在是哪一年（可由贝玛或父亲的话、或他自己推断出来），但不讲世界观大背景，大理、交趾等国名最多出现一次。\n")
    if n in (2, 3):
        first = "【黄金三章】按写作规范 2.1 节兑现本章爽点，并带一个打断（延迟/不给/代价）。\n"
    return f"""你是番茄小说男频历史频道的老作者，正在写长篇《{canon.TITLE}》第{n}章。只写这一章。

{first}
【本章细纲（必须照写，事件、人物、数字一样不少，不得提前写下一章的事）】
{canon.outline_text(o, n)}

【下一章细纲（只为衔接，本章不许写到）】
{canon.outline_text(onext, n + 1) if onext else "（无）"}

【上一章最后五百字（紧接着写，别重复已经写过的句子和情节）】
{prev_tail or "（本章是第一章）"}

【本章时间】{canon.fmt_time(chapter_time)}。正文出现的年号年月不得早于上一章、不得晚于本章时间。
【时间线本章行】
{timeline_rows(n)}

【账本：本章开写时】{fmt_ledger(cur)}
【账本：本章写完后应为】{fmt_ledger(exp)}
正文若提到{canon.HERO}一方的人口、寨丁、公仓粮储、公库银铁盐、公有马匹、脱产兵数，只能用上面两组里的数，并用标准名（人口、寨丁、粮储、银、铁、盐、马、山地步卒、弩手……），数一律写汉字（三百一十口），不写阿拉伯数字。各家私粮、租额、欠债按细纲写的数。

【人物】
本章可以出场或被提到的：{"、".join(allowed)}，以及无名寨民。
本章绝对不许出现这些名字（他们还没登场）：{"、".join(future)}。
已经死了的（只能在回忆里出现）：{"、".join(dead) or "无"}。
相关人物档案：
{cast_info(o, P)}

【主角档案】
{hero}

【哈尼文化底座（写礼俗要准确、尊重，通过人物“做”出来，不当百科介绍）】
{culture}

【红线（违反任何一条整章作废）】
{red}

【现代物件与主角知识边界】
{banned}

【写作规范（硬指标全部要过）】
{rules}

【输出要求】
1. 先写【写前卡】六行：读者体验、爽点打断、怪异细节、配角自主、反直觉选择、延迟伏笔，每行一句。
2. 然后写一行【章名】{o['title']}
3. 然后写【正文】，正文三千二百到三千六百字（不少于三千字），汉字数字。
4. 一句一段：每个句号、问号、感叹号后换行另起一段；叙事段不超过五十字（长句拆成两句）；对话单独成段，一段台词不超过八十字。
5. 全角引号“”，不用半角引号，不用破折号做旁白，不写“瞬间”“仿佛”“一丝”“不禁”“这一刻”等禁用词，不写“……：”式解释冒号。
6. 章末停在细纲给的钩子那个具体的物、人、动作或台词上，最后一段不总结、不预告、不写“然而/殊不知/一切才刚刚开始”。
7. 不要写章节标题以外的任何说明，不要 markdown 加粗。
"""

def fix_prompt(n, o, draft, problems, exp, P, chapter_time):
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    future = [k for k, d in P.items() if k != canon.HERO and min([x for x in (d.get("appear"), d.get("mention_from")) if x is not None] or [0]) > n]
    short = any(p.startswith("字数") for p in problems)
    return f"""你是《{canon.TITLE}》的作者，第{n}章初稿没过质检。按下面的问题清单改稿。

【问题清单（每一条都必须改掉）】
{chr(10).join("- " + p for p in problems)}

【改稿规则】
- 没问题的段落原样保留，只动有问题的句子{"；字数不够就在不改情节的前提下补现场细节、动作、对白和闲笔，补到三千二百字以上" if short else ""}。
- 一句一段；叙事段不超过五十字；对话段不超过八十字；全角引号；汉字数字；不用禁用词（瞬间、仿佛、一丝、不禁、这一刻、下意识、不由得等）；旁白不用破折号和解释冒号。
- 本章细纲：{canon.outline_text(o, n)}
- 账本写完后应为：{fmt_ledger(exp)}；本章时间 {canon.fmt_time(chapter_time)}。
- 不许出现的名字：{"、".join(future)}；已死只能回忆：{"、".join(dead) or "无"}。
- 章末停在具体的物、人、动作或台词上，不总结不预告。

只输出改好的完整正文，第一行写【正文】，不要写说明。

【初稿】
{draft}
"""

def parse_draft(t, o):
    card = ""
    m = re.search(r"【写前卡】(.*?)(?=【章名】|【正文】)", t, re.S)
    if m: card = m.group(1).strip()
    body = t.split("【正文】", 1)[1] if "【正文】" in t else re.sub(r"^.*?【章名】[^\n]*\n", "", t, flags=re.S)
    body = re.sub(r"^\s*#+.*\n", "", body.strip())
    body = re.sub(r"^\s*第[一二三四五六七八九十百零\d]+章[^\n]*\n", "", body)
    body = body.strip().strip("`").strip()
    return card, body

def blocked(n, reason):
    os.makedirs(canon.STATE, exist_ok=True)
    open(BLOCKED, "w", encoding="utf-8").write(f"# BLOCKED 第{n}章（{datetime.datetime.utcnow()+datetime.timedelta(hours=8):%Y-%m-%d %H:%M} 北京）\n\n{reason}\n\n处理后删除本文件再触发 hani-write。\n")

def append(path, text, header=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new and header: f.write(header)
        f.write(text)

def write_one(n, P, book):
    t0 = time.time()
    outs = canon.outlines()
    o = outs.get(n)
    if not o or not o.get("detail"):
        raise SystemExit(f"第{n}章没有细纲（规划步骤应先生成）")
    cur_state = canon.ledger_current()
    cur = cur_state["账本"]
    prev_time = canon.parse_time(cur_state["纪年"])
    ct = canon.parse_time(o["time"])
    chapter_time = (ct[0] or prev_time[0], ct[1] or prev_time[1]) if ct else tuple(prev_time)
    if chapter_time < tuple(prev_time):
        blocked(n, f"细纲时间 {o['time']} 早于上一章 {cur_state['纪年']}（时间倒退），先修细纲。"); return False
    exp = canon.expected_after(n, cur, o, book)
    prev_text = open(canon.chapter_path(n - 1), encoding="utf-8").read() if n > 1 else ""
    prev_tail = "\n".join(gates.body_lines(prev_text))[-500:] if prev_text else ""
    log(f"第{n}章 {o['title']} 时间 {canon.fmt_time(chapter_time)} 写前账本 {fmt_ledger(cur)}")
    attempts, history, card, body, model = 0, [], "", "", ""
    prompt = build_prompt(n, o, outs.get(n + 1), cur, exp, prev_tail, P, chapter_time)
    while attempts <= MAX_FIX:
        attempts += 1
        r = llm.generate(prompt, "draft", tag=f"ch{n}a{attempts}", min_len=1500)
        c2, b2 = parse_draft(r["text"], o)
        card = c2 or card; body = b2; model = r["model"]
        text = f"# 第{n}章 {o['title']}\n\n" + body
        text = gates.normalize(text)
        fails, warns = gates.check(text, prev_text, n, o.get("title", "") + o.get("events", "") + o.get("hook", "") + o.get("cast", ""))
        aud = {}
        if not fails:
            af, aw, aud = audit.run(n, text, cur, exp, o, P, prev_time, chapter_time)
            fails, warns = af, warns + aw
        history.append({"章": n, "第几稿": attempts, "模型": model, "字数": gates.count_chars(text), "拦截": fails, "提醒": warns})
        append(os.path.join(canon.STATE, "audit_log.jsonl"), json.dumps(history[-1], ensure_ascii=False) + "\n")
        log(f"  第{attempts}稿 {model} 字数{gates.count_chars(text)} 拦截{len(fails)}：" + " | ".join(fails)[:900])
        if warns: log("  提醒：" + " | ".join(warns)[:500])
        if not fails: break
        if attempts > MAX_FIX:
            blocked(n, f"连续 {attempts} 稿未通过。最后一稿问题：\n" + "\n".join("- " + f for f in fails) +
                    f"\n\n最后一稿存于 hani/work/state/rejected/第{n:03d}章.md")
            os.makedirs(os.path.join(canon.STATE, "rejected"), exist_ok=True)
            open(os.path.join(canon.STATE, "rejected", f"第{n:03d}章.md"), "w", encoding="utf-8").write(text)
            return False
        prompt = fix_prompt(n, o, "\n".join(gates.body_lines(text)), fails, exp, P, chapter_time)
    # 入库
    os.makedirs(canon.CH, exist_ok=True)
    open(canon.chapter_path(n), "w", encoding="utf-8").write(text)
    dead_now = [k for k, d in P.items() if d.get("death") == n]
    got = list(cur_state.get("已得之地", []))
    for k, v in canon.places().items():
        if v["ch"] == n and k not in got: got.append(k)
    canon.save_json(os.path.join(canon.STATE, "ledger_current.json"),
                    {"章": n, "纪年": canon.fmt_time(chapter_time), "账本": exp, "已得之地": got, "已死": cur_state.get("已死", []) + dead_now})
    secs = int(time.time() - t0)
    diff = "；".join(f"{k} {cur.get(k)}→{exp[k]}" for k in canon.STD if exp.get(k) != cur.get(k)) or "无变动"
    append(os.path.join(canon.TRACK, "账本流水.md"), f"| {n} | {canon.fmt_time(chapter_time)} | {fmt_ledger(exp)} | {diff} |\n",
           "# 账本流水（写作流水线自动维护，一章一行）\n\n| 章 | 纪年 | 写后账本 | 本章变动 |\n|---|---|---|---|\n")
    append(os.path.join(canon.TRACK, "写前卡.md"), f"\n## 第{n}章 {o['title']}\n{card or '（模型未给写前卡）'}\n", "# 写前卡（每章写前六项）\n")
    blocked_hist = [h for h in history if h["拦截"]]
    append(os.path.join(canon.STATE, "progress.md"),
           f"| {n} | {o['title']} | {gates.count_chars(text)} | {attempts} | {model} | {secs} | {'；'.join(x for h in blocked_hist for x in h['拦截'])[:300] or '—'} |\n",
           f"# 《{canon.TITLE}》写作进度（hani-write 自动维护）\n\n| 章 | 章名 | 字数 | 稿数 | 定稿模型 | 耗时秒 | 被拦下的问题 |\n|---|---|---|---|---|---|---|\n")
    log(f"第{n}章入库：{gates.count_chars(text)} 字，{attempts} 稿，{secs} 秒")
    return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chapters", type=int, default=10)
    ap.add_argument("--minutes", type=int, default=300)
    ap.add_argument("--commit", action="store_true")
    a = ap.parse_args()
    deadline = time.time() + a.minutes * 60
    os.environ["HANI_DEADLINE"] = str(deadline)
    if os.path.exists(BLOCKED):
        print(open(BLOCKED, encoding="utf-8").read()); raise SystemExit("BLOCKED.md 存在，停止（先人工处理）")
    book = canon.ledger_book(); P = canon.people(book)
    import plan
    done = 0
    while done < a.chapters:
        n = last_chapter() + 1
        if n > canon.BOOK.get("chapters_total", 340): log("全书已写完"); break
        if time.time() > deadline - 25 * 60: log("剩余时间不足 25 分钟，不再开新章"); break
        if plan.need_plan(n):
            ok = plan.run(n)
            if a.commit: commit(f"hani: 规划第{n}章起后续细纲" if ok else f"hani: 规划第{n}章起细纲失败 BLOCKED")
            if not ok: raise SystemExit(2)
        ok = write_one(n, P, book)
        if a.commit: commit(f"hani: 第{n}章" if ok else f"hani: 第{n}章 BLOCKED")
        if not ok: raise SystemExit(2)
        done += 1
    log(f"本次写成 {done} 章；模型调用：{llm.USAGE}")
    if done == 0 and not os.path.exists(BLOCKED) and last_chapter() < 340: raise SystemExit("一章都没写成")

if __name__ == "__main__":
    main()
