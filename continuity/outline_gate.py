#!/usr/bin/env python3
"""细纲前置闸门（2026-12-09 Hark，参照 dsh-novel-forge 的 approve gate、jarvis-write 的时序圣经）：
从连贯性台账取“正文里已确认的死亡/抹除”，扫描该章之后的细纲，凡已死之人仍在细纲中出场说话/行动的，列出冲突。
写正文前先修细纲，问题在规划层解决，不在正文层反复修。用法：python3 continuity/outline_gate.py wuye|datang [--strict]
--strict：有冲突则退出码 1（供写作工作流在写章前调用）。"""
import json, re, sys, glob, os
book = sys.argv[1]; strict = "--strict" in sys.argv
st = json.load(open(f"continuity/state_{book}.json", encoding="utf-8"))
dead = {}
# 泛称不算具体人物（死士、斥候、工匠、首领、黑影……）
GENERIC = r"(死士|斥候|工匠|小吏|士兵|兵卒|民夫|府兵|首领|黑影|影子|怪物|住户|业主|保安|刺客|使者|亲兵|守卫|喽啰|残魂|敌将|^某)"
for ch, rec in st.get("chapters", {}).items():
    for d in (rec.get("ext") or {}).get("deaths", []):
        nm = d.get("name", "").strip()
        if not nm or len(nm) < 2 or re.search(GENERIC, nm): continue
        if (nm not in dead or int(ch) < dead[nm][0]): dead[nm] = (int(ch), d.get("how", ""))
mention = re.compile(r"^###\s*第\s*(\d+)\s*章")
hits = []
for f in sorted(glob.glob(f"{book}/novel/outline/vol*.md")):
    if "skeleton" in f or "review_queue" in f: continue
    cur = None
    for line in open(f, encoding="utf-8"):
        m = mention.match(line)
        if m: cur = int(m.group(1)); continue
        if cur is None: continue
        for nm, (dc, how) in dead.items():
            if cur > dc and nm in line and not re.search(r"(回忆|遗物|遗照|墓|悼|生前|死去的|已故|亡魂|鬼魂|残影)", line):
                hits.append((nm, dc, how, cur, os.path.basename(f), line.strip()[:80]))
seen = set(); out = [f"# 细纲前置闸门 {book}", f"台账确认死亡 {len(dead)} 人；细纲冲突 {len({(h[0],h[3]) for h in hits})} 处", ""]
for h in hits:
    if (h[0], h[3]) in seen: continue
    seen.add((h[0], h[3])); out.append(f"- {h[0]}：第{h[1]}章已死（{h[2]}），细纲第{h[3]}章仍出场｜{h[4]}｜{h[5]}")
open(f"continuity/outline_gate_{book}.md", "w", encoding="utf-8").write("\n".join(out) + "\n")
print("\n".join(out[:40]))
sys.exit(1 if strict and hits else 0)
