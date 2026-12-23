#!/usr/bin/env python3
"""hani 设定读取（资料包 hani/novel/ 为唯一来源）：细纲、账本、生死表、人物登场表、时间、城与地。纯确定性。"""
import os, re, json, glob

W = os.path.dirname(os.path.abspath(__file__))
H = os.path.dirname(W)
NOVEL = os.path.join(H, "novel")
CH = os.path.join(H, "chapters")
STATE = os.path.join(W, "state")
TRACK = os.path.join(NOVEL, "tracking")
OUTL = os.path.join(NOVEL, "outlines")
BOOK = json.load(open(os.path.join(W, "book.json"), encoding="utf-8"))
TITLE = BOOK["title"]          # 书名唯一来源：hani/work/book.json 的 title
HERO = BOOK.get("hero", "朗冲")
STD = ["人口", "户", "山地步卒", "弩手", "骑兵", "象兵", "水军", "寨丁", "粮储", "银", "铁", "盐", "马", "象", "其中战象", "船", "其中海船", "火药"]
ARMY = ["山地步卒", "弩手", "骑兵", "象兵", "水军"]

def read(name):
    return open(os.path.join(NOVEL, name), encoding="utf-8").read()

def ledger_book():
    return json.load(open(os.path.join(NOVEL, "05-账本.json"), encoding="utf-8"))

def section(md, head_prefix, level=2):
    """取 markdown 中以 head_prefix 开头的标题段（到同级或更高级标题为止）。"""
    lines = md.splitlines(); out = []; on = False
    for l in lines:
        m = re.match(r"^(#+)\s*(.*)", l)
        if m:
            if on and len(m.group(1)) <= level: break
            if not on and len(m.group(1)) == level and m.group(2).startswith(head_prefix): on = True
        if on: out.append(l)
    return "\n".join(out)

# ---------- 数字 ----------
CN = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
UNIT = {"十": 10, "百": 100, "千": 1000}
def cn2int(s):
    s = s.strip()
    if re.fullmatch(r"\d+", s): return int(s)
    total = 0; sec = 0; num = 0
    for c in s:
        if c in CN: num = CN[c]
        elif c in UNIT:
            sec += (num or 1) * UNIT[c]; num = 0
        elif c == "万":
            total += (sec + num) * 10000; sec = 0; num = 0
        else: return None
    return total + sec + num

# ---------- 时间 ----------
ERAS = [("庆历", 1041), ("皇祐", 1049), ("至和", 1054), ("嘉祐", 1056), ("治平", 1064), ("熙宁", 1068)]
MON = {"正": 1, "腊": 12, "冬": 11}
def parse_time(s):
    """'庆历三年九月' -> (1043, 9)；只有月 -> (None, 9)；解析不了 -> None"""
    if not s: return None
    m = re.search(r"(庆历|皇祐|至和|嘉祐|治平|熙宁)([元一二三四五六七八九十]+)年", s)
    y = None
    if m:
        base = dict(ERAS)[m.group(1)]; n = 1 if m.group(2) == "元" else cn2int(m.group(2)); y = base + n - 1
    mm = re.search(r"([正腊冬]|十[一二]?|[一二三四五六七八九])月", s)
    mo = None
    if mm:
        t = mm.group(1); mo = MON.get(t) or cn2int(t)
    if y is None and mo is None: return None
    return (y, mo)

def fmt_time(t):
    y, mo = t
    era = [e for e in ERAS if e[1] <= y][-1]
    n = y - era[1] + 1
    nums = "元二三四五六七八九十"
    yn = "元" if n == 1 else (nums[n - 1] if n <= 10 else "十" + nums[n - 11])
    mn = {1: "正", 11: "十一", 12: "腊"}.get(mo) or "一二三四五六七八九十"[mo - 1]
    return f"{era[0]}{yn}年{mn}月"

