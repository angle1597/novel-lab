#!/usr/bin/env python3
"""卷级重排细纲（2026-12-07 Hark 加）。旧细纲按10章一批接龙生成，跑偏成“扶桑打四遍、主角死三次、全书完写六次”。
这里按总纲每卷节拍重排：先写整卷章节骨架（每章一行），校验后再按骨架分批写细纲，最后写本卷开卷上下文卡。
输出 novel/outline/volK.skeleton.md、novel/outline/volK.md、novel/outline/volK.card.md。在 datang/ 下运行：
python3 work/replan.py --vol K      # K=2..8
python3 work/replan.py --merge      # 全部就绪后：合并进 03-细纲.md（旧版存 03-细纲.v2.md），换开卷卡，旧章节移到 novel/old_v2/
"""
import argparse, os, re, sys, shutil, subprocess, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A

BAN = ["全书完", "全书终", "大结局", "番外", "尾声", "回眸", "2003", "二维码", "硬币", "麻将", "风油精", "易拉罐",
       "齿轮", "安全帽", "打火机", "彩票", "驾崩"]

def beats():
    g = A.rd("novel/02-总纲.md"); out = {}
    for line in g.splitlines():
        m = re.match(r"(\d)\. \*\*卷.*?（(\d+)–(\d+)）", line)
        if m: out[int(m[1])] = line
    return out

def commit(msg):
    subprocess.run(["bash", "-c", f'git add -A && git commit -qm "{msg}" ; for i in 1 2 3 4 5 6; do (git pull -q --rebase -X theirs || {{ git rebase --abort; false; }}) && git push -q && break; sleep $((RANDOM%20+5)); done || true'], cwd=A.ROOT)

def ban_hits(text, k):
    allowed = set()
    if k == 8: allowed |= {"驾崩", "全书完", "大结局"}
    return [w for w in BAN if w in text and w not in allowed]

def common(k):
    B = beats(); lo, hi = A.VOLS[k - 1]
    prev = "\n".join(B[i] for i in range(1, k))
    nxt = "\n".join(B[i] for i in range(k + 1, 9))
    return lo, hi, f"""【设定集】\n{A.rd('novel/01-设定集.md')}
【总纲·前面各卷（已经发生，本卷开头接着卷{k-1}结尾）】\n{prev}
【总纲·本卷（本卷只写这些，按顺序推进到卷末）】\n{B[k]}
【总纲·后面各卷（本卷绝对不能提前写这些事）】\n{nxt}
【伏笔与时间线】\n{A.rd('novel/04-伏笔与时间线.md')}
【铁律】
- 时间只往前走，地点按总纲顺序推进，不跳回前面的战场，不提前打后面卷的仗。
- 主角陆兴汉全书不死、不昏死“重启”；李世民只在卷八按史实（贞观二十三年五月）病逝，此前最多生病。
- 扶桑（倭国本土）的登陆和征服只在卷七发生；卷六之前倭国只是传闻、使节、援军。
- 写实历史文：没有灵异、怪虫、会发光的东西、机械、现代物品或现代文字（主角随身的蓝皮账本和半截“鸿运婚庆”笔可以出现）；没有系统面板；敌人是权臣和豪族，不是民族；不屠城；不后宫；只用古称。
- 冲突逐卷升级，不重复“被弹劾→算账打脸”同一套路；同一种爽法一卷最多用三次。
- 只有第320章是全书结局；其他章不写“全书完/尾声/数年之后”。"""

def skeleton(k):
    lo, hi, ctx = common(k)
    p = f"""你是番茄男频历史网文{A.BOOK}的总编。请为卷{k}（第{lo}–{hi}章，共{hi-lo+1}章）写章节骨架。
{ctx}
输出格式：每章一行，严格是“第N章｜章名｜时间（贞观X年X月）｜地点｜本章发生的一件具体事（30–60字）”，从第{lo}章到第{hi}章一章不缺，不要别的文字。
要求：卷首3章内交代承接上一卷结尾的局面；卷中有两个小高潮；最后5章是本卷卷末大战和升迁/新麻烦（钩向下一卷）；每3章至少一个适合拍短剧的名场面。"""
    for attempt in range(3):
        out = A.gemini(p, f"outline_v{k}_skel")
        rows = {int(m[1]): m[0] for m in re.finditer(r"^\s*第\s*(\d+)\s*章\s*[｜|].*$", out, re.M)}
        miss = [n for n in range(lo, hi + 1) if n not in rows]
        bad = ban_hits(out, k)
        if not miss and not bad:
            return "\n".join(rows[n].strip() for n in range(lo, hi + 1))
        A.log(f"卷{k}骨架不合格 缺{miss[:5]} 违禁{bad}，重试")
        p += f"\n（上一次不合格：缺章{miss[:10]}，出现禁用内容{bad}。这次务必改正。）"
    A.log(f"卷{k}骨架三次不合格，停止"); sys.exit(2)

