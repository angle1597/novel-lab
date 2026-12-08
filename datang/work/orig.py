#!/usr/bin/env python3
"""原创性待修章接入大唐待修队列（2026-12-08）。在 datang/ 下由 aggregate.py / review.py 调用。
originality/state/queue_datang.json 里的章（scan.py 生成，见 originality/待修.datang.md）→ 写进 work/state/repair/NNN.json：
  reason 以“原创性审查”开头（queue 消化时走完整复核，不走“体检补规则漏网”轻修），orig_sig 记本版待修内容指纹，rq 归零。
复核/修稿提示词经 originality/prompt_hook.py 带上禁区和本章必须换写法的句子（ops.edit_full、review.review_one）。
防死循环：每章原创性修稿最多 ORIG_MAX 次（work/state/originality.json 记 tries）；修稿被采用后记 sig_done，
等下一次扫描：句子没变就不再进队，扫出新句子（指纹变了）且次数没用完才再进队。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core
from core import rd, wr, N
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "originality")); import prompt_hook as OH

BOOK = "datang"
ORIG_MAX = 2
STATE = f"{cfg.STATE}/originality.json"          # 旧的整书单文件（只读兼容）
SHARD = f"{cfg.STATE}/originality"                  # 2026-12-08 起按章分片：originality/NNN.json，各卷 job 只写自己章的分片，不再并行改同一个文件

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
    return OH.chapter_note(BOOK, n)

def pending():
    """还需要按原创性修的章：在扫描队列里、正文存在、次数没用完、这一版没处理过。"""
    st = _st(); out = []
    for n in OH.chapters(BOOK):
        r = st.get(str(n), {})
        if core.have(n) and int(r.get("tries", 0)) < ORIG_MAX and r.get("sig_done") != OH.sig(BOOK, n): out.append(n)
    return out

def sync(k=None):
    """把 pending() 的章写进待修队列。返回改动过的 repair 文件路径。"""
    changed = []
    for n in pending():
        if k and core.vol_of(n) != k: continue   # 2026-12-08 各卷 job 只碰本卷的待修文件
        p = f"{cfg.STATE}/repair/{n:03d}.json"; s = OH.sig(BOOK, n)
        d = json.loads(rd(p) or "{}") or {"n": n, "reason": ""}
        if d.get("orig_sig") == s: continue
        q = OH._queue(BOOK)["chapters"][str(n)]
        old = str(d.get("reason", ""))
        old = old.split("｜原队列：", 1)[-1] if old.startswith("原创性审查") else old
        d.update(n=n, reason=f"原创性审查（{'；'.join(q.get('why', []))[:80]}）" + (f"｜原队列：{old}" if old else ""),
                 orig_sig=s, rq=0, at=d.get("at") or ""); wr(p, json.dumps(d, ensure_ascii=False) + "\n"); changed.append(p)
    return changed

def mark(n, adopted):
    """review_one 对原创性待修章做完一次修稿后调用。adopted：整章修稿被采用。"""
    st = _st(); r = st.get(str(n), {})
    r["tries"] = int(r.get("tries", 0)) + 1
    if adopted: r["sig_done"] = OH.sig(BOOK, n)
    wr(state_path(n), json.dumps(r, ensure_ascii=False, indent=1) + "\n")
    return state_path(n)

if __name__ == "__main__":
    print("原创性待修（未处理）：", pending())
