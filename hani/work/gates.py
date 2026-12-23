#!/usr/bin/env python3
"""hani 确定性闸门（不调模型）：排版重排、硬指标、禁用词/套话、红线词、重复句（本章内+跨上一章）、章末套路、oh-story 句式/退化扫描。
返回 (fails, warns)。fails 非空 = 本稿不入库。命令行：python3 gates.py 章节.md [上一章.md]"""
import os, re, sys, json, subprocess, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon
ROOT = os.path.dirname(canon.H)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import relayout as RL

OHS = os.path.join(ROOT, "refs/oh-story-claudecode/skills/story-deslop/scripts")
BANNED = ["那笔租", "瞬间", "仿佛", "不禁", "一丝", "一抹", "嘴角勾起", "眼中闪过", "空气仿佛凝固", "心中一凛", "倒吸一口凉气", "难以言喻",
          "不容置疑", "深邃", "微微一笑", "缓缓开口", "命运的齿轮", "这一刻", "他知道的是", "他不知道的是", "她不知道的是",
          "这意味着", "由此可见", "真正重要的是", "不难看出", "事实证明", "不易察觉", "指节泛白", "指尖轻叩", "眸光", "如潮水般",
          "宛如", "指节发白", "记忆碎片涌", "记忆如潮", "识海", "不由自主", "这组数字", "冰冷的数字", "粮储数目", "心头一震", "眼神一凛", "嘴角上扬", "不由得", "下意识", "莫名", "一股莫名", "缓缓吐出", "似乎在诉说", "岁月的痕迹"]
END_CLICHE = re.compile(r"他不知道的是|他们不知道的是|殊不知|谁也没想到|谁都没想到|一场(更大的)?风暴|正在酝酿|山雨欲来|暗流涌动|(这|一切)(才|只)是(刚刚)?开始|才刚刚开始|注定无人入眠|注定(是)?一个不眠之夜|危险正在逼近|命运的齿轮|即将(来临|降临|到来)|拉开了序幕")
REDLINE = {
    "系统/面板": r"系统提示|宿主|面板|签到|叮[！!，]|任务奖励|属性点",
    "民族蔑称": r"蛮子|南蛮子|夷狗|猡猡|生番|獠人|蛮夷之辈|狗蛮",
    "现代国名": r"越南|泰国|缅甸|柬埔寨|老挝|马来西亚|印尼|东南亚",
    "现代物件": r"火枪|火绳枪|鸟铳|火炮|炮弹|手榴弹|炸药包|雷管|水泥|玻璃窗|肥皂|酒精|硫酸|硝酸|化肥|农药|塑料|橡胶|青蒿素|奎宁|抗生素|疫苗|蒸汽机|发电|电灯|手机|自行车",
    "现代度量": r"[0-9一二三四五六七八九十百两几半]+(公里|公斤|米高|米宽|米长|米深|厘米|摄氏度|个小时|小时)",
    "现代政治词": r"民主|选举|人民代表|宪法|国家主权|民族自决|殖民|帝国主义|银行|纸币|股份",
    "网络用语": r"OK|ok|yyds|绝绝子|打卡|内卷|躺平|666",
    "屠城杀降": r"屠城|屠寨|杀降|坑杀",
    "时代错物": r"玉米|苞谷|包谷|番薯|红薯|地瓜|土豆|马铃薯|洋芋|辣椒|烟草|旱烟|烟袋|烟锅|烟杆|烟丝|烟斗|烟叶|铁轨|钢轨|花生|南瓜|番茄|西红柿|向日葵|葵花籽|火柴|煤油|眼镜|分钟|秒钟|公告牌|告示牌|布告栏|照片",
}
# 正文禁出现的写作元词（细纲备注）。比 canon.META_WORDS 窄：去掉“回收/账本/入账/闲笔”这类正文里可能正常出现的词
META = r"怪异预算|永不回收|读者体验|爽点|打断点|卷[一二三四五六七八]节点|配角议题|配角自主|反直觉选择|延迟伏笔|写前卡|伏笔|不入账|流水备注|章末钩子|细纲"
ALIAS = {}
for s in canon.ledger_book()["标准名"]:
    for a in s.get("禁用别名", []): ALIAS[a] = s["标准名"]
