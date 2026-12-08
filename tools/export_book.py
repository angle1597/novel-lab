#!/usr/bin/env python3
"""全书导出为番茄上传用纯文本（2026-12-08）。只读正文，不改任何章节文件。
- 2026-12-08 晚：导出前先用 tools/relayout.py 按番茄长篇手机排版重排（只在句末插换行，逐字自检不过即退出），见 research/番茄排版规范.md
- 每章第一行“第N章 标题”（去掉 Markdown “#”），空一行后是正文；段与段之间不空行（每段一行，番茄发布时自动排段距、删多余空行），章与章之间两个空行；--blank 改回段间空一行
- 去掉 Markdown 残留（#、*、```、--- 分隔行），去段首全角/半角空格缩进
- 标点统一成全角：, ? ! : ; ( ) 及中文旁的 . 转全角；半角双引号成对转“”，单引号转‘’；... → ……；数字里的小数点、时间冒号不动
- 正式导出要求 <书>/work/final/status.json 为 READY 且 1–320 章齐全；--draft 只供试跑（文件名带“（未终审）”）
输出 <书>/work/final/<书名>.txt（--out 可另指目录）。
用法：python3 tools/export_book.py --book datang|wuye [--draft] [--range 1-40] [--out DIR] [--blank] [--no-relayout]"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import chapfmt, relayout
TITLES = {"datang": "大唐：陛下别撤军，臣能打到扶桑", "wuye": "诡异小区升级版"}
LAST = 320
BAD = []
CJK = r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef“”‘’…]"

def fullwidth(s):
    s = re.sub(r"\.{3,}|。{3,}", "……", s)
    # 半角双引号成对 → “”
    out, open_ = [], True
    for ch in s:
        if ch == '"': out.append("“" if open_ else "”"); open_ = not open_
        else: out.append(ch)
    s = "".join(out)
    s = re.sub(r"'([^'\n]{1,40})'", r"‘\1’", s)
    for a, b in ((",", "，"), ("?", "？"), ("!", "！"), (";", "；"), ("(", "（"), (")", "）")):
        s = re.sub(rf"(?<![0-9A-Za-z]){re.escape(a)}|{re.escape(a)}(?![0-9A-Za-z])", b, s)
    s = re.sub(r"(?<![0-9]):|:(?![0-9])", "：", s)                     # 12:30 这种时间不动
    s = re.sub(rf"(?<={CJK})\.(?![0-9])|(?<![0-9A-Za-z])\.(?={CJK})", "。", s)   # 3.5 这种小数不动
    return s

def chapter_text(n, raw, blank=False, relay=True):
    t = chapfmt.normalize(raw)
    if relay:
        t2 = relayout.relayout(t)                     # 只插换行；自检不一致会抛 ValueError
        if not relayout.verify(t, t2): raise SystemExit(f"第{n}章 relayout 自检失败，拒绝导出")
        t = t2
    head, _, rest = t.partition("\n")
    m = re.match(r"#\s*第\s*(\d+)\s*章\s*(.*)", head)
    if not m or int(m.group(1)) != n: raise SystemExit(f"第{n}章 标题行不是“# 第{n}章 标题”：{head[:30]}")
    title = fullwidth(m.group(2).strip().strip("*#"))
    ps = []
    for p in rest.split("\n"):
        p = p.strip(" \t\u3000\u00a0")
        if not p or re.match(r"^(?:#{1,6}|-{3,}|\*{3,}|`{3,}\w*)$", p): continue
        p = re.sub(r"^#{1,6}\s*", "", p).replace("*", "")
        ps.append(fullwidth(p))
    if not ps: raise SystemExit(f"第{n}章 正文为空")
    mid = [p for p in ps if re.match(r"^第\s*\d+\s*章", p)]
    if mid: BAD.append(f"第{n}章 正文中间出现章标题行“{mid[0][:20]}”（两稿拼接？）")
    return f"第{n}章 {title}".rstrip() + "\n\n" + ("\n\n" if blank else "\n").join(ps)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True, choices=list(TITLES)); ap.add_argument("--draft", action="store_true")
    ap.add_argument("--range", default=""); ap.add_argument("--out", default="")
    ap.add_argument("--blank", action="store_true", help="段间空一行（发邮件/电脑看）")
    ap.add_argument("--no-relayout", action="store_true", help="不重排，按仓库原分段导出")
    a = ap.parse_args()
    lo, hi = (int(x) for x in a.range.split("-")) if a.range else (1, LAST)
    root = os.path.join(REPO, a.book); fdir = os.path.join(root, "work", "final")
    if not a.draft:
        st = json.load(open(os.path.join(fdir, "status.json"), encoding="utf-8")) if os.path.exists(os.path.join(fdir, "status.json")) else {}
        if st.get("status") != "READY": sys.exit(f"{a.book} 终审状态是 {st.get('status', '未跑')}，不是 READY，拒绝正式导出（试跑加 --draft）")
        if (lo, hi) != (1, LAST): sys.exit("正式导出必须是全书 1–320 章")
    d = os.path.join(root, "novel", "chapters")
    miss = [n for n in range(lo, hi + 1) if not os.path.exists(os.path.join(d, f"第{n:03d}章.md"))]
    if miss and not a.draft: sys.exit(f"缺章 {miss}")
    parts = [chapter_text(n, open(os.path.join(d, f"第{n:03d}章.md"), encoding="utf-8").read(), a.blank, not a.no_relayout) for n in range(lo, hi + 1) if n not in miss]
    out = "\n\n\n".join(parts) + "\n"
    if BAD:
        print("警告：" + "；".join(BAD), file=sys.stderr)
        if not a.draft: sys.exit("正文有结构问题，拒绝正式导出（先修稿再终审）")
    left = re.findall(r"[#*`]|(?<![0-9]),(?![0-9])|\?|!|;", out)
    if left: sys.exit(f"导出后仍残留半角符号/Markdown：{sorted(set(left))}")
    od = a.out or fdir; os.makedirs(od, exist_ok=True)
    name = TITLES[a.book] + ("（未终审）" if a.draft else "") + ".txt"
    p = os.path.join(od, name); open(p, "w", encoding="utf-8").write(out)
    chars = len(re.sub(r"\s", "", out))
    print(f"{a.book} 导出 {len(parts)} 章，{chars} 字{'；缺章 ' + str(miss) if miss else ''} → {p}")

if __name__ == "__main__":
    main()
