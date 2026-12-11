#!/usr/bin/env python3
"""跨章复读审计（借鉴同仓主 citiao-novel-factory/tools/repetition_audit.py，12-11 移植）。
整段重复：同一段（去空白≥20字）在章内或相邻章再次出现 → 送修（写进 待重修.txt，已有该章则不重复）。
口头禅：单个6字串出现在 >15% 章节 → 只记报告，精修阶段压。
用法：repetition_audit.py --book datang [--enqueue]"""
import argparse, collections, glob, os, re, datetime
ap = argparse.ArgumentParser(); ap.add_argument("--book", required=True); ap.add_argument("--enqueue", action="store_true")
a = ap.parse_args()
chs = []
for p in glob.glob(f"{a.book}/novel/chapters/第*章.md"):
    m = re.search(r"第(\d+)章", os.path.basename(p))
    if m: chs.append((int(m.group(1)), open(p, encoding="utf-8").read()))
chs.sort()
norm = lambda s: re.sub(r"\s+", "", s)
def paras(t): return [norm(b) for b in re.split(r"\n\s*\n", t) if len(norm(b)) >= 20 and not b.strip().startswith("#")]
dups = collections.defaultdict(list); prev = set()
for n, t in chs:
    seen = set()
    for p in paras(t):
        if p in seen: dups[n].append(("章内", p))
        elif p in prev: dups[n].append((f"与第{n-1}章", p))
        seen.add(p)
    prev = seen
df = collections.Counter()
for n, t in chs:
    s = norm(re.sub(r"[“”‘’，。！？、：；…—（）《》\"'#]", "", t)); df.update({s[i:i+6] for i in range(len(s) - 5)})
hot = [(g, c) for g, c in df.most_common(40) if c > 0.15 * len(chs)]
now = (datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
L = [f"# 复读审计 · {a.book}（{now} 北京时间，tools/repetition_audit.py）", "",
     f"- 章数 {len(chs)}；整段重复章 {len(dups)}（{sum(len(v) for v in dups.values())} 段）；口头禅（>15%章节）{len(hot)} 个", "", "## 整段重复（送修）"]
for n, v in sorted(dups.items()):
    L.append(f"- 第{n}章：" + "；".join(f"{w}“{p[:30]}…”" for w, p in v[:4]))
L += ["", "## 口头禅（精修压，不自动修）"] + [f"- “{g}” 出现在 {c} 章" for g, c in hot]
os.makedirs(f"{a.book}/continuity", exist_ok=True)
open(f"{a.book}/continuity/repetition_report.md", "w", encoding="utf-8").write("\n".join(L) + "\n")
print("\n".join(L[:4]))
if a.enqueue and dups:
    q = f"{a.book}/work/review/待重修.txt"; old = open(q, encoding="utf-8").read() if os.path.exists(q) else ""
    have = set(int(x) for x in re.findall(r"^第(\d+)章", old, re.M)); add = []
    for n, v in sorted(dups.items()):
        if n in have: continue
        add.append(f"第{n}章：整段重复：" + "；".join(f"{w}重复“{p[:40]}”" for w, p in v[:4]) + "，删重留一并理顺上下文，不得重演前章场面｜复读审计")
    if add:
        with open(q, "a", encoding="utf-8") as f: f.write(("" if old.endswith("\n") or not old else "\n") + "\n".join(add) + "\n")
    print("送修", len(add))
