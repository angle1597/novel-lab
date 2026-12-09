#!/usr/bin/env python3
"""引文模糊核对（2026-12-10）：免费模型抄原句常改一两个字、丢标点，逐字比对会把真引文当编造。
规则：去标点与空白后，
  - 引文整句是正文子串 → 命中；
  - 否则取引文与正文的最长公共连续子串 L：L ≥ 12 字，或 L ≥ 引文长度的 80%（引文至少 6 字）→ 命中；
  - 再补一条：最长公共处附近窗口里逐字对齐命中 ≥85%（模型插漏一两个虚字）→ 命中；
  - 都不满足 → 不在正文里。
locate() 返回 (命中?, 命中处在正文的相对位置 0–1, 最长公共长度)；位置按公共子串的结尾算。
冷读者（tools/cold_reader.py）与故事走查（tools/story_walk.py）共用。"""
import re
from difflib import SequenceMatcher

PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’「」『』（）()《》〈〉【】\[\]…—\-·,.;:?!\"'~～*#]+")
MIN_RUN, MIN_RATIO, MIN_LEN = 12, 0.8, 6

def norm(s): return PUNCT.sub("", s or "")

def body(t): return t.split("\n", 1)[1] if (t or "").startswith("#") and "\n" in t else (t or "")

def locate(quote, text, nb=None):
    q = norm(quote); b = nb if nb is not None else norm(body(text))
    if len(q) < MIN_LEN or not b: return False, None, 0
    i = b.find(q)
    if i >= 0: return True, (i + len(q)) / len(b), len(q)
    m = SequenceMatcher(None, q, b, autojunk=False).find_longest_match(0, len(q), 0, len(b))
    ok = m.size >= MIN_RUN or m.size >= MIN_RATIO * len(q)
    if not ok and m.size >= 4:
        # 模型插/漏了一两个虚字（“涌出城门”抄成“涌出了城门”）——在最长公共处附近的窗口里，按字对齐总命中 ≥85% 也算
        w0 = max(0, m.b - m.a - 4); win = b[w0: w0 + len(q) + 12]
        hit = sum(x.size for x in SequenceMatcher(None, q, win, autojunk=False).get_matching_blocks())
        ok = hit >= 0.85 * len(q)
    return ok, ((m.b + m.size) / len(b) if ok else None), m.size

def pos(quote, text):
    ok, p, _ = locate(quote, text)
    return p if ok else None

def norm_index(raw, key):
    """在原文 raw 里找规范化后等于 key 的片段，返回原文下标；找不到 -1。"""
    if not key: return -1
    idx = [i for i, c in enumerate(raw) if not PUNCT.fullmatch(c)]
    nb = "".join(raw[i] for i in idx)
    k = nb.find(key)
    return idx[k] if k >= 0 else -1

def context(quote, text, width=260):
    """引文附近的原文（前后各 width 字，用于裁决）；找不到返回空串。"""
    raw = body(text); q = norm(quote)
    if len(q) < MIN_LEN: return ""
    for k in (q[:12], q[:8], q[-8:]):
        j = norm_index(raw, k)
        if j >= 0: return raw[max(0, j - width): j + width].strip()
    return ""

if __name__ == "__main__":
    t = "#标题\n他抬手一挥，三千铁骑如潮水般涌出了城门，直扑敌营。"
    assert locate("三千铁骑如潮水般涌出城门直扑敌营", t)[0]
    assert not locate("完全不相干的一句话写在这里了", t)[0]
    print("ok", context("三千铁骑如潮水", t, 5))