SENT = re.compile(r"[^。！？!?…]+(?:[。！？!?]|…+)+[”’」』）)]*")
NUMTOK = r"[0-9零〇一二两三四五六七八九十百千万]+"

def body_lines(text):
    return [l.strip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]

def count_chars(text):
    return sum(len(re.sub(r"\s", "", l)) for l in body_lines(text))

def normalize(text):
    """确定性修整：半角引号成对转全角、去行首缩进、去 markdown 加粗、多空行，再按番茄规范重排（只加换行不改字）。"""
    t = text.replace("\r", "")
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    out = []
    for l in t.split("\n"):
        if '"' in l:
            parts = l.split('"'); l = parts[0]
            for i, p in enumerate(parts[1:]): l += ("“" if i % 2 == 0 else "”") + p
        l = l.replace("「", "“").replace("」", "”")
        if "'" in l:
            parts = l.split("'"); l = parts[0]
            for i, p in enumerate(parts[1:]): l += ("‘" if i % 2 == 0 else "’") + p
        if "‘" in l:   # 不在双引号里的单引号台词 → 双引号
            buf, depth = "", 0
            for ch in l:
                if ch == "“": depth += 1
                elif ch == "”": depth = max(0, depth - 1)
                if depth == 0 and ch == "‘": ch = "“"
                elif depth == 0 and ch == "’": ch = "”"
                elif ch == "“" and False: pass
                buf += ch
            l = buf
        out.append(l.strip())
    t = re.sub(r"\n{2,}", "\n\n", "\n".join(out)).strip() + "\n"
    t = dedupe(t)
    new = RL.relayout(t)
    new = one_sentence(new)
    if not RL.verify(t, new): raise RuntimeError("relayout 自检失败（改了字），拒绝使用")   # t 已是去重后的文本
    return new

def _sh(x):
    h = re.sub(r"[^\u4e00-\u9fff]", "", x); return {h[i:i + 5] for i in range(len(h) - 4)}

def dedupe(text):
    """删掉后出现的重复句/近似重复句（≥10 汉字、5 字片段重合 ≥60%）。只删整句，不改别的字。"""
    seen = []; out = []
    for line in text.split("\n"):
        if line.startswith("#") or not line.strip():
            out.append(line); continue
        keep = []
        for s_ in SENT.findall(line) or [line]:
            h = _sh(s_)
            if len(re.sub(r"[^\u4e00-\u9fff]", "", s_)) >= 10 and h and any(len(h & g) / min(len(h), len(g)) >= 0.6 for g in seen):
                continue
            if h: seen.append(h)
            keep.append(s_)
        rest = line[len("".join(SENT.findall(line))):] if SENT.findall(line) and "".join(SENT.findall(line)) == line[:len("".join(SENT.findall(line)))] else ""
        nl = "".join(keep) + rest if SENT.findall(line) else line
        if nl.count("“") != nl.count("”"): nl = line   # 删句会弄坏引号时不删
        out.append(nl)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))

def one_sentence(text):
    """叙事段再按句末拆到一句一段（07：基本一句一段）；拆出来 ≤8 字的碎句并回前一句；含引号的段保持 relayout 的分组。只加换行，不改字。"""
    out = []
    for block in text.split("\n\n"):
        b = block.strip()
        if not b or b.startswith("#") or "“" in b or "”" in b:
            out.append(block); continue
        ss = [x for x in SENT.findall(b)]
        if "".join(ss) != b.replace("\n", "") or len(ss) <= 1:
            out.append(block); continue
        parts = []
        for x in ss:
            if parts and (len(x) <= 8 or len(parts[-1]) <= 8) and len(parts[-1]) + len(x) <= 50: parts[-1] += x
            else: parts.append(x)
        out.append("\n\n".join(parts))
    return "\n\n".join(out)

def paras(text):
    return body_lines(text)

def _sh4(x):
    h = re.sub(r"[^\u4e00-\u9fff]", "", x); return {h[i:i + 4] for i in range(len(h) - 3)}

