#!/usr/bin/env python3
"""剧情梳理（免费模型）：按卷合并章摘要 → 每卷剧情梗概+问题清单 → 全书跨卷矛盾清单。输出 work/review/剧情梳理.md"""
import os,re,sys,json
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
A.LOG=A.N("work/review/plotmap.log"); os.makedirs(A.N("work/review"),exist_ok=True)
out=[f"# {A.BOOK} 剧情梳理",""]; vols=[]
for k,(lo,hi) in enumerate(A.VOLS,1):
    s=A.rd(f"novel/tracking/vol{k}/summaries.md")
    have=[n for n in range(lo,hi+1) if os.path.exists(A.N(f"novel/chapters/第{n:03d}章.md"))]
    p=f"""下面是历史网文{A.BOOK}第{k}卷（第{lo}–{hi}章）的逐章摘要和总纲片段。请用中文输出：
一、本卷剧情梗概（400字内，按时间顺序）
二、主线推进是否到位（对照总纲，缺了什么）
三、问题清单：情节重复/原地打转、前后矛盾（人名官职地点时间、谁死谁活）、人物降智、节奏拖沓、违背红线（只用古称、敌人是权臣不是民族、不屠城、不后宫、无系统、无火枪）。每条写章号和怎么改。
四、本卷结尾状态（人物在哪、官职、兵力、未收伏笔），供下一卷衔接核对。
【总纲】\n{A.rd('novel/02-总纲.md')[:4000]}
【已写章节】{len(have)}/{hi-lo+1}
【逐章摘要】\n{s[:24000]}"""
    r=A.gemini(p,f"plot_v{k}_track"); vols.append(r)
    out+=[f"## 第{k}卷（第{lo}–{hi}章，已写{len(have)}章）","",r.strip(),""]
    open(A.N("work/review/剧情梳理.md"),"w",encoding="utf-8").write("\n".join(out))
p="下面是全书八卷的梳理结果。找出跨卷矛盾与断层：每卷结尾状态与下一卷开头是否接得上、同一人物身份死活前后不一、伏笔埋了没收、全书主线是否从安市一路推进到扶桑。按严重程度列出，每条写涉及章号和修法。\n\n"+"\n\n".join(f"【第{i+1}卷】\n{v[:5000]}" for i,v in enumerate(vols))
out+=["## 跨卷矛盾与断层","",A.gemini(p,"plot_all_plan").strip()]
open(A.N("work/review/剧情梳理.md"),"w",encoding="utf-8").write("\n".join(out)+"\n")
A.log("剧情梳理完成")