def details(k, skel):
    lo, hi, ctx = common(k)
    ex = A.outline_of(4) or ""
    out_all = []; prev = ""
    rows = skel.splitlines()
    for s in range(lo, hi + 1, 10):
        e = min(s + 9, hi)
        p = f"""你是番茄男频历史网文{A.BOOK}的主笔，按已定的卷{k}骨架，为第{s}–{e}章写细纲。
{ctx}
【卷{k}完整骨架（已定稿，严格照它，不得改动事件顺序）】\n{skel}
【前几章细纲（紧接其后）】\n{prev[-6000:] or '（本卷开头）'}
【格式示例（照这个格式，每章一节）】\n{ex}
每章标明：史料锚点、核心事件、目标情绪、主角目标/关键选择、章首钩子、爽点及其打断点（延迟/不给/代价三选一）、转折、生活细节（真实的唐代生活小细节）、配角自主议题、分场、章尾钩子。陆兴汉有私心和小算计、会算错。
只输出第{s}–{e}章的细纲，每章以“### 第 N 章：章名”开头，不要其他说明。"""
        for attempt in range(3):
            out = A.gemini(p, f"outline_v{k}_{s}")
            got = [n for n in range(s, e + 1) if re.search(rf"^### 第 ?{n} ?章[：:]", out, re.M)]
            bad = ban_hits(out, k)
            if len(got) == e - s + 1 and not bad: break
            A.log(f"第{s}–{e}章细纲不合格 得{len(got)}章 违禁{bad}，重试")
            p += f"\n（上一次不合格：只写出{len(got)}章或出现禁用内容{bad}。这次务必改正。）"
        else:
            A.log(f"第{s}–{e}章细纲三次不合格，停止"); sys.exit(2)
        block = out[out.index(re.search(rf"^### 第 ?{s} ?章", out, re.M).group(0)):].strip()
        out_all.append(block); prev = block
        A.wr(f"novel/outline/vol{k}.md", "\n\n".join(out_all) + "\n"); commit(f"datang 重排细纲 第{s}–{e}章")
    return "\n\n".join(out_all)

def card(k, skel):
    lo, hi, ctx = common(k)
    p = f"""你是{A.BOOK}的连续性编辑。第{lo}章是卷{k}开头。根据总纲（前面各卷已发生的事）和本卷骨架开头，写第{lo}章开始时的上下文卡，≤4000字，7栏：①当前时间（贞观纪年与月份）与位置 ②核心人物当前状态（官职、伤病、关系、谁在身边、谁死了） ③兵力物资与数字账 ④活跃伏笔(≤10条) ⑤上一卷结局摘要 ⑥更早内容按卷一句话 ⑦本卷开局承诺与连贯风险。只输出卡片正文。
{ctx}
【本卷骨架】\n{skel}"""
    return A.gemini(p, f"volcard_v{k}")

def run(k):
    A.VOL = k; A.LOG = A.N(f"work/replan.vol{k}.log")
    os.makedirs(A.N("novel/outline"), exist_ok=True)
    sk = A.rd(f"novel/outline/vol{k}.skeleton.md").strip()
    if not sk:
        sk = skeleton(k); A.wr(f"novel/outline/vol{k}.skeleton.md", sk + "\n"); commit(f"datang 卷{k}骨架")
    lo, hi = A.VOLS[k - 1]
    have = A.rd(f"novel/outline/vol{k}.md")
    if not all(re.search(rf"^### 第 ?{n} ?章[：:]", have, re.M) for n in range(lo, hi + 1)):
        details(k, sk)
    if not A.rd(f"novel/outline/vol{k}.card.md").strip():
        A.wr(f"novel/outline/vol{k}.card.md", f"# 上下文卡（卷{k}开卷，按重排骨架）\n" + card(k, sk).strip() + "\n"); commit(f"datang 卷{k}新开卷卡")
    open(A.N(f"novel/outline/vol{k}.done"), "w").write("ok\n"); commit(f"datang 卷{k}重排完成")
    A.log(f"卷{k}重排完成")

def merge():
    ks = range(2, 9)
    if not all(os.path.exists(A.N(f"novel/outline/vol{k}.done")) for k in ks):
        print("还有卷没重排完"); sys.exit(2)
    if os.path.exists(A.N("novel/outline/merged.done")): print("已合并"); return
    old = A.rd("novel/03-细纲.md"); A.wr("novel/03-细纲.v2.md", old)
    m = re.search(r"^### 第 ?41 ?章", old, re.M)
    head = re.sub(r"(\n## [^\n]*\n\s*)+$", "\n", old[:m.start()].rstrip("\n") + "\n")
    parts = [head] + [f"\n\n## 卷{k} 细纲（2026-12-07 按总纲重排）\n\n" + A.rd(f"novel/outline/vol{k}.md").strip() + "\n" for k in ks]
    A.wr("novel/03-细纲.md", "".join(parts))
    os.makedirs(A.N("novel/old_v2"), exist_ok=True)
    for k in ks:
        lo, hi = A.VOLS[k - 1]
        tdir = A.N(f"novel/tracking/vol{k}")
        if os.path.isdir(tdir): shutil.move(tdir, A.N(f"novel/old_v2/tracking_vol{k}"))
        os.makedirs(tdir, exist_ok=True)
        shutil.copy(A.N(f"novel/outline/vol{k}.card.md"), os.path.join(tdir, "context-card.md"))
        for n in range(lo, hi + 1):
            f = A.N(f"novel/chapters/第{n:03d}章.md")
            if os.path.exists(f): shutil.move(f, A.N(f"novel/old_v2/第{n:03d}章.md"))
        rj = A.N(f"work/review/vol{k}.json")
        if os.path.exists(rj): shutil.move(rj, A.N(f"novel/old_v2/review.vol{k}.json"))
        rm = A.N(f"work/review/vol{k}.md")
        if os.path.exists(rm): shutil.move(rm, A.N(f"novel/old_v2/review.vol{k}.md"))
    open(A.N("novel/outline/merged.done"), "w").write("ok\n")
    commit("datang 合并重排细纲，卷二至卷八按新细纲重写")
    print("合并完成")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--vol", type=int, default=0); ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if os.path.exists(A.N("STOP")): sys.exit(0)
    if a.merge: merge()
    else: run(a.vol)
