#!/usr/bin/env python3
"""把本次 hani-write 的结果写进 Actions Summary（只读文件，不改状态）。"""
import os, re, json
W = os.path.dirname(os.path.abspath(__file__))
title = json.load(open(os.path.join(W, "book.json"), encoding="utf-8"))["title"]
print(f"### 《{title}》hani-write")
b = os.path.join(W, "state", "BLOCKED.md")
if os.path.exists(b): print("#### BLOCKED\n" + open(b, encoding="utf-8").read())
p = os.path.join(W, "state", "progress.md")
if os.path.exists(p): print("\n".join(open(p, encoding="utf-8").read().splitlines()[-14:]))
lg = "/tmp/hani_write.log"
if os.path.exists(lg):
    keep = [l[:400] for l in open(lg, encoding="utf-8", errors="ignore") if re.search(r"第\d稿|入库|BLOCK|规划|Error|Traceback|失败|本次写成", l)]
    print("```\n" + "".join(keep[-40:]) + "```")