# ---------- 细纲 ----------
def outlines():
    """{章号: dict(title, time, events, cast, numbers, hook, raw, detail=True/False)}；generated 覆盖 08 简纲。"""
    out = {}
    md = read("08-细纲-卷一.md")
    for m in re.finditer(r"^## 第 (\d+) 章 (.+?)\n(.*?)(?=^## |\Z)", md, re.S | re.M):
        n, title, body = int(m.group(1)), m.group(2).strip(), m.group(3)
        f = dict(re.findall(r"^- (时间|事件|出场|不在场|物件|不写|已写过（不要再写）|数字|钩子)：(.*)$", body, re.M))
        out[n] = {"title": title, "time": f.get("时间", ""), "events": f.get("事件", ""), "cast": f.get("出场", ""),
                  "numbers": f.get("数字", ""), "hook": f.get("钩子", ""), "absent": f.get("不在场", ""), "props": f.get("物件", ""), "nowrite": f.get("不写", ""), "done": f.get("已写过（不要再写）", ""), "detail": True, "src": "08"}
    sj = section(md, "第 31–42 章 简纲")
    for row in re.findall(r"^\|\s*(\d+)\s*\|(.+)\|\s*$", sj, re.M):
        n = int(row[0]); cells = [c.strip() for c in row[1].split("|")]
        if n not in out and len(cells) >= 4:
            out[n] = {"title": cells[0], "time": cells[1], "events": cells[2], "cast": "", "numbers": cells[3], "hook": "", "detail": False, "src": "08简纲"}
    for p in sorted(glob.glob(os.path.join(OUTL, "第*章.json"))):
        d = json.load(open(p, encoding="utf-8")); n = int(d["章"])
        out[n] = {"title": d["标题"], "time": d["时间"], "events": d["事件"], "cast": "、".join(d.get("出场", [])),
                  "numbers": d.get("数字说明", ""), "hook": d.get("钩子", ""), "ledger_after": d.get("账本"), "detail": True, "src": "planner"}
    return out

# 细纲里的写作备注（元信息），进提示前剥掉；gates.META 拦正文里出现的同类词（2026-12-22：第8章“怪异预算，永不回收。”漏进正文）
META_WORDS = r"怪异预算|永不回收|读者体验|爽点|打断点|卷[一二三四五六七八]节点|配角议题|配角自主|反直觉选择|延迟伏笔|写前卡|伏笔|回收|不入账|入账|账本|流水备注|章末钩子|细纲|闲笔"

def strip_meta(s):
    s = str(s or "")
    s = re.sub(r"[（(][^（）()]*?(?:" + META_WORDS + r")[^（）()]*?[）)]", "", s)   # 含备注词的括注整段删
    s = re.sub(r"闲笔[：:]", "", s)
    return re.sub(r"\s+(?=[。；，])", "", s).strip()

def outline_text(o, n):
    if not o: return "（无）"
    return (f"第{n}章 {o['title']}\n时间：{strip_meta(o['time'])}\n事件：{strip_meta(o['events'])}\n出场：{strip_meta(o['cast'])}\n"
            f"数字：{strip_meta(o['numbers'])}\n章末钩子：{strip_meta(o['hook'])}"
            + (f"\n不在场（这些人本章人不在现场，只能在台词里被提到，不许有动作和台词）：{o['absent']}" if o.get('absent') else "")
            + (f"\n物件（位置和归属照此写）：{o['props']}" if o.get('props') else "")
            + (f"\n前几章已写过、本章不要再写：{o['done']}" if o.get('done') else "")
            + (f"\n不写（这些是后面章节的事，本章写到钩子就停，一个字都不写）：{o['nowrite'].replace('｜', '、')}" if o.get('nowrite') else ""))

# ---------- 账本 ----------
def blank_state(book):
    s = book["起点"]
    st = {k: s.get(k, 0) for k in STD if k not in ARMY}
    for k in ARMY: st[k] = s["兵力"][k]
    st["户"] = s.get("户", 62)
    return st

def node_state(n, book=None):
    """05 中第 n 章的卷一关键节点或卷末值（扁平 dict），没有则 None。"""
    book = book or ledger_book()
    for node in book.get("卷一关键节点", []) + book.get("卷末", []):
        if int(node["章"]) == n:
            st = {k: node[k] for k in STD if k in node and k not in ARMY}
            for k in ARMY: st[k] = node["兵力"][k]
            return st
    return None

