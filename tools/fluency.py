#!/usr/bin/env python3
"""通顺度检查（2026-12-08，“关键通顺是第一位的”）。只报警、不改字；问题进修稿队列，不当收稿硬门槛。
两层：
1 规则（不花额度，每章都跑）：章末截断、半句断段、乱码/替换符/模型残留、叠字（的的、了了…）、引号和括号不配对、
  超长无句读的叙述句、主角名残缺（“沈把手机…”“陆兴说”）、同一段里一句话说两遍。
2 免费模型抽查（--llm，可选，按 chinese-grammar-proofreader（orange4664，MIT）的病句分类）：随机抽 2 段约 600 字，
  只报“明确病句”（成分残缺、搭配不当、语序不当、句式杂糅、指代不明、前后句接不上、不合逻辑），
  每条必须逐字照抄原句，脚本校验原句确实在正文里才算（防止模型编造）。
  continuity/check.py 每章已有 3 段通顺抽查，读它的缓存（continuity/state_<书>.json）一并计数，不重复花额度。
用法：python3 tools/fluency.py <书 datang|wuye> <章节.md> [...] [--llm] [--json]"""
import json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
QUOTE = re.compile(r"“[^”\n]*”")
NAMES = {"datang": [("陆兴汉", "陆兴", "汉"), ("裴蘅", "裴", "蘅"), ("薛仁贵", "薛仁", "贵")],
         "wuye": [("沈一", "沈", "一")]}
VERB = "把说看站走伸抬低没也又就才还已将被让对冲从在把盯摸拿掏想听点皱咬握推拉转回"

def body_of(text):
    t = text.replace("\ufeff", "")
    return t.split("\n", 1)[1] if t.lstrip().startswith("#") and "\n" in t else t

def paras(text):
    return [p.strip() for p in body_of(text).split("\n") if p.strip()]

def rules(text, book=""):
    ps = paras(text); out = []
    def add(kind, quote, why): out.append({"kind": kind, "quote": quote[:80], "why": why})
    if ps:
        last = ps[-1]
        if not re.search(r"[。！？!?…”」』）)】~—\.\"]$", last): add("章末截断", last[-40:], "最后一段没有句末标点，像是生成被截断")
    for p in ps:
        if re.search(r"[，、,]$", p): add("半句断段", p[-40:], "段落停在逗号/顿号上，句子没说完")
        if re.search(r"\ufffd|锟斤拷|�|Ã|Â|ï¼|\\n|\\u[0-9a-f]{4}|</?\w+>|\{\{|\}\}|\[\[|\]\]", p): add("乱码残留", p[:60], "有乱码、转义符或模型残留标记")
        nar = QUOTE.sub("", p)
        for m in list(re.finditer(r"的的|(?<!不)了了(?!之)|是是|他他|她她", nar)) + list(re.finditer(r"[，。！？]{2,}|。，|，。", p)):
            if re.fullmatch(r"[！？]+", m.group(0)): continue
            src = nar if m.re.pattern.startswith("的的") else p
            add("叠字", src[max(0, m.start() - 12): m.end() + 12], f"“{m.group(0)}”重复")
        if p.count("（") != p.count("）") or p.count("《") != p.count("》"): add("括号不配对", p[:60], "括号或书名号不成对")
        for s in re.split(r"[。！？!?…]", nar):
            if len(re.findall(r"[\u4e00-\u9fff]", s)) > 110 and s.count("，") < 3: add("超长句", s[:60], "一句一百多字、几乎没有停顿，读不顺")
        ss = [re.sub(r"\W", "", s) for s in re.split(r"[。！？]", p)]
        seen = set()
        for s in ss:
            if len(s) >= 10 and s in seen: add("同段重复", s[:40], "同一段里同一句出现两次")
            seen.add(s)
    # 引号跨段状态：长台词分段时每段开头可以重开“，但不能出现没有前引号的后引号，全章结束时不能还开着
    open_ = False
    for p in ps:
        for ch in p:
            if ch == "“": open_ = True
            elif ch == "”":
                if not open_: add("引号不配对", p[:60], "出现了没有前引号的后引号”"); break
                open_ = False
        if open_ and not re.search(r"[。！？…，]$", p): add("引号不配对", p[-40:], "前引号开着，段落却停在半句上")
    if open_: add("引号不配对", ps[-1][-40:] if ps else "", "全章结束时引号还没关上")
    for full, pre, tail in NAMES.get(book, []):
        nar_all = "\n".join(QUOTE.sub("", p) for p in ps)
        if len(pre) == 1:
            ms = re.findall(rf"(?:^|[，。！？\n“”])({pre})(?!{tail})([{VERB}])", nar_all)
            for m in ms[:3]: add("人名残缺", m[0] + m[1], f"“{full}”只剩“{pre}”")
        else:
            for m in re.finditer(rf"{pre}(?!{tail})", nar_all):
                add("人名残缺", nar_all[m.start(): m.end() + 6], f"“{full}”写成“{pre}”")
    return out

