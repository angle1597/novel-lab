#!/usr/bin/env python3
"""hani 单车道顺序写作（2026-12-19）。一次只写“下一章”，写完→体检→校账→入库→提交，再写下一章。
每章写前读：账本当前状态、时间线本章行、人物生死/登场表、上一章末 500 字、本章细纲（+下一章细纲只作衔接）。
每章最多重写 3 次（初稿+3），仍不过：写 hani/work/state/BLOCKED.md 并以非零退出，绝不跳章。
2026-12-22：同一写手分两次顺序写（前半章→交接卡→从前半最后一段接着写到钩子），只往后接、不往中间插段；细纲写作备注进提示前剥掉、正文出现即拦；交接卡在场名单对照拦“人走了又在场”；下一章台词提前出现即拦。魔搭单章≤5次、每天≤MS_DAY_CAP。
2026-12-21：分场写（已废），每场写完抽交接卡（continuity.py）传给下一场、同章禁止重演已发生事件；校账改双模型投票 + 代码对账，
连续性冲突（生死、故事日倒退、前后矛盾）整章重写一次仍有即 BLOCKED；第 1–3 章精彩片段作文风样例（hani/novel/09-文风样例.md）进提示。
BLOCKED.md 存在时直接非零退出，需人工处理后删除。
用法：python3 write.py --chapters 3 --minutes 300 [--commit]"""
import os, re, sys, json, time, argparse, subprocess, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon, gates, audit, llm, continuity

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

def style_samples():
    p = os.path.join(canon.NOVEL, "09-文风样例.md")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""

def build_prompt(n, o, onext, cur, exp, prev_tail, P, chapter_time, ent=None):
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

【连续性状态账（代码维护，必须遵守）】
{continuity.prompt_block(ent or continuity.load())}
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

【文风样例（本书第1–3章原文，学它的写法：动作和物件说话、短句、不解释、不比喻；别抄句子、别抄情节）】
{style_samples()}

【其他硬要求】
- 账本数字不是任务清单：细纲事件里没写到它变动，就一个都不要写（人口、寨丁、粮储、银铁盐）；绝不能让角色、旁白或告示把它们当清单念出来。
- 一件事、一个数只交代一次：租额、谁受伤、谁来过，说过就别让第二个人再说一遍。
- 时代：北宋庆历年间的哀牢山。没有玉米、红薯、土豆、辣椒、烟草、花生、南瓜（这些都是几百年后才传进来的），吃的是稻米、糯米、荞、芋头、野菜；寨子里没有纸告示、公告牌。
- 醒来以后叙述里一律称“朗冲”，不再叫卢青禾。
- 觉普寨的房子是土墙、茅草顶、屋里有火塘；不写干栏、竹楼、蘑菇房。
- 主角穿越后的记忆是零碎的，不写“识海”“记忆涌入”之类玄幻词。
- 同一场里，人走了就是走了；要回来必须交代。同一件事只发生一次。

【排版说明（覆盖写作规范里“一句一段”的字面要求）】
分段由程序按句号自动处理，你只管正常写：每段一到三句，句子用逗号串着走，情绪顶点才用短句；
绝不要把半句话、几个字的短语单独成行（那是电报体，会被打回）；单句不超过四十五字，长了就用句号断开；
对话单独成段，一段台词不超过七十字。数一律写汉字。
"""

STYLE = """写法：全角引号“”；旁白不用破折号；不写“……：”式解释冒号；不写“瞬间”“仿佛”“一丝”“不禁”“这一刻”“下意识”“不由得”“嘴角勾起”“一抹”“深吸一口气”；
不写“不是A而是B”；每段一到三句，不把半句话单独成行，单句不超过四十五字；对话单独成段；汉字数字；不写说明文字、不用 markdown。
日期：细纲写了具体日子就按它；正文每个“X月初Y”都要和“过了几天”算得通（廿二开工挖四天就是廿六通水），叙述里的日子只往后走；拿不准就不写具体日子，写“过了三天”。
人物：哈尼人没有姓，问名字说“叫什么”；寨里会打铁的只有杨冶一个；细纲“不在场”名单里的人本章不许有动作、不许说话；物件放在哪、在谁手里，照细纲“物件”和状态账写，挪动了要写出谁挪的。
情感：账是骨头不是肉，数字只在交锋里出现，不成串念账；写出人物想要什么、付了什么代价、和谁的关系变了，全章要有一句能戳人的话，从动作和台词里来，不抒情。"""

def plan_prompt(ctx, o, n):
    return ctx + f"""
【现在只做分场，不写正文】输出一个 JSON：
{{"写前卡": {{"读者体验": "", "爽点打断": "", "怪异细节": "", "配角自主": "", "反直觉选择": "", "延迟伏笔": ""}},
 "分场": [{{"场": 1, "内容": "八十到一百五十字：这一场在哪、谁、做什么、关键台词、结束在哪个动作上", "字数": 整数}}]}}
要求：三到四场，字数合计三千一百左右（每场七百到一千一百）；细纲里的事件全部分配进去，不写下一章的事；最后一场结束在章末钩子“{o['hook']}”上。
{"第一场必须是现代部分（四百字以内）加醒来，第三百字内出现明天交租、人头一口的冲突。" if n == 1 else ""}
"""

def scene_prompt(ctx, card, scenes, i, written, n, o, cards=(), extra=""):
    sc = scenes[i]; last = i == len(scenes) - 1
    plan = "\n".join(f"第{x.get('场')}场（约{x.get('字数')}字）：{x.get('内容')}" for x in scenes)
    return ctx + f"""
