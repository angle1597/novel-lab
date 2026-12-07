#!/usr/bin/env python3
"""查重：章与章之间、章与史料之间的长句重合（13字连续片段）。输出 work/review/查重报告.md"""
import os,re,collections
K=13
def norm(t): return re.sub(r"[^\u4e00-\u9fff]","",t)
def shingles(t): return {t[i:i+K] for i in range(0,len(t)-K+1)}
ch={}
for f in sorted(os.listdir("novel/chapters")):
    m=re.match(r"第(\d{3})章\.md$",f)
    if m: ch[int(m[1])]=norm(open("novel/chapters/"+f,encoding="utf-8").read().split("\n",1)[-1])
src=""
for r,_,fs in os.walk("史料"):
    for f in fs:
        if f.endswith((".md",".txt")): src+=norm(open(os.path.join(r,f),encoding="utf-8",errors="ignore").read())
S=shingles(src)
idx=collections.defaultdict(set); sh={}
for n,t in ch.items():
    sh[n]=shingles(t)
    for s in sh[n]: idx[s].add(n)
out=["# 查重报告","",f"章节 {len(ch)} 章；判据：连续{K}个汉字完全相同。",""]
out+=["## 与史料原文重合（引用过长需改写）"]
for n in ch:
    r=len(sh[n]&S)/max(1,len(sh[n]))
    if r>0.03: out.append(f"- 第{n}章 {r:.1%}")
out+=["","## 章内自我重复（同一章后半复制前半）"]
for n,t in ch.items():
    h=len(t)//2; a,b=shingles(t[:h]),shingles(t[h:])
    r=len(a&b)/max(1,len(b))
    if r>0.08: out.append(f"- 第{n}章 {r:.0%}")
out+=["","## 跨章重合（两章共享长句较多）"]
pair=collections.Counter()
for s,ns in idx.items():
    if 1<len(ns)<6:
        ns=sorted(ns)
        for i in range(len(ns)):
            for j in range(i+1,len(ns)): pair[(ns[i],ns[j])]+=1
for (a,b),c in pair.most_common(40):
    r=c/max(1,min(len(sh[a]),len(sh[b])))
    if r>0.04: out.append(f"- 第{a}章 × 第{b}章 {r:.0%}")
os.makedirs("work/review",exist_ok=True)
open("work/review/查重报告.md","w",encoding="utf-8").write("\n".join(out)+"\n")
print("\n".join(out))
