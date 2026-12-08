#!/usr/bin/env python3
"""查重（wuye 版，从 datang/work/dupcheck.py 复制改造，去掉史料对比）。
判据：连续13个汉字完全相同。
- 命令行（在 wuye/ 下）：python3 work/dupcheck.py  → 全书章内自我重复 + 跨章重合，写 work/review/查重报告.md
- 流水线内：against_others(chapter_dir, text, n) 返回问题描述（空串=通过）
外部网文没有原文库可比，防抄袭靠提示词里的原创底线；本脚本只防自我复制和章间复制。"""
import os, re, collections
K = 13
LIMIT_PAIR, LIMIT_SELF = 0.04, 0.08
def norm(t): return re.sub(r"[^\u4e00-\u9fff]", "", t)
def shingles(t): return {t[i:i+K] for i in range(0, len(t)-K+1)}
def body(t): return t.split("\n", 1)[-1]

def load(d):
    ch = {}
    for f in sorted(os.listdir(d)):
        m = re.match(r"第(\d{3})章\.md$", f)
        if m: ch[int(m[1])] = norm(body(open(os.path.join(d, f), encoding="utf-8").read()))
    return ch

def against_others(d, text, n):
    t = norm(body(text)); S = shingles(t)
    if not S: return ""
    out = []
    h = len(t)//2; a, b = shingles(t[:h]), shingles(t[h:])
    r = len(a & b)/max(1, len(b))
    if r > LIMIT_SELF: out.append(f"[FAIL] 查重：本章后半与前半重复 {r:.0%}")
    for m, u in load(d).items():
        if m == n: continue
        r = len(S & shingles(u))/max(1, len(S))
        if r > LIMIT_PAIR: out.append(f"[FAIL] 查重：与第{m}章共享长句 {r:.0%}")
    return "；".join(out)

if __name__ == "__main__":
    ch = load("novel/chapters")
    idx = collections.defaultdict(set); sh = {}
    for n, t in ch.items():
        sh[n] = shingles(t)
        for s in sh[n]: idx[s].add(n)
    out = ["# 查重报告", "", f"章节 {len(ch)} 章；判据：连续{K}个汉字完全相同。", "", "## 章内自我重复（同一章后半复制前半）"]
    for n, t in ch.items():
        h = len(t)//2; a, b = shingles(t[:h]), shingles(t[h:])
        r = len(a & b)/max(1, len(b))
        if r > LIMIT_SELF: out.append(f"- 第{n}章 {r:.0%}")
    out += ["", "## 跨章重合（两章共享长句较多）"]
    pair = collections.Counter()
    for s, ns in idx.items():
        if 1 < len(ns) < 6:
            ns = sorted(ns)
            for i in range(len(ns)):
                for j in range(i+1, len(ns)): pair[(ns[i], ns[j])] += 1
    for (a, b), c in pair.most_common(40):
        r = c/max(1, min(len(sh[a]), len(sh[b])))
        if r > LIMIT_PAIR: out.append(f"- 第{a}章 × 第{b}章 {r:.0%}")
    os.makedirs("work/review", exist_ok=True)
    open("work/review/查重报告.md", "w", encoding="utf-8").write("\n".join(out)+"\n")
    print("\n".join(out))
