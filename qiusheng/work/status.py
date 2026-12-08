#!/usr/bin/env python3
"""qiusheng 进度状态（工作流 prep/next 共用）。在仓库根或 qiusheng/ 下运行：python3 qiusheng/work/status.py [--github]
输出：upto（骨架+台账到第几章）、ovols（细纲没齐的卷）、wvols（正文没齐的卷）、chapters（已定稿章数）、write_enabled。"""
import json, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "work"))
import ledger as LG
C = json.load(open(os.path.join(ROOT, "book.json"), encoding="utf-8"))
L = LG.load(os.path.join(ROOT, "novel/facts.md"), C)
def rd(p):
    try: return open(os.path.join(ROOT, p), encoding="utf-8").read()
    except FileNotFoundError: return ""
def has_ol(k, n): return re.search(rf"^### 第 ?{n} ?章[：:]", rd(f"novel/outline/vol{k}.md"), re.M) is not None
ovols, wvols, done = [], [], 0
for k, (a, b) in enumerate(C["vols"], 1):
    if not all(has_ol(k, n) for n in range(a, b + 1)): ovols.append(k)
    got = sum(os.path.exists(os.path.join(ROOT, f"novel/chapters/第{n:03d}章.md")) for n in range(a, b + 1)); done += got
    if got < b - a + 1: wvols.append(k)
out = {"upto": L["upto"], "ovols": json.dumps(ovols), "wvols": json.dumps(wvols), "chapters": done,
       "write_enabled": int(os.path.exists(os.path.join(ROOT, "WRITE_ENABLED"))), "stop": int(os.path.exists(os.path.join(ROOT, "STOP")))}
for k, v in out.items(): print(f"{k}={v}")
