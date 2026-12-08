#!/usr/bin/env python3
"""细纲原创性修订（2026-12-08）：originality/outline_targets.json 里登记的细纲撞车说法，交免费模型改写所在那一行。
Hark 不手写替换内容；模型只输出改写后的那一行，脚本校验通过才替换：
  - 行首字段（“- 核心事件：”“④活跃伏笔：”这类前缀）不变；登记的撞车词和 avoid 词都不再出现；
  - 不新引入任何竞品人名/独有设定（competitors.json）；长度在原行 70%–150%；不跨行、无说明文字。
每条最多试 TRIES 次；成功记进 originality/state/outline_fix.json（幂等，之后跳过），失败也记原因。
有任何一条本次失败 → 退出码 1（失败显性）。只改细纲，不碰正文。
用法（仓库根目录）：python3 originality/outline_fix.py --book datang|wuye [--minutes 20]
两书的模型调用层同名（work/llm.py），所以按书分进程跑。"""
import argparse, json, os, re, sys, time, datetime

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
STATE = os.path.join(HERE, "state", "outline_fix.json")
TRIES = 3

def now():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")

def summary(md):
    p = os.getenv("GITHUB_STEP_SUMMARY")
    if p: open(p, "a", encoding="utf-8").write(md + "\n")
    print(md, flush=True)

def comp_words(book):
    comp = json.load(open(os.path.join(HERE, "competitors.json"), encoding="utf-8"))
    out = set()
    for it in comp.get(book, []):
        out.update(it.get("names", [])); out.update(it.get("terms_hard", []))
    return out

def prefix_of(line):
    m = re.match(r"^\s*(?:[-*]\s*)?[^：:]{1,12}[：:]", line)
    return m.group(0) if m else ""

def check(old, new, t, words):
    errs = []
    if "\n" in new.strip(): errs.append("输出了多行")
    pf = prefix_of(old)
    if pf and not new.startswith(pf): errs.append(f"行首字段变了（应以“{pf}”开头）")
    for w in [t["word"]] + t.get("avoid", []):
        if w in new: errs.append(f"仍含“{w}”")
    bad = [w for w in words if w in new and w not in old]
    if bad: errs.append("新引入竞品词：" + "、".join(bad))
    if not (0.7 * len(old) <= len(new) <= 1.5 * len(old)): errs.append(f"长度{len(new)}，原行{len(old)}")
    if re.search(r"改写|修改后|说明|以下|```", new[:20]): errs.append("带了说明文字")
    return errs

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--book", required=True, choices=["datang", "wuye"]); ap.add_argument("--minutes", type=int, default=20)
    a = ap.parse_args()
    deadline = time.time() + a.minutes * 60
    os.environ["DATANG_DEADLINE"] = os.environ["WUYE_DEADLINE"] = str(int(deadline))
    sys.path.insert(0, os.path.join(ROOT, a.book, "work")); import llm
    targets = [t for t in json.load(open(os.path.join(HERE, "outline_targets.json"), encoding="utf-8")) if t["book"] == a.book]
    st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
    words = comp_words(a.book); failed = []
    for t in targets:
        if st.get(t["id"], {}).get("ok"): continue
        path = os.path.join(ROOT, t["file"]); text = open(path, encoding="utf-8").read()
        lines = text.split("\n"); idx = [i for i, x in enumerate(lines) if t["word"] in x]
        if not idx:
            st[t["id"]] = {"ok": True, "at": now(), "note": "细纲里已没有该词（已被别的流程改掉）"}; continue
        why_all = []
        for i in idx:
            old = lines[i]; ctx = "\n".join(lines[max(0, i - 3): i + 4])[:3000]; why = ""; new = None
            for k in range(TRIES):
                p = f"""你是网文细纲修订编辑。下面细纲里有一行用了与竞品撞车的说法“{t['word']}”，要改掉。
【要求】{t['ask']}
只改这一行里与撞车说法有关的部分，其余文字尽量原样保留；行首的字段名（如“{prefix_of(old) or '原样'}”）不变；改完仍是一行。
只输出改写后的这一行本身，不要引号、不要任何说明。
【上下文（供参考，不要输出）】
{ctx}
【要改的这一行】
{old}""" + (f"\n【上次输出不合格：{why}。改掉再输出。】" if why else "")
                try:
                    r = llm.generate(p, role="plan", deadline=deadline, tag=f"ofix_{t['id']}_{k}")
                    cand = re.sub(r"```\w*", "", r["text"] or "").strip().strip("“”\"")
                    cand = next((x for x in cand.split("\n") if x.strip()), "").rstrip()
                except Exception as e:
                    why = f"模型调用失败 {type(e).__name__}: {str(e)[:120]}"; continue
                errs = check(old, cand, t, words)
                if errs: why = "；".join(errs); continue
                new = cand; break
            if new is None: why_all.append(f"第{i+1}行：{why}"); continue
            lines[i] = new
        if why_all:
            st[t["id"]] = {"ok": False, "at": now(), "why": why_all}; failed.append(t["id"])
            summary(f"- 细纲原创性修订失败：{t['file']}「{t['word']}」：{'；'.join(why_all)[:300]}")
            continue
        open(path, "w", encoding="utf-8").write("\n".join(lines))
        st[t["id"]] = {"ok": True, "at": now()}
        summary(f"- 细纲原创性修订：{t['file']}「{t['word']}」已由模型改写")
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if failed: sys.exit(f"细纲原创性修订有 {len(failed)} 条失败：{failed}")

if __name__ == "__main__":
    main()