def outline_numbers(o):
    """细纲“数字”行里 标准名 a→b / 标准名 N 的写法，取结果值。"""
    got = {}
    if not o: return got
    txt = o.get("numbers", "")
    for k in sorted(STD, key=len, reverse=True):
        for m in re.finditer(re.escape(k) + r"\s*(\d+)(?:\s*→\s*(\d+))?", txt):
            pre = txt[max(0, m.start() - 2):m.start()]
            if k in ("象", "马", "船", "户") and re.search(r"[战海驮]$", pre): continue
            if k == "象" and txt[m.start() - 1:m.start()] in ("战",): continue
            got.setdefault(k, int(m.group(2) or m.group(1)))
    return got

def expected_after(n, cur, o, book=None):
    """第 n 章写完后账本应为何值：节点值 > 细纲给的 ledger_after（规划器）> 细纲数字行解析 > 不变。"""
    node = node_state(n, book)
    exp = dict(cur)
    if o and o.get("ledger_after"): exp.update({k: v for k, v in o["ledger_after"].items() if k in STD})
    exp.update(outline_numbers(o))
    if node: exp.update(node)
    return exp

# ---------- 人物 ----------
def people(book=None):
    """{名字: dict(appear=首次登场章, mention_from=可被提及章, death=死亡章)}；05 生死表 + 02 各人物表。"""
    book = book or ledger_book(); P = {}
    md = read("02-人物.md")
    for tbl in re.split(r"\n(?=\|[^\n]*名字)", md)[1:]:
        lines = [l for l in tbl.splitlines() if l.startswith("|")]
        if len(lines) < 3: continue
        head = [c.strip() for c in lines[0].strip("|").split("|")]
        try: ni = head.index("名字")
        except ValueError: continue
        ai = next((i for i, h in enumerate(head) if h.startswith("出场")), None)
        for l in lines[2:]:
            cells = [c.strip() for c in l.strip("|").split("|")]
            if len(cells) <= ni: continue
            raw = re.sub(r"[（(].*$", "", cells[ni].replace("**", "")).strip()
            a = cells[ai] if ai is not None and ai < len(cells) else ""
            for name in re.split(r"[\s、／/]+", raw):
                if not name or len(name) < 2: continue
                d = {"appear": None, "mention_from": None, "death": None}
                if "回忆" in a: d["mention_from"] = 0; d["appear"] = 99999
                if "已故" in l and ("书前" in l or "回忆" in a): d["death"] = 0   # 书前已故（如嘎普）：只能回忆
                m = re.search(r"\d+", a)
                if m: d["appear"] = int(m.group(0))
                m2 = re.search(r"第\s*(\d+)\s*章起被提及", a)
                if m2: d["mention_from"] = int(m2.group(1))
                P.setdefault(name, d)
    for r in book.get("人物生死表", []):
        name = r["人物"]; d = P.setdefault(name, {"appear": None, "mention_from": None, "death": None})
        if r.get("出场章") is not None: d["appear"] = int(r["出场章"])
        if r.get("死亡章") is not None or d.get("death") is None: d["death"] = r.get("死亡章")
    # 黑索：第 1 章起被提及（02 写明）
    if "黑索" in P and P["黑索"].get("mention_from") is None: P["黑索"]["mention_from"] = 1
    return P

# ---------- 城与地 ----------
def places():
    md = section(read("03-总纲.md"), "六、")
    out = {}
    for row in re.findall(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(\d+)", md, re.M):
        out[row[0]] = {"how": row[1], "ch": int(row[2])}
    return out

def chapter_path(n):
    return os.path.join(CH, f"第{n:03d}章.md")

def ledger_current():
    p = os.path.join(STATE, "ledger_current.json")
    if os.path.exists(p): return json.load(open(p, encoding="utf-8"))
    book = ledger_book()
    return {"章": 0, "纪年": book["起点"]["纪年"].split("（")[0], "账本": blank_state(book), "已得之地": [], "已死": []}

def save_json(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    o = outlines(); print(len(o), sorted(o)[:3], sorted(o)[-3:])
    print(outline_text(o[1], 1)); print(parse_time(o[1]["time"]), parse_time("同月"), fmt_time((1043, 9)))
    P = people(); print({k: v for k, v in list(P.items())[:40]})
    print(places()); print(ledger_current())
    for n in (1, 4, 20, 26, 29, 31, 34, 40):
        print(n, outline_numbers(o.get(n)), node_state(n))
