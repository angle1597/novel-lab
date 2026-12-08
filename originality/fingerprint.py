"""原创性审查的公共函数：文本归一化、13字片段哈希、句级3字片段哈希。
竞品原文不进仓库，仓库里只存这些不可读的哈希指纹。"""
import hashlib, re

N = 13            # 片段长度（字）：连续13个汉字/数字完全相同才算一次命中
HX = 10           # 13字片段哈希取 10 位十六进制（40 bit，误撞概率可忽略）
SHX = 6           # 句级3字片段哈希取 6 位
SENT_MIN = 14     # 句级比对只看归一化后 ≥14 字的句子

KEEP = re.compile(r"[\u4e00-\u9fff0-9A-Za-z]")

def norm(s):
    return "".join(KEEP.findall(s or ""))

def h(s, n):
    return hashlib.blake2b(s.encode("utf-8"), digest_size=8).hexdigest()[:n]

def windows(t, n=N):
    """归一化文本的 n 字滑窗 → [(起点, 哈希)]"""
    return [(i, h(t[i:i + n], HX)) for i in range(0, max(0, len(t) - n + 1))]

SPLIT = re.compile(r"(?<=[。！？!?…；;])|\n")

def sentences(text):
    out = []
    for s in SPLIT.split(text or ""):
        s = s.strip().strip("“”\"「」『』 ")
        if len(norm(s)) >= SENT_MIN: out.append(s)
    return out

def tri(s):
    t = norm(s)
    return {h(t[i:i + 3], SHX) for i in range(len(t) - 2)}

def build_ref(it, abstract, titles, chs):
    ng, sents = {}, []
    for ci, c in enumerate(chs, 1):
        t = norm(c["text"])
        for _, x in windows(t): ng.setdefault(x, ci)
        for si, s in enumerate(sentences(c["text"]), 1):
            sents.append([ci, si, len(norm(s)), sorted(tri(s))])
    return {"key": it["key"], "title": it["title"], "book": it.get("book"), "source": it.get("source"),
            "url": it.get("url"), "abstract": abstract, "chapter_titles": [c["title"] for c in chs] + [t for t in titles if t not in {c["title"] for c in chs}][:120],
            "chapters": len(chs), "chars": sum(len(norm(c["text"])) for c in chs),
            "ngram13": ng, "sents": sents}
