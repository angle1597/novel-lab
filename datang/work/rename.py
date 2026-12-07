#!/usr/bin/env python3
"""全书改名（2026-12-07 用户定）。对 novel/ 下所有 md 替换，长串先换。"""
import os,re
PAIRS=[("阿史那咄苾","阿史那莫贺"),("咄苾","莫贺"),("咄子","莫贺"),
 ("崔九郎","崔砚"),("裴采薇","裴蘅"),("采薇姑娘","裴姑娘"),("采薇","阿蘅"),
 ("温沙门","温简"),("陸定远","陆兴汉"),("陆定远","陆兴汉")]
SETTING_OLD=re.compile(r"魂是二十七岁的现代人：[^\n]*")
SETTING_NEW=("魂是二十七岁的现代人：历史系研究生，毕业论文《贞观十九年辽东班师的粮运症结》被导师当着全组的面撕了，"
 "一气之下退学，去冷链物流公司做夜班调度，最会算仓库和车队。穿越那晚，他在仓库里开直播讲“唐太宗为什么打不下安市城”，"
 "被弹幕骂成民科，下播去盘点，一排货架砸下来，人就没了。所以他看战争先看粮道和车，也憋着一口气：那篇被撕掉的论文，他要拿安市城来证明。")
n=0
for r,_,fs in os.walk("novel"):
    for f in fs:
        if not f.endswith(".md"): continue
        p=os.path.join(r,f); t=open(p,encoding="utf-8").read(); o=t
        for a,b in PAIRS: t=t.replace(a,b)
        t=re.sub(r"定远(?![号将])","兴汉",t)
        if f=="01-设定集.md": t=SETTING_OLD.sub(SETTING_NEW,t,count=1)
        if t!=o: open(p,"w",encoding="utf-8").write(t); n+=1
print("改动文件",n)
