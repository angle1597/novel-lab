#!/usr/bin/env python3
"""主角现代身份微调：只改提到前世的段落（免费模型）。python3 work/identity.py --vol K"""
import os,re,sys,json,argparse,subprocess
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
KW=re.compile(r"物流|调度|历史系|上辈子|前世|论文|导师|仓库主管|公司|加班|直播|手机|现代")
NEW=re.search(r"魂是二十七岁的现代人：[^\n]*",A.rd("novel/01-设定集.md")).group(0)
ap=argparse.ArgumentParser(); ap.add_argument("--vol",type=int,required=True); a=ap.parse_args()
A.VOL=a.vol; A.LOG=A.N(f"work/review/identity.vol{a.vol}.log"); os.makedirs(A.N("work/review"),exist_ok=True)
done_p=A.N(f"work/review/identity.vol{a.vol}.done"); done=set(open(done_p).read().split()) if os.path.exists(done_p) else set()
lo,hi=A.VOLS[a.vol-1]
for n in range(lo,hi+1):
    p=A.N(f"novel/chapters/第{n:03d}章.md")
    if str(n) in done or not os.path.exists(p): continue
    t=open(p,encoding="utf-8").read(); paras=t.split("\n")
    hits=[i for i,x in enumerate(paras) if KW.search(x) and i>0]
    if hits:
        q={str(i):paras[i] for i in hits}
        pr=f"""历史网文主角陆兴汉的现代前世设定改成了：{NEW}
下面是第{n}章里提到他前世或现代事物的段落（JSON，键是段号）。逐段检查：如果和新设定矛盾或可以自然带出新设定里的细节（被撕的论文、夜班调度、直播被骂民科、货架砸死），就小改这一段；与前世无关的段落原样返回。每段长度变化不超过30字，不要加解释，口吻和原文一致，对白用全角引号，不用破折号。
只输出同样键的 JSON。\n{json.dumps(q,ensure_ascii=False)}"""
        out=A.gemini(pr,f"id{n}_track"); m=re.search(r"\{.*\}",out,re.S)
        try:
            r=json.loads(m.group(0)); ch=0
            for k,v in r.items():
                i=int(k)
                if i in hits and isinstance(v,str) and v.strip() and abs(len(v)-len(paras[i]))<=60 and v!=paras[i]: paras[i]=v; ch+=1
            if ch: open(p,"w",encoding="utf-8").write("\n".join(paras)); A.log(f"第{n}章 改{ch}段")
        except Exception as e: A.log(f"第{n}章 解析失败 {e}")
    done.add(str(n)); open(done_p,"w").write("\n".join(sorted(done)))
    subprocess.run(["bash","-c",f'git add -A && git commit -qm "datang 身份微调第{n}章" ; for i in 1 2 3 4 5 6; do (git pull -q --rebase -X theirs || {{ git rebase --abort; false; }}) && git push -q && break; sleep $((RANDOM%20+5)); done || true'],cwd=A.ROOT)
