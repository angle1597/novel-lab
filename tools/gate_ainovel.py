#!/usr/bin/env python3
"""新底座门禁（2026-12-09 组装验证）：对任意一组章节 .md 跑我们的长处检查，出逐章表和汇总，便于和大唐/诡异小区同章数对比。
只读正文、不改字、不调模型。每章硬项（任一不过 = 该章不过）：
  漏引号（tools/chapfmt.quote_issues）｜“瞬间”0次｜字数 2800–4300（去空白计，同 datang/work/core.count_chars）｜
  排版（chapfmt.long_issues：relayout 后仍>120字的段≥3 或任一段>200字）｜杂符号（#、*、---、提纲、英文串）｜
  原创性（originality/scan.text_layer：竞品连续≥20字或合计≥40字、句级Dice≥0.75、本书跨章连续≥30字或合计≥250字）。
软项（只打分）：tools/deai_metrics 人味分（含章末升华/套路收束、翻案腔、句长节拍、对白汇报腔），<85 记“去味待修”。
用法：python3 tools/gate_ainovel.py <名称> <章节目录或文件...> [--first N] [--json out.json] [--md out.md]"""
import glob, json, os, re, statistics, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tools"), os.path.join(ROOT, "originality")]
import chapfmt, deai_metrics as DM
import scan as OS

JUNK = re.compile(r"^\s*(?:#{2,}|\*{2,}|-{3,}|[\*\-•]\s)|\*\*|[A-Za-z]{4,}", re.M)
TAIL = re.compile(r"他不知道的是|她不知道的是|殊不知|风暴(?:正在|即将)|命运的齿轮|才刚刚开始|暗流涌动|即将到来|一切都(?:变了|不一样)")

def num(p):
    m = re.search(r"(\d+)", os.path.basename(p)); return int(m.group(1)) if m else 0

def collect(args, first):
    fs = []
    for a in args:
        fs += sorted(glob.glob(os.path.join(a, "*.md"))) if os.path.isdir(a) else [a]
    fs = sorted(set(fs), key=num)
    return fs[:first] if first else fs

def body(t):
    return chapfmt.body_of(t.replace("\ufeff", ""))

def check(fs):
    chs = [(num(p), p, open(p, encoding="utf-8").read()) for p in fs]
    try:
        comp, refs = OS.load_refs(); pd = OS.public_domain()
        tl = OS.text_layer("ainovel", chs, refs, pd)
    except SystemExit as e:
        print(f"::error::原创性指纹缺失：{e}", file=sys.stderr); raise
    rows = []
    for n, p, t in chs:
        b = body(t); fail = []
        q = chapfmt.quote_issues(t)
        if q: fail.append("漏引号")
        sj = b.count("瞬间")
        if sj: fail.append(f"瞬间×{sj}")
        wc = len(re.sub(r"\s", "", b))
        if not 2800 <= wc <= 4300: fail.append(f"字数{wc}")
        if chapfmt.long_issues(t): fail.append("长段超限")
        jk = len(JUNK.findall(b))
        if jk: fail.append(f"杂符号×{jk}")
        o = tl.get(n, {}); orig = []
        if any(x["len"] >= OS.EXACT_SPAN_HIGH for x in o.get("exact", [])) or o.get("exact_total", 0) >= OS.EXACT_TOTAL_MID: orig.append("撞竞品")
        if any(x["dice"] >= OS.SENT_DICE_HIGH for x in o.get("sent", [])): orig.append("句似竞品")
        if any(x["len"] >= OS.SELF_SPAN_HIGH and not x["notice"] for x in o.get("self", [])) or o.get("self_total", 0) >= OS.SELF_TOTAL_MID: orig.append("跨章重复")
        fail += orig
        ps = [x for x in b.split("\n") if x.strip()]
        tail = TAIL.findall("".join(ps[-3:]))
        if tail: fail.append("套路章末")
        d = DM.analyze(t)
        rows.append({"n": n, "file": os.path.relpath(p, ROOT), "chars": wc, "deai": d["score"], "pass": not fail, "fail": fail,
                     "quote": q[:1], "orig": orig})
    return rows

def summary(name, rows):
    if not rows: return {"name": name, "chapters": 0}
    c = __import__("collections").Counter(f.split("×")[0] if "×" in f else re.sub(r"\d+", "", f) for r in rows for f in r["fail"])
    return {"name": name, "chapters": len(rows), "pass": sum(r["pass"] for r in rows),
            "pass_rate": round(sum(r["pass"] for r in rows) / len(rows), 3),
            "deai_avg": round(statistics.mean(r["deai"] for r in rows), 1),
            "deai_lt85": sum(r["deai"] < 85 for r in rows),
            "chars_avg": round(statistics.mean(r["chars"] for r in rows)), "fails": dict(c.most_common())}

def md(s, rows):
    L = [f"## {s['name']}（{s['chapters']}章）", "",
         f"- 硬项通过 {s.get('pass',0)}/{s['chapters']}（{s.get('pass_rate',0)*100:.0f}%）；人味分均值 {s.get('deai_avg','-')}，<85 的 {s.get('deai_lt85','-')} 章；章均字数 {s.get('chars_avg','-')}",
         f"- 不过原因：{'、'.join(f'{k}{v}章' for k, v in s.get('fails', {}).items()) or '无'}", "",
         "| 章 | 字数 | 人味分 | 结果 |", "|---|---|---|---|"]
    L += [f"| {r['n']} | {r['chars']} | {r['deai']} | {'过' if r['pass'] else '、'.join(r['fail'])} |" for r in rows]
    return "\n".join(L) + "\n"

if __name__ == "__main__":
    a = sys.argv[1:]
    def opt(k):
        if k in a:
            i = a.index(k); v = a[i + 1]; del a[i:i + 2]; return v
    first = int(opt("--first") or 0); jo = opt("--json"); mo = opt("--md")
    name, paths = a[0], a[1:]
    fs = collect(paths, first)
    if not fs: sys.exit(f"::error::{name}：没有找到章节文件 {paths}")
    rows = check(fs); s = summary(name, rows)
    print(json.dumps(s, ensure_ascii=False))
    if jo: json.dump({"summary": s, "rows": rows}, open(jo, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if mo: open(mo, "w", encoding="utf-8").write(md(s, rows))
