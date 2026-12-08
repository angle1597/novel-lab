#!/usr/bin/env python3
"""连贯性审查问题章接入大唐待修队列（2026-12-08）。在 datang/ 下由 aggregate.py / review.py 调用，仿 orig.py。
continuity/state/queue_datang.json（continuity/check.py 每小时生成）里的章 → 写进 work/state/repair/NNN.json：
  reason 以“连贯性审查”开头（queue 消化时走完整复核），cont_sig 记本版问题单指纹，rq 归零。
review.review_one 把问题单（逐字原文+改法）放进修稿问题单。每章同一版问题单最多修 hook.MAX_TRIES 次（work/state/continuity.json 记 tries）；
修稿被采用后记 sig_done，下一小时重新审查：问题没了就出队，问题变了（指纹变）且次数没用完才再进队。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core
from core import rd, wr
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "continuity")); import hook as CH

BOOK = "datang"
STATE = f"{cfg.STATE}/continuity.json"          # 旧的整书单文件（只读兼容）
SHARD = f"{cfg.STATE}/continuity"                  # 2026-12-08 起按章分片：continuity/NNN.json，各卷 job 只写自己章的分片，不再并行改同一个文件

def state_path(n):
    return f"{SHARD}/{int(n):03d}.json"

def _st():
    st = json.loads(rd(STATE) or "{}")
    d = core.N(SHARD)
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".json"):
                try: st[str(int(f[:-5]))] = json.loads(open(os.path.join(d, f), encoding="utf-8").read())
                except Exception: pass
    return st

def note(n):
    return CH.note(BOOK, n)

def pending():
    st = _st(); out = []
    for n in CH.chapters(BOOK):
        r = st.get(str(n), {}); s = CH.sig(BOOK, n)
        if core.have(n) and r.get("sig_done") != s and not (r.get("sig") == s and int(r.get("tries", 0)) >= CH.MAX_TRIES): out.append(n)
    return out

def sync(k=None):
    """把 pending() 的章写进待修队列。返回改动过的 repair 文件路径。"""
    changed = []
    for n in pending():
        if k and core.vol_of(n) != k: continue   # 2026-12-08 各卷 job 只碰本卷的待修文件
        p = f"{cfg.STATE}/repair/{n:03d}.json"; s = CH.sig(BOOK, n)
        d = json.loads(rd(p) or "{}") or {"n": n, "reason": ""}
        if d.get("cont_sig") == s: continue
        kinds = sorted({x.get("type", "").replace("连贯性·", "") for x in CH.issues(BOOK, n)})
        old = str(d.get("reason", ""))
        old = old.split("｜原队列：", 1)[-1] if old.startswith("连贯性审查") else old
        d.update(n=n, reason=f"连贯性审查（{'、'.join(kinds)}）" + (f"｜原队列：{old}" if old else ""), cont_sig=s, rq=0, at=d.get("at") or "")
        wr(p, json.dumps(d, ensure_ascii=False) + "\n"); changed.append(p)
    return changed

def mark(n, adopted):
    """review_one 对连贯性问题章修完一次后调用。adopted：整章修稿被采用。"""
    st = _st(); r = st.get(str(n), {}); s = CH.sig(BOOK, n)
    if r.get("sig") != s: r = {"sig": s, "tries": 0}
    r["tries"] = int(r.get("tries", 0)) + 1
    if adopted: r["sig_done"] = s
    wr(state_path(n), json.dumps(r, ensure_ascii=False, indent=1) + "\n")
    return state_path(n)

if __name__ == "__main__":
    print("连贯性待修（未处理）：", pending())