def rehash_score(ps, i, win=6):
    """第 i 段起 win 段的 4 字片段，有多少比例在前文出现过（大段复述 = 把已经写过的事换个说法再写一遍）。
    校准（2026-12-21）：Hark 手写第1–3章最高 0.04–0.10；免费模型拼接复述稿 0.30、0.75。"""
    w = _sh4("".join(ps[i:i + win])); e = _sh4("".join(ps[:i]))
    return len(w & e) / len(w) if w else 0.0

def rehash(ps, thr=0.22):
    best = max(((rehash_score(ps, i), i) for i in range(3, max(3, len(ps) - 3))), default=(0, 0))
    return best if best[0] >= thr else None


MONTHS = {"正": 1, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "冬": 11, "十一": 11, "十二": 12, "腊": 12}
DATE_RE = re.compile(r"(十一|十二|正|二|三|四|五|六|七|八|九|十|冬|腊)月(初[一二三四五六七八九十]|二十[一二三四五六七八九]?|廿[一二三四五六七八九]?|三十|十[一二三四五六七八九]?)")
def _day(d):
    if d.startswith("初"): return {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}[d[1]]
    d = d.replace("廿", "二十")
    if d == "三十": return 30
    if d.startswith("二十"): return 20 + ({"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}.get(d[2:], 0))
    if d.startswith("十"): return 10 + ({"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}.get(d[1:], 0))
    return 0
def narr_dates(narr):
    """引号外的“X月Y”日期，按出现顺序；跨年（腊月→正月）按次年算。返回 [(序值, 原文)]。"""
    out, year, last_m = [], 0, None
    for m in DATE_RE.finditer(narr):
        mo = MONTHS[m.group(1)]
        if last_m is not None and last_m >= 11 and mo <= 2: year += 1
        elif last_m is not None and last_m <= 2 and mo >= 11: year -= 1
        last_m = mo
        out.append(((year, mo, _day(m.group(2))), m.group(0)))
    return out

def check(text, prev_text="", n=0, outline_terms="", ledger_static=False, allowed_nums=None):
    fails, warns = [], []
    ps = paras(text)
    body = "\n".join(ps)
    nch = count_chars(text)
    if nch < 2800 or nch > 4300: fails.append(f"字数 {nch}，要求 2800–4300（目标 3000–3300）")
    # 段落
    narr_long, dlg_long = [], []
    for p in ps:
        isd = "“" in p
        L = len(p)
        if not isd and L > 50: narr_long.append(p)
        if isd and L > 80: dlg_long.append(p)
    if narr_long: fails.append(f"叙事段超过 50 字 {len(narr_long)} 段（须拆成短句，每句一段）：" + "｜".join(x[:30] + "…" for x in narr_long[:6]))
    if dlg_long: fails.append(f"对话段超过 80 字 {len(dlg_long)} 段（长台词拆两段并加动作）：" + "｜".join(x[:30] + "…" for x in dlg_long[:4]))
    if ps:
        avg = sum(len(p) for p in ps) / len(ps)
        single = sum(1 for p in ps if len(SENT.findall(p)) <= 1) / len(ps)
        if avg < 18 or avg > 40: fails.append(f"段均 {avg:.1f} 字（要求 22–35，容差 18–40）")
        elif avg < 22 or avg > 35: warns.append(f"段均 {avg:.1f} 字（目标 22–35）")
        if single < 0.75: fails.append(f"单句成段 {single:.0%}（要求 ≥75%）")
        run = best = 0
        for p in ps:
            run = run + 1 if len(p) <= 8 and not p.lstrip().startswith("“") else 0; best = max(best, run)   # 12-22：短台词一来一回不算电报体（只数叙述短段）
        if best >= 4: fails.append(f"连续 {best} 段 ≤8 字（电报体）")
    # 引号
    if '"' in body: fails.append(f"半角引号 {body.count(chr(34))} 个")
    if body.count("“") != body.count("”"): warns.append(f"引号不成对 “{body.count('“')} ”{body.count('”')}")
    narr = re.sub(r"“[^”]*”", "", body)
    # 禁用词
    for w in BANNED:
        c = len(re.findall(r"一抹(?=[\u4e00-\u9fff])", body)) if w == "一抹" else body.count(w)
        if c: fails.append(f"禁用词「{w}」×{c}")
    if "——" in narr: fails.append(f"旁白破折号 ×{narr.count('——')}")
    m = re.findall(r"[^。！？\n]{0,12}(明白了|意识到|知道了|发现了)一件事[：:]", narr)
    keepq = re.sub(r"“[^”]*”", "“”", body)
    if m or re.search(r"[\u4e00-\u9fff]{2,10}[：:](?!“)", keepq): fails.append("解释式冒号（旁白里“……：”后面不是台词）")
    m = re.findall(r"不是[^，。！？\n]{1,20}[，,]?而是", narr)
    if len(m) > 1: fails.append(f"不是A而是B 句式 ×{len(m)}")
    if re.search(r"[0-9]", body): fails.append("正文出现阿拉伯数字（一律用汉字数字）")
    meta = sorted(set(re.findall(META, body)))
    if meta: fails.append(f"写作备注漏进正文（细纲元信息）：{'、'.join(meta[:6])}")
    lat = re.findall(r"[A-Za-z]{2,}", body)
    if lat: fails.append(f"正文混进英文/代码字符（模型乱码）：{'、'.join(lat[:5])}")
    if n and n <= 3:
        cn = re.findall(r"大理|交趾|占城|真腊|蒲甘|三佛齐", body)
        if len(cn) > 1: fails.append(f"黄金三章国名最多出现一次，本章 {len(cn)} 次（{'、'.join(cn)}），留一个其余改成“山外”“坝子那边”等")
    # 红线
    for k, pat in REDLINE.items():
        scope = body[500:] if (n == 1 and k in ("现代物件", "现代度量", "现代政治词", "时代错物")) else body   # 第1章开头允许≤400字现代段
        hit = re.findall(pat, scope)
        if hit:
            if k == "屠城杀降": warns.append(f"红线词需人工看：{k} {set(hit)}")
            else: fails.append(f"红线：{k} {sorted(set(h if isinstance(h, str) else h[0] for h in hit))[:5]}")
    # 标准名别名 + 数字
    for a, std in ALIAS.items():
        for mm in re.finditer(re.escape(a), body):
            ctx = body[max(0, mm.start() - 6):mm.end() + 6]
            if re.search(NUMTOK + r"\s*[石口斤两匹头艘人]", ctx) and a not in ("钱", "家", "药", "舟"):
                fails.append(f"账本数字用了别名「{a}」（标准名「{std}」）：…{ctx}…"); break
    # 重复句
    seen, dup = set(), []
    for s in SENT.findall(body):
        s = s.strip()
        if len(s) >= 15:
            if s in seen and s not in dup: dup.append(s)
            seen.add(s)
    if dup: fails.append("本章整句重复：" + "｜".join(x[:24] for x in dup[:3]))
    if prev_text:
        prev = {s.strip() for s in SENT.findall("\n".join(paras(prev_text))) if len(s.strip()) >= 15}
        cross = [s.strip() for s in SENT.findall(body) if s.strip() in prev]
        if len(cross) >= 1: fails.append(f"与上一章整句重复 {len(cross)} 句（疑似拼接/复读）：" + "｜".join(x[:24] for x in cross[:3]))
    # 近似重复句（5 字片段重合 ≥60%）：拼接复读、同一句台词换几个字再说一遍
    sents = [x.strip() for x in SENT.findall(body) if len(re.sub(r"[^\u4e00-\u9fff]", "", x)) >= 10]
    def sh(x):
        h = re.sub(r"[^\u4e00-\u9fff]", "", x); return {h[i:i + 5] for i in range(len(h) - 4)}
    shs = [sh(x) for x in sents]; near = []
    for i in range(len(sents)):
        for j in range(i + 1, len(sents)):
            a, b = shs[i], shs[j]
            if a and b and len(a & b) / min(len(a), len(b)) >= 0.6 and sents[i] != sents[j]:
                near.append(sents[j]); break
    if near: fails.append(f"近似重复 {len(near)} 句（同一句话换几个字又说一遍）：" + "｜".join(x[:24] for x in near[:4]))
    rh = rehash(ps)
    if rh: fails.append(f"大段复述：第{rh[1]}段起六段有 {rh[0]:.0%} 的说法前文已出现（同一件事写了两遍）：「{ps[rh[1]][:24]}」")
    # 同一个具体数字（十以上）全章出现超过 2 次 = 反复念账；本章细纲点名的剧情数放宽到 4 次（如第11章“二十个劳力”是换工核心）
    outline_nums = {canon.cn2int(x) for x in re.findall(r"[零一二三四五六七八九十百千万两]{2,}", outline_terms or "")}
    outline_nums.discard(None)
    for num, c in collections.Counter(re.findall(r"[一二三四五六七八九两][十百千万][零一二三四五六七八九十百千万两]*", body)).items():
        lim = 4 if canon.cn2int(num) in outline_nums else 2
        if c > lim and len(num) >= 2: fails.append(f"同一个数「{num}」出现 {c} 次（剧情数最多 4 次、账本数 2 次，交代过就换指代）"); break
    if ledger_static:
        rec = re.findall(r"(?:人口|寨丁|粮储)[^，。！？“”]{0,4}[一二三四五六七八九十百千万零两]+", re.sub(r"“[^”]*”", "", body))
        if rec: fails.append(f"本章账本无变动，正文别报人口/寨丁/粮储总数（{'、'.join(rec[:3])}）")
    # “N石”只许用细纲/账本里出现过的数（十石以内的零碎数不管）：防租额、借谷写错
    if allowed_nums:
        bad = []
        for mm in re.finditer(r"([零一二三四五六七八九十百千万两]+)石", body):
            v = canon.cn2int(mm.group(1))
            if v is not None and v > 10 and v not in allowed_nums: bad.append(mm.group(0))
        if bad: fails.append(f"数字不在细纲里：{'、'.join(sorted(set(bad))[:5])}（细纲写的是 {'、'.join(str(x) for x in sorted(allowed_nums) if x > 10)}）")
    hero_old = "卢青禾"
    cut = 600 if n == 1 else 0
    if body[cut:].count(hero_old) > (2 if n == 1 else 1): fails.append(f"醒来后的叙述一律称“朗冲”，「{hero_old}」在醒来后出现 {body[cut:].count(hero_old)} 次")
    # 三段说同一件事的高频词复读（同一 4 字串在全章出现 ≥6 次，人名/标准名除外）
    grams = {}
    for i in range(len(narr) - 3):
        g = narr[i:i + 4]
        if re.fullmatch(r"[\u4e00-\u9fff]{4}", g): grams[g] = grams.get(g, 0) + 1
    names = set(canon.people()) | set(canon.STD) | {canon.HERO}
    rep = [(g, c) for g, c in grams.items() if c >= 6 and not any(x in g for x in names)]
    if rep: warns.append("高频 4 字串：" + "、".join(f"{g}×{c}" for g, c in sorted(rep, key=lambda x: -x[1])[:6]))
    rep10 = [(g, c) for g, c in rep if c >= 12 and g not in outline_terms]
    if rep10: fails.append("同一说法复读 ≥12 次：" + "、".join(f"{g}×{c}" for g, c in sorted(rep10, key=lambda x: -x[1])[:5]))
    # 12-24：哈尼人无姓（第10、13、18章三次手改“姓什么”）；只有汉人/白人（谭简、杨冶）有姓
    for mm in re.finditer(r"姓什么|贵姓|姓啥|什么姓", body):
        ctx = body[max(0, mm.start() - 40):mm.end() + 40]
        if not re.search(r"汉人|白人|谭|杨|汉家|大理", ctx):
            fails.append(f"哈尼人无姓：「{body[max(0, mm.start() - 8):mm.end() + 2]}」改成“叫什么”"); break
    # 12-24：旁白日期只许往后走（第15、20章手改日期乱）：引号外的“X月Y日”按出现顺序不得倒退
    seq = narr_dates(narr)
    for (a, ta), (b, tb) in zip(seq, seq[1:]):
        if b < a: fails.append(f"旁白日期倒退：先写「{ta}」后写「{tb}」（叙述时间只往后走，回忆请放进台词或删）"); break
    # 章末
    tail = "".join(ps[-3:])
    if END_CLICHE.search(tail) or (ps and re.match(r"^(然而|可是|但是|只是)[，,]", ps[-1])):
        fails.append("章末套路悬念/总结句，改成停在具体动作、台词、怪东西或新出现的人上")
    if ps and re.fullmatch(r"[^“”]{0,14}(值得|结束了|开始了|迫在眉睫|不会太远)[。！]", ps[-1]): fails.append("章末总结式短句")
    # 开头建立镜头
    if ps and re.search(r"^(抬头|仰头)?(望|看)(着|向)?天|深吸一口气", ps[0]): warns.append("开头是建立镜头/深吸气")
    # oh-story 扫描
    tmp = "/tmp/hani_gate_tmp.md"; open(tmp, "w", encoding="utf-8").write(text)
    for script, args in (("check-ai-patterns.js", ["--json", "--mode=long"]), ("check-degeneration.js", ["--json"])):
        r = subprocess.run(["node", os.path.join(OHS, script), *args, tmp], capture_output=True, text=True, timeout=60)
        try: d = json.loads(r.stdout)
        except Exception: raise RuntimeError(f"{script} 输出无法解析：{r.stdout[:200]} {r.stderr[:200]}")
        f = d.get("findings", [])
        blk = [x for x in f if x.get("severity") == "blocking" or x.get("level") == "blocking"]
        rr = [x for x in f if x.get("severity") == "review_required" or x.get("level") == "review_required"]
        if script.startswith("check-degeneration"):
            if f: fails.append("oh-story 退化：" + "；".join(str(x.get("type") or x.get("rule") or x.get("message"))[:40] for x in f[:4]))
        else:
            if d.get("blocking", len(blk)): fails.append("oh-story 句式 blocking：" + "；".join(_fdesc(x) for x in blk[:4]))
            nrr = d.get("review_required", len(rr))
            if nrr > 2: fails.append(f"oh-story 句式 review_required {nrr} 处：" + "；".join(_fdesc(x) for x in rr[:5]))
            elif nrr: warns.append(f"oh-story review_required {nrr}：" + "；".join(_fdesc(x) for x in rr[:3]))
    return fails, warns

def _fdesc(x):
    t = x.get("class") or x.get("type") or x.get("rule") or ""
    s = x.get("excerpt") or x.get("text") or x.get("snippet") or x.get("match") or ""
    return f"{t}「{str(s)[:30]}」"

if __name__ == "__main__":
    t = open(sys.argv[1], encoding="utf-8").read()
    pv = open(sys.argv[2], encoding="utf-8").read() if len(sys.argv) > 2 else ""
    t2 = normalize(t)
    f, w = check(t2, pv)
    print("字数", count_chars(t2)); [print("[FAIL]", x) for x in f]; [print("[WARN]", x) for x in w]
    sys.exit(1 if f else 0)

GLOBAL_KEYS = ("段均", "单句成段", "连续", "大段复述")
def classify(fails):
    """把 fails 分成：global（整稿文风问题，需重写）、short（字数不足多少字，0=不缺）、local（可逐段修）。"""
    g = [f for f in fails if f.startswith(GLOBAL_KEYS)]
    for f in fails:
        m = re.match(r"字数 (\d+)", f)
        if m and int(m.group(1)) > 4300: g.append(f"字数 {m.group(1)} 超过 4300，太长")
    short = 0
    for f in fails:
        m = re.match(r"字数 (\d+)", f)
        if m and int(m.group(1)) < 2800: short = 3100 - int(m.group(1))
    local = [f for f in fails if f not in g and not f.startswith("字数")]
    return g, short, local

def locate(text, fails, prev_text="", n=0):
    """逐段定位问题：{段号: [原因]}（段号是 paras(text) 的下标）。定位不到的原因放进 key -1。"""
    ps = paras(text); out = {}
    def add(i, r):
        out.setdefault(i, [])
        if r not in out[i]: out[i].append(r)
    joined = "\n".join(fails)
    for i, p in enumerate(ps):
        isd = "“" in p; nq = re.sub(r"“[^”]*”", "“”", p); narr = re.sub(r"“[^”]*”", "", p)
        if not isd and len(p) > 50: add(i, f"叙事段 {len(p)} 字，超过五十字，拆成短句")
        if isd and len(p) > 80: add(i, f"对话段 {len(p)} 字，超过八十字，拆两段加动作")
        for w in BANNED:
            if w in p and f"「{w}」" in joined: add(i, f"禁用词「{w}」换掉")
        if "——" in narr: add(i, "旁白破折号去掉")
        if "解释式冒号" in joined and re.search(r"[\u4e00-\u9fff]{2,10}[：:](?!“)", nq): add(i, "旁白解释式冒号改掉")
        if "阿拉伯数字" in joined and re.search(r"[0-9]", p): add(i, "阿拉伯数字改汉字")
        if "英文/代码字符" in joined and re.search(r"[A-Za-z]{2,}", p): add(i, "删掉混进来的英文/乱码，补成通顺的中文")
        if "数字不在细纲里" in joined:
            for mm in re.finditer(r"([零一二三四五六七八九十百千万两]+)石", p):
                if mm.group(0) in joined: add(i, f"「{mm.group(0)}」和细纲对不上，按细纲的数改")
        if "别报人口" in joined and "“" not in p and re.search(r"(?:人口|寨丁|粮储)[^，。！？“”]{0,4}[一二三四五六七八九十百千万零两]+", p): add(i, "删掉人口/寨丁/粮储总数（本章用不着）")
        if "卢青禾" in joined and "卢青禾" in p and i > 4: add(i, "醒来后称“朗冲”，把「卢青禾」改成朗冲或他")
        for mm in re.finditer(r"同一个数「(.+?)」", joined):
            if mm.group(1) in p and sum(1 for q in ps[:i] if mm.group(1) in q) >= 1: add(i, f"「{mm.group(1)}」重复太多，换成“他们”“这些人”等指代，只在必要处保留一两次")
        if "国名最多出现一次" in joined and re.search(r"大理|交趾|占城|真腊|蒲甘|三佛齐", p): add(i, "国名改成“山外”“坝子那边”之类，全章只留一处")
        if "不是A而是B" in joined and re.search(r"不是[^，。！？\n]{1,20}[，,]?而是", narr): add(i, "“不是A而是B”句式改成直说")
        for k, pat in REDLINE.items():
            if f"红线：{k}" in joined and re.search(pat, p): add(i, f"红线（{k}）删改")
        for a in ALIAS:
            if f"别名「{a}」" in joined and a in p: add(i, f"账本数字别名「{a}」改成标准名「{ALIAS[a]}」")
    for f in fails:
        hit = False
        for q in re.findall(r"「([^」]{4,})」", f) + [x for x in re.split(r"[｜]", f.split("：", 1)[-1]) if len(x) >= 8]:
            key = q.strip("…").replace("「", "")[:12]
            if len(key) < 4: continue
            for i, p in enumerate(ps):
                if key in p: add(i, f.split("：")[0] + "：" + f[:120]); hit = True
        m = re.match(r"细纲没安排「(\S+?)」", f)
        if m:
            for i, p in enumerate(ps):
                if m.group(1) in re.sub(r"“[^”]*”", "", p): add(i, f"「{m.group(1)}」本章不在场（细纲没安排他出场），删掉他的动作和台词，或换成在场的人"); hit = True
        m = re.match(r"人物超前：(\S+) ", f)
        if m:
            for i, p in enumerate(ps):
                if m.group(1) in p: add(i, f"删掉名字「{m.group(1)}」（此人还没登场），换成无名的人或已登场人物"); hit = True
        m = re.search(r"正文写了「(.+?)」", f)
        if m:
            for i, p in enumerate(ps):
                if m.group(1) in p: add(i, f"年号「{m.group(1)}」不对，改成本章时间或删去"); hit = True
        if f.startswith("章末") or "章末" in f[:6]:
            for i in range(max(0, len(ps) - 3), len(ps)): add(i, "章末不许总结/悬念套话，停在具体动作、台词、物或人上")
            hit = True
        m = re.match(r"同一说法复读 ≥12 次：(.+)", f)
        if m:
            for g in re.findall(r"([\u4e00-\u9fff]{4})×", m.group(1)):
                idx = [i for i, p in enumerate(ps) if g in p][3:]
                for i in idx[:6]: add(i, f"「{g}」用太多次，换个说法或删"); hit = True
        if not hit and not f.startswith(GLOBAL_KEYS + ("字数",)) and not any(f.startswith(x) for x in ("叙事段", "对话段", "禁用词", "旁白破折号", "解释式冒号", "正文出现阿拉伯", "不是A而是B", "红线：", "账本数字用了别名")):
            add(-1, f)
    return out

def drop_recital(text):
    """确定性兜底：删掉叙述里报人口/寨丁/粮储总数的整句（模型修补两轮仍不改时用）。"""
    out = []
    for line in text.split("\n"):
        if line.startswith("#") or "“" in line or not re.search(r"(?:人口|寨丁|粮储)[^，。！？“”]{0,4}[一二三四五六七八九十百千万零两]+", line):
            out.append(line); continue
        keep = [x for x in (SENT.findall(line) or [line]) if not re.search(r"(?:人口|寨丁|粮储)[^，。！？“”]{0,4}[一二三四五六七八九十百千万零两]+", x)]
        out.append("".join(keep))
    return normalize("\n".join(out))

def _cuts(p):
    """段内句末位置：返回 [(位置, 深度)]，位置是切点（该字符之后）。深度 0=引号外，1=引号内。"""
    out, d = [], 0
    for i, ch in enumerate(p):
        if ch == "“": d += 1
        elif ch == "”":
            d = max(0, d - 1)
            if i > 0 and p[i - 1] in "。！？" and i + 1 < len(p): out.append((i + 1, 0))   # “……。”之后
        elif ch in "。！？" and i + 1 < len(p) and p[i + 1] not in "”！？。":
            out.append((i + 1, d))
    return out

def split_dialogue(text, maxlen=80):
    """2026-12-21 加（确定性，不改字只加换行/补引号）：对话段超过 maxlen 字就在靠中间的句末拆开——
    优先拆引号外的句末；只能拆引号里面时，前半补“”，后半补“，两段都还是完整台词。"""
    lines = text.split("\n"); out = []
    for l in lines:
        todo = [l]; done = []
        while todo:
            p = todo.pop(0)
            if p.startswith("#") or "“" not in p or len(p) <= maxlen: done.append(p); continue
            cs = [c for c in _cuts(p) if 8 <= c[0] <= len(p) - 8]
            if not cs: done.append(p); continue
            outside = [c for c in cs if c[1] == 0]
            pos, d = min(outside or cs, key=lambda c: abs(c[0] - len(p) / 2))
            a, b = p[:pos], p[pos:]
            if d > 0: a, b = a + "”", "“" + b
            todo[:0] = [a, b]
        out.append("\n\n".join(done))
    return "\n".join(out)

def raise_single(text, target=0.76):
    """单句成段比例不够时，把含引号的多句段在引号外的句末拆开（只加换行），直到达标或拆不动。"""
    for _ in range(200):
        ps = paras(text)
        if not ps or sum(1 for p in ps if len(SENT.findall(p)) <= 1) / len(ps) >= target: break
        best = None
        for p in ps:
            if "“" not in p or len(SENT.findall(p)) <= 1: continue
            cs = [c for c in _cuts(p) if c[1] == 0 and 6 <= c[0] <= len(p) - 6]
            if cs and (best is None or len(p) > len(best[0])): best = (p, min(cs, key=lambda c: abs(c[0] - len(p) / 2))[0])
        if not best: break
        p, pos = best
        text = text.replace(p, p[:pos] + "\n\n" + p[pos:], 1)
    return text


def merge_telegraph(text, short=8, limit=4):
    """2026-12-22 加（确定性，只删换行不改字）：连续 ≥limit 段都 ≤short 字（电报体）时，把其中相邻两段叙述并成一段，
    直到没有连续 limit 段短段。台词段（含引号）不并。省一次整章重写。"""
    blocks = text.split("\n\n")
    def is_short(b): b = b.strip(); return 0 < len(b) <= short and not b.startswith("#")
    changed = True
    while changed:
        changed = False; run = []
        for i, b in enumerate(blocks):
            if is_short(b): run.append(i)
            else: run = []
            if len(run) >= limit:
                for j in range(len(run) - 1):
                    a, c = run[j], run[j + 1]
                    if "“" not in blocks[a] and "“" not in blocks[c]:
                        blocks[a] = blocks[a].rstrip() + blocks[c].strip(); del blocks[c]; changed = True; break
                if changed: break
                run = run[-(limit - 1):]
    return "\n\n".join(blocks)