SEVERE = ("章末截断", "半句断段", "乱码残留", "人名残缺", "引号不配对", "叠字")

def cont_cache(book, n):
    """continuity 已做的通顺抽查（同一正文指纹才算）。"""
    try:
        st = json.load(open(os.path.join(REPO, "continuity", f"state_{book}.json"), encoding="utf-8"))
        e = st.get("chapters", {}).get(str(n)) or {}
        return [{"kind": "模型抽查·" + x.get("kind", ""), "quote": x.get("quote", "")[:80], "why": x.get("why", "")}
                for x in (e.get("fluency") or {}).get("issues", [])]
    except Exception:
        return []

def _norm(s): return re.sub(r"[\s“”「」，。！？、：；,.!?…—]", "", s)

def llm_check(text, n, book, k=2, size=600, seed=None):
    """免费模型抽查 k 段。返回已校验的问题列表；模型不可用时抛异常（失败显性）。"""
    sys.path.insert(0, os.path.join(REPO, "datang", "work")); import llm   # 共用免费模型层（只用免费模型）
    b = "\n".join(paras(text)); rnd = random.Random(seed if seed is not None else n)
    picks = []
    for _ in range(k):
        st = rnd.randint(0, max(0, len(b) - size)); seg = b[st: st + size]
        seg = seg[seg.find("\n") + 1:] if "\n" in seg[:120] else seg
        picks.append(seg)
    p = f"""你是中文语文审校，只查病句，不做润色、不评文风。下面是一部网络小说的{k}段原文。
逐句通读，只指出“明确病句”：成分残缺、搭配不当、语序不当、句式杂糅、指代不明（读者分不清他/她指谁）、前后句接不上、不合逻辑（自相矛盾）、用词错误。
口语、短句、省略主语、方言味、网文常见写法都不算病句；拿不准的不报。每段最多报3条。
只输出一个 JSON：{{"issues":[{{"kind":"上面的类别之一","quote":"有问题的整句，逐字照抄原文","why":"错在哪（≤25字）","fix":"最小改法（只改错处，≤40字）"}}]}}，没有问题输出 {{"issues":[]}}。
""" + "\n".join(f"【第{i+1}段】\n{s}" for i, s in enumerate(picks))
    r = llm.generate(p, role="track", json_mode=True, tag=f"flu_{book}_{n}")
    m = re.search(r"\{.*\}", r.get("text") or "", re.S)
    try: o = json.loads(m.group(0)) if m else {}
    except Exception: o = {}
    out = []; whole = _norm(b)
    for x in (o.get("issues") or []):
        q = str(x.get("quote", ""))
        if len(_norm(q)) >= 6 and _norm(q) in whole:
            out.append({"kind": "模型抽查·" + str(x.get("kind", "")), "quote": q[:80], "why": str(x.get("why", ""))[:40], "fix": str(x.get("fix", ""))[:60]})
    return out, r.get("model", "")

def check(text, n, book, use_llm=False):
    R = rules(text, book); C = cont_cache(book, n); L = []; model = ""
    if use_llm: L, model = llm_check(text, n, book)
    return {"rules": R, "severe": [x for x in R if x["kind"] in SEVERE], "cont": C, "llm": L, "llm_model": model,
            "count": len(R) + len(L)}

def brief(res, limit=900):
    L = [f"【{x['kind']}】“{x['quote']}”：{x['why']}" + (f"（改法：{x['fix']}）" if x.get("fix") else "") for x in res["rules"] + res["llm"]]
    return "\n".join(L)[:limit]

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]; book, fs = a[0], a[1:]
    for f in fs:
        n = int(re.search(r"(\d{3})", os.path.basename(f)).group(1))
        r = check(open(f, encoding="utf-8").read(), n, book, "--llm" in sys.argv)
        if "--json" in sys.argv: print(json.dumps({"file": f, **r}, ensure_ascii=False)); continue
        print(f"== {f} 规则问题{len(r['rules'])}（严重{len(r['severe'])}）模型抽查{len(r['llm'])} continuity缓存{len(r['cont'])}")
        print(brief(r))