【本章写前卡】{json.dumps(card, ensure_ascii=False)}
【本章分场】
{plan}

【本章已写部分（接着写，不要重复这里的句子和情节）】
{written[-2500:] if written else "（这是本章第一场）"}

【上一场交接卡（本场从这里接着写；时间只能往后，在场的人就是这些，离场的人要回来必须写明怎么回来）】
{json.dumps({k: v for k, v in (cards[-1] if cards else {}).items() if not k.startswith("_")}, ensure_ascii=False) if cards else "（本场是本章第一场，接上一章结尾）"}

【本章已经发生过的事（一件都不许再写一遍：不许再进一次门、再发现一次、再说一遍同样的话）】
{"；".join(e for c in cards for e in (c.get("已发生事件") or [])) or "（无）"}
{extra}
【后面场次的事，本场绝对不写】{"；".join(str(x.get('内容'))[:80] for x in scenes[i+1:]) or "（无，本场是最后一场）"}

【现在只写第{sc.get('场')}场】{sc.get('内容')}
这一场写 {int(sc.get('字数') or 1000)} 字左右，不少于 {max(700, int(sc.get('字数') or 1000) - 100)} 字：多写现场动作、对白、围观者反应和闲笔，别概述。
{"这是最后一场：必须写到章末钩子“" + str(o.get('hook')) + "”并停在那里（那个具体的物、人、动作或台词），最后一段不总结、不预告、不写“然而/殊不知/一切才刚刚开始”。" if last else "这一场不要收尾、不要写到下一场的内容。"}
前文已经交代过的信息（租额数字、人头一口、谁受伤、谁说过的话）这一场不许再重复，直接往下推进。
{STYLE}
只输出这一场的正文。
"""

def patch_prompt(n, items, o, exp, P, chapter_time, future, dead):
    lines = "\n".join(f"[{k}] {p}\n    问题：{'；'.join(r)}" for k, (p, r) in items.items())
    return f"""你在给《{canon.TITLE}》第{n}章改稿。下面是有问题的段落（方括号里是段号），逐段改掉问题，意思和情节不变，长度和原段差不多。
{lines}

约束：本章细纲——{o['events']}｜账本写完后应为：{fmt_ledger(exp)}｜本章时间 {canon.fmt_time(chapter_time)}｜不许出现的名字：{"、".join(future)}｜已死只能回忆：{"、".join(dead) or "无"}。
{STYLE}
同一个数说多了，就把多出来的那几处换成它指的具体东西（那些谷子、下半坡的田、旧欠），不许换成“那笔租”“那个数”这种空代称，也不许改出新数；叙事段改后超过五十字就拆成两三句（用句号断开）；台词超过七十字就拆成两段，中间加一个动作。
输出 JSON：{{"改": [{{"段号": 整数, "新段": "改好的文字（可以含多句）"}}]}}，只列要改的段。"""

def insert_prompt(n, before, after, need, o, card):
    return f"""你在给《{canon.TITLE}》第{n}章补写。本章字数不够，要在下面两段之间插入一段约 {need} 字的内容：
补现场细节、人物动作和对白、围观者分层反应、一两处闲笔（气味、冷、饿、远处有人唱歌跑调），不推进到新事件，不重复前后文的句子，前后要接得上。
本章细纲：{o['events']}
写前卡：{json.dumps(card, ensure_ascii=False)}
【前文】
{before}
【后文】
{after}
{STYLE}
只输出要插入的正文。"""

def _clean(t):
    t = re.sub(r"^```.*$", "", t, flags=re.M)
    lines = [l for l in t.splitlines() if not re.match(r"^\s*(【[^】]*】|#|第[一二三四五六七八九十百零\d]+[章场])", l)]
    return "\n".join(lines).strip()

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

WHOLE_MIN, WHOLE_TARGET = 2900, 3300   # 实测 DeepSeek-V4-Pro 让写 3300 只写出 2000，所以提示里要四千

def whole_prompt(ctx, o, n, extra=""):
    """整章一次写（2026-12-21 起，魔搭 DeepSeek）：先写前卡再正文，一次输出。"""
    return ctx + f"""
{extra}
【写法：整章一次写完】
先在心里排好三到四个场面，每个场面只写一次，按时间往前走：前一个场面写完的事（进门、发现、某人说过的话、交出去的东西），后面一个字都不再写，不换个说法再写一遍。
上一章最后五百字里已经写过的句子和事，本章一句不抄、不重演，直接从它之后接着往下写。
性别：严格按人物档案（普朗是朗冲的父亲，男，用“他”）；名字一个字都不许错（勒丕不是勒弩）；没登场的人不出现。
时间：按本章细纲和连续性状态账；白天的场面不写月亮星星，夜里才写；故事日只往后走。
算账：本章里自己出现的数（几口、几丘、几个工、几石）前后必须算得通，加起来对得上；朗冲和普朗是一家（朗冲家就是普朗家），别当成两家。
谁说的话：每句台词都要让读者一眼看出是谁说的；一个人走了（上骡子、下山）就是走了，后文不能再走一次。
全章四千字左右（不少于三千五百字，不超过四千五百字）。写够字数的办法：每个场面都写满现场——谁站在哪、手上拿什么、说了什么、旁边的人怎么接话、谁不吭声，不跳着概述。字数靠现场动作、对白、围观者分层反应、一两处闲笔撑，不靠把同一件事再说一遍。
章末钩子“{o.get('hook')}”就是全章最后一段：写到那个具体的物、人、动作或台词，立刻停笔，后面一个字都不写（不写散场、不写谁又说了句什么、不写风和天色），不总结、不预告、不写“然而/殊不知/一切才刚刚开始”。
【写错就整章作废的事实（照抄连续性状态账，正文必须与它一致）】
{chr(10).join(f"- {k}：{v}" for k, v in (continuity.load().get("物件") or {}).items())}
{chr(10).join(f"- {k}：{v.get('说明', '')}" for k, v in (continuity.load().get("人物") or {}).items() if v.get("说明"))}
{STYLE}

