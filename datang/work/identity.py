#!/usr/bin/env python3
"""主角现代身份微调：只改提到前世的段落（免费模型）。在 datang/ 下运行：python3 work/identity.py --vol K
只有模型返回能解析且处理完的章才记为完成（work/state/identity/volK.done）；JSON 用 raw_decode 解析。"""
import os, re, sys, json, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core
from core import rd, wr, log, N
KW = re.compile(r"物流|调度|历史系|上辈子|前世|论文|导师|仓库主管|公司|加班|直播|现代")
m = re.search(r"魂是[^\n]*现代人[^\n]*", rd("novel/01-设定集.md")); NEW = m.group(0) if m else ""
ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, required=True); a = ap.parse_args()
core.LOG[0] = N(f"work/logs/identity.vol{a.vol}.log")
if not NEW: log("设定集里找不到前世设定句，退出"); sys.exit(0)
dp = f"{cfg.STATE}/identity/vol{a.vol}.done"
done = set(rd(dp).split())
lo, hi = cfg.VOLS[a.vol - 1]
for n in range(lo, hi + 1):
    if str(n) in done or not core.have(n): continue
    t = rd(core.ch_path(n)); paras = t.split("\n")
    hits = [i for i, x in enumerate(paras) if KW.search(x) and i > 0]
    ok = True
    if hits:
        q = {str(i): paras[i] for i in hits}
        pr = f"""历史网文主角陆兴汉的现代前世设定：{NEW}
下面是第{n}章里提到他前世或现代事物的段落（JSON，键是段号）。和设定矛盾的就小改这一段；无关的原样返回。每段长度变化不超过30字，不加解释，对白用全角引号，不用破折号。
只输出同样键的一个 JSON 对象。\n{json.dumps(q, ensure_ascii=False)}"""
        r = core.ask_json(pr, "track", f"id{n}")
        if not isinstance(r, dict): ok = False; log(f"第{n}章 解析失败，不标完成")
        else:
            ch = 0
            for k, v in r.items():
                if str(k).isdigit() and int(k) in hits and isinstance(v, str) and v.strip() and abs(len(v) - len(paras[int(k)])) <= 60 and v != paras[int(k)] \
                   and not core.ENGLISH.search(v) and not core.META.search(v):
                    paras[int(k)] = v; ch += 1
            if ch: wr(core.ch_path(n), "\n".join(paras)); log(f"第{n}章 改{ch}段")
    if ok:
        done.add(str(n)); wr(dp, "\n".join(sorted(done, key=int)) + "\n")
    core.commit(f"datang 身份微调第{n}章", [core.ch_path(n), dp, f"work/logs/identity.vol{a.vol}.log"])