【输出格式（严格照这个，别的都不要）】
【写前卡】
读者体验：一句
爽点打断：一句
怪异细节：一句
配角自主：一句
反直觉选择：一句
延迟伏笔：一句
【正文】
（本章正文，从第一段开始，不写章名）
"""

def cont_prompt(ctx, o, n, numbered, need):
    """字数不够时只许“续写下一段情节”：给整章（带段号），由模型自己选一个场面之间的接缝，写一段前文没有的新情节插进去，不许复述。"""
    return ctx + f"""
【现在不是重写，是补一段新情节】本章正文（方括号是段号）字数不够，还差约 {need} 字。
请在全文里选一个场面和场面之间的接缝（某一段之后），写一段那里本来就该发生、但正文没写的“下一段情节”：新的动作、新的对白、旁人新的反应、某个配角为自己的事开口。
硬规矩：
- 插进去以后，前后文一个字不改也要接得上：插入点之后的段落里发生的事（谁走了、谁说了什么、谁上了骡子），你的这一段里绝不能先发生。
- 绝不许复述：正文里已经写过的事件、台词、数字一句都不再说，不让第二个人再讲一遍，不总结。
- 不能插在最后三段之后（章末钩子必须还是全章最后）。下一章细纲里的事不许写。
{STYLE}

【本章正文】
{numbered}

【输出格式】第一行只写：插在第K段后（K 换成段号）。从第二行起是要插入的正文，约 {need} 字。别的都不要。"""

def _body_from(t):
    card = {}
    m = re.search(r"【写前卡】(.*?)【正文】", t, re.S)
    if m:
        for l in m.group(1).splitlines():
            mm = re.match(r"\s*[-*]?\s*([^：:]{2,6})[：:]\s*(.+)", l)
            if mm: card[mm.group(1).strip()] = mm.group(2).strip()
    body = t.split("【正文】", 1)[1] if "【正文】" in t else t
    return card, _clean(body)

def continue_more(text, need, ctx, o, n, tag):
    """字数不够：模型选接缝插一段新情节（不复述）。返回 (新全文, 模型)。"""
    ps = gates.paras(text); title = text.splitlines()[0]
    numbered = "\n".join(f"[{i}] {p}" for i, p in enumerate(ps))
    r = llm.generate(cont_prompt(ctx, o, n, numbered, need + 200), "draft", tag=tag, min_len=200)
    t = r["text"].strip()
    m = re.match(r"\s*插在第\s*(\d+)\s*段后\s*\n", t)
    k = int(m.group(1)) if m else len(ps) - 4
    if not m: log("  续写没给插入点，插在倒数第四段后")
    k = max(2, min(k, len(ps) - 4))
    add = _clean(t[m.end():] if m else t)
    return gates.normalize(title + "\n\n" + "\n\n".join(ps[:k + 1] + [add] + ps[k + 1:])), r["model"]

def hook_cut(text, o):
    """章末钩子里引号内的台词若出现在正文后 25% 里，就把它所在段之后的部分（钩子后还在絮叨的尾巴）截掉。返回 (新全文, 说明)。"""
    qs = [q for q in re.findall(r"[“\"]([^”\"]{4,})[”\"]", str(o.get("hook", ""))) if q]
    if not qs: return text, ""
    ps = gates.paras(text); title = text.splitlines()[0]
    key = re.sub(r"[^\u4e00-\u9fff]", "", qs[-1])[-6:]
    hit = [i for i, p in enumerate(ps) if key and key in re.sub(r"[^\u4e00-\u9fff]", "", p)]
    if not hit: return text, f"章末钩子台词「{qs[-1]}」正文里没找到"
    h = hit[-1]
    tail = sum(gates.count_chars(p) for p in ps[h + 1:]); tot = sum(gates.count_chars(p) for p in ps)
    if tail == 0: return text, ""
    if tail <= tot * 0.25:
        return gates.normalize(title + "\n\n" + "\n\n".join(ps[:h + 1])), f"钩子后还写了 {tail} 字，已截掉"
    return text, f"章末钩子台词在第{h}段，后面还有 {tail} 字（没停在钩子上）"

FACTS_NOTE = """性别：严格按人物档案（普朗是朗冲的父亲，男，用“他”）；名字一个字都不许错（勒丕不是勒弩，朗冲不是郎冲）；没登场的人不出现。
时间：按本章细纲和连续性状态账；白天的场面不写月亮星星，夜里才写；故事日只往后走；说好天亮前出发就是天亮前出发。
算账：本章里自己出现的数前后必须算得通；朗冲和普朗是一家（朗冲家就是普朗家），别当成两家；全寨的数不能说成一家的数。
谁说的话：每句台词都要让读者一眼看出是谁说的；一个人走了（上马、下山、出门）就是走了，后文不能再走一次，要回来必须写出怎么回来。
不许写细纲里的任何写作说明词（读者体验、爽点、伏笔、预算、回收、节点之类），正文只写故事。
数：只用细纲和状态账里已有的数，不自己算出新的中间数（如“还剩一百五十石”）；同一个数全章最多说两次。"""

def _facts():
    ent = continuity.load()
    return (chr(10).join(f"- {k}：{v}" for k, v in (ent.get("物件") or {}).items()) + "\n" +
            chr(10).join(f"- {k}：{v.get('说明', '')}" for k, v in (ent.get("人物") or {}).items() if v.get("说明")))

HALF_A, HALF_B = 1600, 1500   # 12-22 实测：两次各要两千，合起来写出 4400–4800（超 4300）；改各要一千五六
A_MAX, TOTAL_MAX = 2100, 4200   # 前半超过就在段落边界截短（只截尾、不改中间）；合计超了只重写后半
LAST = {"text": ""}

def part_a_prompt(ctx, o, n, extra=""):
    """2026-12-22 改：同一写手分两次顺序写。第一次只写前半章。"""
    return ctx + f"""
{extra}
【写法：本章分两次写，这是第一次——只写前半章】
从上一章结尾之后接着写，按时间往前走，写本章细纲事件的前一半：写到事件进行到一半、一个场面刚结束的地方停笔。
不写章末钩子“{o.get('hook')}”，不写细纲后一半的事，不收尾、不总结。上一章最后五百字里的句子和事一句不抄、不重演。
这一半写一千六百字左右（不少于一千四百字，不超过一千九百字）：每个场面写满现场——谁站在哪、手上拿什么、说了什么、旁边的人怎么接话、谁不吭声，不跳着概述，不把同一件事再说一遍。
{FACTS_NOTE}
【写错就整章作废的事实（正文必须与它一致）】
{_facts()}
{STYLE}
只输出正文，从第一段开始，不写章名、不写任何说明。"""

def part_b_prompt(ctx, o, n, a_text, card_a, need, extra=""):
    """第二次：从前半最后一段原文接着往后写到章末钩子；只许往后接，不往中间插。"""
    ps = gates.paras("# x\n\n" + a_text)
    last = ps[-1] if ps else ""
    left = "、".join(f"{x.get('名')}（{x.get('去向', '')}）" for x in (card_a.get("离场人物") or []) if isinstance(x, dict) and x.get("名")) or "无"
    here = "、".join(x.get("名", "") for x in (card_a.get("在场人物") or []) if isinstance(x, dict)) or "?"
    done = "；".join(str(e) for e in (card_a.get("已发生事件") or [])) or "（见前半原文）"
    return ctx + f"""
{extra}
【写法：本章分两次写，这是第二次——接着前半往后写到章末】
【前半章原文（已定稿，一个字不改，你也不许复述其中任何句子和事）】
{a_text}

【前半交接卡】
前半结束时：{card_a.get('时段', '?')}，在{card_a.get('地点', '?')}。
在场的人：{here}
已经离场的人：{left}（这些人后文若再出现，必须先写他怎么回来的；没必要就别让他再出现）
前半已经发生完的事（后半一件都不许再写一遍）：{done}
前半没做完、后半要接上的动作：{"；".join(str(x) for x in (card_a.get("未完动作") or [])) or "无"}

【前半最后一段原文】{last}
你的第一句紧接着这一段往下写，时间只往后走，不倒回去，不插回前面。把细纲里前半还没写的事按顺序写完。
这一半写 {need} 字左右（不少于 {need - 200} 字，不超过 {need + 300} 字）：写满现场动作、对白、围观者反应。
章末钩子“{o.get('hook')}”就是全章最后一段：写到那个具体的物、人、动作或台词，立刻停笔，后面一个字都不写（不写散场、不写风和天色），不总结、不预告、不写“然而/殊不知/一切才刚刚开始”。
下一章细纲里的事和台词一句都不许写。
{FACTS_NOTE}
{STYLE}
只输出后半正文（从紧接前半最后一段的那一句开始），不写章名、不写任何说明。"""

def _presence(card_a, card_b, b_text):
    """在场名单对照：前半已离场的人，后半又在场且后半正文没写回来 → 冲突（代码判定）。"""
    probs = []
    left = {x.get("名") for x in (card_a.get("离场人物") or []) if isinstance(x, dict) and x.get("名")}
    for x in card_b.get("在场人物") or []:
        nm = x.get("名") if isinstance(x, dict) else None
        if nm and nm in left and continuity.acts_outside_quotes(nm, b_text):   # 只在台词里被提到不算回来
            near = [m.start() for m in re.finditer(re.escape(nm), b_text)][:3]
            back = any(re.search(r"回来|折回|又来|赶回|跑回|转回|回到|返回|赶来|追上来|进门|上来", b_text[max(0, i - 60):i + 60]) for i in near)
            if not back: probs.append(f"人走了又在场：{nm} 前半已离场，后半又在场，没交代怎么回来")
    return probs

def cast_gate(body, o, ent=None, P=None):
    """12-24：在场人物表闸门。细纲“不在场”里的人在引号外出现（有动作/有台词）≥2 次 = 人不在却出场（第13、17、19章手改过同类错）。
    只认细纲明写的“不在场”名单（细纲出场表常不全，不能反推）。"""
    absent = [x for x in re.split(r"[、，,\s]+", str(o.get("absent", ""))) if len(x) >= 2]
    bare = re.sub(r"“[^”]*”", "", body); out = []
    bare = re.sub(r"(" + "|".join(map(re.escape, absent or ["@@"])) + r")(给的|打的|做的|磨的|说的|说过|的)", "", bare)   # “杨冶给的铁撬”是提到不是出场
    for nm in absent:
        c = bare.count(nm)
        if c >= 2: out.append(f"细纲没安排「{nm}」出场（本章他不在现场），正文引号外写了他{c}次；只能在台词里被提到")
    return out

def overrun_cut(text, o):
    """12-24：细纲“不写”名单（后面章节的事）。正文出现即为写过头：若在后 45% 且截掉后仍够 2800 字，就从该段起截掉（钩子之后的尾巴）；否则返回问题，整章重写。"""
    keys = [k for k in re.split(r"[｜|]", str(o.get("nowrite", ""))) if k.strip()]
    if not keys: return text, []
    ps = gates.paras(text); title = text.splitlines()[0]
    hit = [i for i, p in enumerate(ps) if any(k in p for k in keys)]
    if not hit: return text, []
    i = hit[0]; kept = "\n\n".join(ps[:i])
    if i >= len(ps) * 0.55 and gates.count_chars(kept) >= 2800:
        log(f"  写过头（「{[k for k in keys if k in ps[i]][0]}」在第{i}段），截掉后 {len(ps) - i} 段")
        return gates.normalize(title + "\n\n" + kept), []
    return text, [f"大段复述/写过头：第{i}段写了后面章节的事「{[k for k in keys if k in ps[i]][0]}」，本章停在钩子“{o.get('hook', '')}”"]

def next_lines_leak(body, onext):
    """下一章细纲里的引号台词出现在本章正文 → 提前写了下一章。"""
    if not onext: return []
    qs = re.findall(r"[“\"]([^”\"]{4,})[”\"]", str(onext.get("events", "")) + str(onext.get("hook", "")))
    flat = re.sub(r"[^\u4e00-\u9fff]", "", body); out = []
    for q in qs:
        k = re.sub(r"[^\u4e00-\u9fff]", "", q)
        if len(k) >= 4 and k[-6:] in flat: out.append(f"提前写了下一章的台词「{q}」")
    return out

def _hook_hit(text, o):
    qs = re.findall(r"[“\"]([^”\"]{4,})[”\"]", str(o.get("hook", "")))
    key = re.sub(r"[^\u4e00-\u9fff]", "", qs[-1])[-6:] if qs else ""
    return bool(key) and key in re.sub(r"[^\u4e00-\u9fff]", "", text)

def trim_a(a_text, o):
    """前半若已写到章末钩子或超长：在段落边界截短（只截掉尾巴，前面一字不改），后半从截断处接着写。"""
    ps = a_text.split("\n\n")
    qs = re.findall(r"[“\"]([^”\"]{4,})[”\"]", str(o.get("hook", "")))
    key = re.sub(r"[^\u4e00-\u9fff]", "", qs[-1])[-6:] if qs else ""
    cut = len(ps)
    if key:
        hit = [i for i, p in enumerate(ps) if key in re.sub(r"[^\u4e00-\u9fff]", "", p)]
        if hit: cut = max(3, int(hit[0] * 0.6)); log(f"  前半已写到章末钩子，截到第{cut}段")
    tot, keep = 0, 0
    for i, p in enumerate(ps[:cut]):
        tot += gates.count_chars(p)
        if tot > A_MAX: break
        keep = i + 1
    if keep < len(ps): log(f"  前半 {gates.count_chars(a_text)} 字，截到 {keep} 段（{sum(gates.count_chars(p) for p in ps[:keep])} 字）")
    return "\n\n".join(ps[:max(keep, 3)])

def gen_draft(ctx, o, n, tag):
    """2026-12-22：同一写手（魔搭）两次顺序写——前半章 → 抽交接卡 → 从前半最后一段接着写到钩子。只往后接，不往中间插段。
    后半字数不够：保留前半，后半整段重写一次（仍是往后接）。返回 (card, body, models, cards, probs)。"""
    ent = continuity.load(); P = canon.people()
    dead = continuity.dead_names(P, n, ent)
    day = int(ent.get("故事日", 0)); slot = (ent.get("上章交接卡") or {}).get("时段", "")
    ra = llm.generate(part_a_prompt(ctx, o, n), "draft", tag=f"{tag}A", min_len=1000)
    a_text = _clean(ra["text"]); models = [ra["model"]]
    a_text = "\n\n".join(gates.paras(gates.normalize("# x\n\n" + a_text)))
    # 12-22 17:10 加：Flash 常常第一次就一口气写到章末钩子。整章长度合格就直接用这一稿，不再截短后补后半（省两次魔搭调用；整章一次写不存在插段问题）
    whole, why = hook_cut(gates.normalize(f"# 第{n}章 {o['title']}\n\n" + a_text), o)
    if _hook_hit(a_text, o) and "没" not in why and WHOLE_MIN <= gates.count_chars(whole) <= TOTAL_MAX:
        log(f"  第一次已写成整章（{gates.count_chars(whole)} 字，到钩子），直接用，不分两半" + (f"；{why}" if why else ""))
        LAST["text"] = whole
        cw, pw = continuity.scene_card(whole.split("\n", 1)[1], day, slot, [], dead, tag=f"{tag}cardW", hint=f"本章细纲时间：{o.get('time','')}；上一章结束在故事第{day}天")
        return {}, whole.split("\n", 1)[1].strip(), models, [cw], [f"整章交接卡：{p}" for p in pw]
    a_text = trim_a(a_text, o)
    ca, pa = continuity.scene_card(a_text, day, slot, [], dead, tag=f"{tag}cardA", hint=f"本章细纲时间：{o.get('time','')}；上一章结束在故事第{day}天")
    need = max(HALF_B, WHOLE_MIN + 300 - gates.count_chars(a_text))
    b_text, cb, pb = "", {}, []
    for k in range(2):
        rb = llm.generate(part_b_prompt(ctx, o, n, a_text, ca, need,
                                        extra=("【上一次后半写得太短，这次写满字数】" if need >= HALF_B else "【上一次后半写得太长，这次写短，严格控制字数】") if k else ""), "draft", tag=f"{tag}B{k}", min_len=600)
        models.append(rb["model"]); b_text = _clean(rb["text"])
        text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + a_text + "\n\n" + b_text)
        text, why = hook_cut(text, o)
        if why: log(f"  章末：{why}")
        LAST["text"] = text
        tot = gates.count_chars(text)
        if WHOLE_MIN <= tot <= TOTAL_MAX or k: break
        if tot > TOTAL_MAX:
            need = max(900, need - (tot - 3600)); log(f"  两半合计 {tot} 字，太长，后半按 {need} 字重写一次（保留前半）")
        else: log(f"  两半合计 {tot} 字，后半重写一次（保留前半）")
    left = [x.get("名") for x in (ca.get("离场人物") or []) if isinstance(x, dict) and x.get("名")]
    cb, pb = continuity.scene_card(b_text, ca.get("故事日", day), ca.get("时段", ""), left, dead, tag=f"{tag}cardB", hint="这一场是同一章的后半，紧接前半")
    body = text.split("\n", 1)[1].strip()
    probs = [f"前半交接卡：{p}" for p in pa] + [f"后半交接卡：{p}" for p in pb] + _presence(ca, cb, b_text)
    return {}, body, models, [ca, cb], probs

def apply_patches(text, j):
    ps = gates.paras(text); title = text.splitlines()[0]
    for it in (j.get("改") or []) if isinstance(j, dict) else []:
        try: k = int(it.get("段号"))
        except Exception: continue
        if 0 <= k < len(ps) and it.get("新段"): ps[k] = _clean(str(it["新段"])) or ps[k]
    return gates.normalize(title + "\n\n" + "\n\n".join(ps))

def insert_more(text, need, o, card, n, tag, pos=0.55):
    ps = gates.paras(text); title = text.splitlines()[0]
    k = max(3, int(len(ps) * pos))
    r = llm.generate(insert_prompt(n, "\n".join(ps[max(0, k - 8):k]), "\n".join(ps[k:k + 5]), need + 150, o, card), "draft", tag=tag, min_len=200)
    ps = ps[:k] + [_clean(r["text"])] + ps[k:]
    return gates.normalize(title + "\n\n" + "\n\n".join(ps)), r["model"]

def write_one(n, P, book):
    llm.ms_chapter_reset()
    try:
        return _write_one(n, P, book)
    except llm.MSCapReached as e:
        if "本章" in str(e):
            if LAST.get("text"):
                os.makedirs(os.path.join(canon.STATE, "rejected"), exist_ok=True)
                open(os.path.join(canon.STATE, "rejected", f"第{n:03d}章.md"), "w", encoding="utf-8").write(LAST["text"])
            blocked(n, f"{e}（单章魔搭调用上限，说明这一章反复写不过），停写。看 audit_log.jsonl 最后几条。")
            return False
        raise SystemExit(f"第{n}章没写完：{e}。明天额度重置后再触发。")

def _write_one(n, P, book):
    t0 = time.time()
    outs = canon.outlines()
    o = outs.get(n)
    if not o or not o.get("detail"):
        raise SystemExit(f"第{n}章没有细纲（规划步骤应先生成）")
    cur_state = canon.ledger_current()
    if int(cur_state["章"]) != n - 1: raise SystemExit(f"账本状态停在第{cur_state['章']}章，与要写的第{n}章不接")
    cur = cur_state["账本"]
    prev_time = canon.parse_time(cur_state["纪年"])
    ct = canon.parse_time(o["time"])
    chapter_time = (ct[0] or prev_time[0], ct[1] or prev_time[1]) if ct else tuple(prev_time)
    if chapter_time < tuple(prev_time):
        blocked(n, f"细纲时间 {o['time']} 早于上一章 {cur_state['纪年']}（时间倒退），先修细纲。"); return False
    exp = canon.expected_after(n, cur, o, book)
    prev_text = open(canon.chapter_path(n - 1), encoding="utf-8").read() if n > 1 else ""
    prev_tail = "\n".join(gates.body_lines(prev_text))[-500:] if prev_text else ""
    dead = [k for k, d in P.items() if d.get("death") is not None and d["death"] < n]
    future = [k for k, d in P.items() if k != canon.HERO and min([x for x in (d.get("appear"), d.get("mention_from")) if x is not None] or [0]) > n]
    log(f"第{n}章 {o['title']} 时间 {canon.fmt_time(chapter_time)} 写前账本 {fmt_ledger(cur)}")
    ent = continuity.load()
    if int(ent.get("章", 0)) != n - 1: raise SystemExit(f"实体状态账停在第{ent.get('章')}章，与要写的第{n}章不接")
    state_txt = continuity.prompt_block(ent)
    ctx = build_prompt(n, o, outs.get(n + 1), cur, exp, prev_tail, P, chapter_time, ent)
    history, models = [], []
    card, body, ms, cards, sprobs = gen_draft(ctx, o, n, f"ch{n}a1"); models += ms
    regen_for_conflict = False
    consensus = {}
    text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + body)
    attempt = 1
    # 允许的“N石”：本章及此前各章细纲的数（前文定下的租额、欠债可以再提）+ 实体状态账里记的数
    otext = " ".join(str(oo.get(k, "")) for kk, oo in outs.items() if kk <= n for k in ("events", "numbers", "hook", "title")) + json.dumps(ent.get("物件", {}), ensure_ascii=False)
    allowed = {int(x) for x in re.findall(r"\d+", otext)} | {canon.cn2int(x) for x in re.findall(r"[零一二三四五六七八九十百千万两]{2,}", otext)} | set(cur.values()) | set(exp.values())
    allowed.discard(None)
    while True:
        text = gates.merge_telegraph(gates.raise_single(gates.split_dialogue(text)))
        text, over = overrun_cut(text, o)   # 长台词拆段、单句成段比例：确定性处理，不花模型调用
        fails, warns = gates.check(text, prev_text, n, o.get("title", "") + o.get("events", "") + o.get("hook", "") + o.get("cast", ""),
                                   ledger_static=all(exp.get(k) == cur.get(k) for k in canon.STD), allowed_nums=allowed)
        fails += next_lines_leak("\n".join(gates.body_lines(text)), outs.get(n + 1))
        fails += cast_gate("\n".join(gates.body_lines(text)), o, ent, P)
        fails += over
        conflicts = list(sprobs)
        if not gates.classify(fails)[0] and gates.classify(fails)[1] < 1500:   # 没有整稿问题就同时校账（双模型投票），一轮把问题都改掉
            af, ac, aw, consensus = audit.run(n, text, cur, exp, o, P, prev_time, chapter_time, state=state_txt + "\n【上一章最后五百字】\n" + prev_tail)
            fails, warns, conflicts = fails + af, warns + aw, conflicts + ac
        if conflicts:   # 连续性冲突：整章重写一次（不打补丁），仍有就停写
            history.append({"章": n, "第几稿": attempt, "字数": gates.count_chars(text), "冲突": conflicts, "拦截": fails, "提醒": warns})
            append(os.path.join(canon.STATE, "audit_log.jsonl"), json.dumps(history[-1], ensure_ascii=False) + "\n")
            log(f"  第{attempt}稿 连续性冲突 {len(conflicts)}：" + " | ".join(conflicts)[:900])
            if regen_for_conflict:
                os.makedirs(os.path.join(canon.STATE, "rejected"), exist_ok=True)
                open(os.path.join(canon.STATE, "rejected", f"第{n:03d}章.md"), "w", encoding="utf-8").write(text)
                blocked(n, "连续性冲突（两票确认或交接卡代码判定），整章重写一次后仍存在，停写：\n" + "\n".join("- " + c for c in conflicts) +
                        f"\n\n最后一稿存于 hani/work/state/rejected/第{n:03d}章.md")
                return False
            regen_for_conflict = True; attempt += 1
            card, body, ms, cards, sprobs = gen_draft(ctx + "\n【上一稿因连续性冲突被整章作废】" + "；".join(conflicts) + "。这次务必避免。", o, n, f"ch{n}a{attempt}")
            models += ms; text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + body)
            continue
        history.append({"章": n, "第几稿": attempt, "字数": gates.count_chars(text), "拦截": fails, "提醒": warns})
        append(os.path.join(canon.STATE, "audit_log.jsonl"), json.dumps(history[-1], ensure_ascii=False) + "\n")
        log(f"  第{attempt}稿 字数{gates.count_chars(text)} 拦截{len(fails)}：" + " | ".join(fails)[:900])
        if warns: log("  提醒：" + " | ".join(warns)[:500])
        if not fails: break
        if attempt > MAX_FIX:
            os.makedirs(os.path.join(canon.STATE, "rejected"), exist_ok=True)
            open(os.path.join(canon.STATE, "rejected", f"第{n:03d}章.md"), "w", encoding="utf-8").write(text)
            blocked(n, f"初稿加 {MAX_FIX} 次重写都未通过。最后一稿问题：\n" + "\n".join("- " + f for f in fails) +
                    f"\n\n最后一稿存于 hani/work/state/rejected/第{n:03d}章.md")
            return False
        attempt += 1
        if len(history) >= 2 and any("别报人口" in f for f in history[-2]["拦截"]) and any("别报人口" in f for f in fails):
            text = gates.drop_recital(text); log("  报总数的句子模型两轮没改，确定性删除")
        g, short, local = gates.classify(fails)
        if g or short > 1500:
            log(f"  整稿文风/字数问题（{'；'.join(g) or f'缺{short}字'}），整章重写")
            card, body, ms, cards, sprobs = gen_draft(ctx + "\n【上一稿被打回的原因】" + "；".join(g or [f"字数缺{short}"]) + "。这次务必避免。", o, n, f"ch{n}a{attempt}")
            models += ms; text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + body)
            continue
        if short and not local:   # 2026-12-22：不再往中间插段；字数不够整章按两次顺序写重来
            log(f"  缺 {short} 字，整章两次顺序写重来")
            card, body, ms, cards, sprobs = gen_draft(ctx + f"\n【上一稿字数缺{short}字】这次每个场面写满。", o, n, f"ch{n}a{attempt}")
            models += ms; text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + body); continue
        if local:
            loc = gates.locate(text, local, prev_text, n)
            unloc = loc.pop(-1, [])
            ps = gates.paras(text)
            items = {k: (ps[k], r) for k, r in sorted(loc.items())[:40]}
            if unloc and not items:
                log(f"  定位不到段落的问题，整章重写：{unloc}")
                card, body, ms, cards, sprobs = gen_draft(ctx + "\n【上一稿被打回的原因】" + "；".join(unloc) + "。这次务必避免。", o, n, f"ch{n}a{attempt}")
                models += ms; text = gates.normalize(f"# 第{n}章 {o['title']}\n\n" + body); continue
            if items:
                j, m = llm.get_json(patch_prompt(n, items, o, exp, P, chapter_time, future, dead), role="patch", tag=f"ch{n}a{attempt}patch", avoid_prov=("modelscope",))   # 改稿不占魔搭额度（留给两次顺序写）
                models.append(m); text = apply_patches(text, j)
    os.makedirs(canon.CH, exist_ok=True)
    open(canon.chapter_path(n), "w", encoding="utf-8").write(text)
    dead_now = [k for k, d in P.items() if d.get("death") == n]
    got = list(cur_state.get("已得之地", []))
    for k, v in canon.places().items():
        if v["ch"] == n and k not in got: got.append(k)
    canon.save_json(os.path.join(canon.STATE, "ledger_current.json"),
                    {"章": n, "纪年": canon.fmt_time(chapter_time), "账本": exp, "已得之地": got, "已死": cur_state.get("已死", []) + dead_now})
    continuity.save(continuity.update_after_chapter(n, ent, cards, consensus.get("人物状态变化", []), consensus.get("故事日差"), P))
    secs = int(time.time() - t0)
    diff = "；".join(f"{k} {cur.get(k)}→{exp[k]}" for k in canon.STD if exp.get(k) != cur.get(k)) or "无变动"
    append(os.path.join(canon.TRACK, "账本流水.md"), f"| {n} | {canon.fmt_time(chapter_time)} | {fmt_ledger(exp)} | {diff} |\n",
           "# 账本流水（写作流水线自动维护，一章一行）\n\n| 章 | 纪年 | 写后账本 | 本章变动 |\n|---|---|---|---|\n")
    append(os.path.join(canon.TRACK, "写前卡.md"), f"\n## 第{n}章 {o['title']}\n" + ("\n".join(f"- {k}：{v}" for k, v in card.items()) if isinstance(card, dict) and card else "（模型未给写前卡）") + "\n", "# 写前卡（每章写前六项）\n")
    blocked_hist = [h for h in history if h["拦截"]]
    main_model = max(set(models), key=models.count) if models else ""
    append(os.path.join(canon.STATE, "progress.md"),
           f"| {n} | {o['title']} | {gates.count_chars(text)} | {attempt} | {main_model}（魔搭{llm.ms_chapter_used()}次） | {secs} | {'；'.join(x for h in blocked_hist for x in h['拦截'])[:300] or '—'} |\n",
           f"# 《{canon.TITLE}》写作进度（hani-write 自动维护）\n\n| 章 | 章名 | 字数 | 稿数 | 主力模型 | 耗时秒 | 被拦下的问题 |\n|---|---|---|---|---|---|---|\n")
    log(f"第{n}章入库：{gates.count_chars(text)} 字，{attempt} 稿，{secs} 秒，魔搭 {llm.ms_chapter_used()} 次（今日累计 {llm.ms_used_today()}），模型 {models}")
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
        if llm.ms_used_today() > llm.MS_DAY_CAP - llm.MS_CHAPTER_CAP:
            log(f"今日魔搭已用 {llm.ms_used_today()} 次，再写一章可能超过日上限 {llm.MS_DAY_CAP}（免费额度一半），停"); break
        if plan.need_plan(n):
            ok = plan.run(n)
            if a.commit: commit(f"hani: 规划第{n}章起后续细纲" if ok else f"hani: 规划第{n}章起细纲失败 BLOCKED")
            if not ok: raise SystemExit(2)
        ok = write_one(n, P, book)
        if a.commit: commit(f"hani: 第{n}章" if ok else f"hani: 第{n}章 BLOCKED")
        if not ok: raise SystemExit(2)
        done += 1
    log(f"本次写成 {done} 章；模型调用：{llm.USAGE}")
    if done == 0 and not os.path.exists(BLOCKED) and last_chapter() < 340: raise SystemExit("一章都没写成（可能是今日魔搭额度已到上限）")

if __name__ == "__main__":
    main()
