#!/usr/bin/env python3
"""卷2细纲第68、71章重排（2026-12-07 晚）。骨架校验时这两章被查出写了平壤城破/渊盖苏文之死（属卷四），
现稿三章（68/70/71）又重复同一场冲锋。交免费模型重写这两章细纲，校验通过才替换。幂等：work/state/outline_fix_68_71.done。
在 datang/ 下运行：python3 work/outline_fix.py"""
import os, re, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfg, core, ops
from core import rd, wr, log, N

DONE = f"{cfg.STATE}/outline_fix_68_71.done"
FIELDS = ["时间", "地点", "出场人物", "史料锚点", "核心事件", "目标情绪", "主角目标/关键选择", "章首钩子", "爽点及其打断点", "转折", "生活细节", "配角自主议题", "分场", "章尾钩子"]
BAD = re.compile(r"平壤城破|攻破平壤|攻克平壤|平壤陷落|渊盖苏文(之死|身死|毙命|伏诛|被杀|战死|阵亡|授首|死了)|宝藏王降|安东都护府|鸭绿|乌骨")

def block(s, n):
    m = re.search(rf"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|\Z)", s, re.S | re.M)
    return m

def check(n, b):
    errs = []
    if not re.match(rf"### 第 ?{n} ?章[：:]", b): errs.append("章头不对")
    for f in FIELDS:
        if not re.search(rf"^- {re.escape(f)}[：:]", b, re.M): errs.append(f"缺字段{f}")
    if BAD.search(b): errs.append("写了属于卷三/卷四的事：" + BAD.search(b).group(0))
    if "平壤" in b: errs.append("出现平壤（属卷四战场）")
    if "贞观二十年二月" not in b: errs.append("时间须为贞观二十年二月")
    if any(w in b for w in cfg.BANNED_TEXT): errs.append("含禁用词")
    return errs

def main():
    core.LOG[0] = N("work/logs/plan.log")
    if os.path.exists(N(DONE)): log("68/71 细纲已重排"); return
    s = rd("novel/outline/vol2.md")
    ctx = "\n\n".join((core.outline_of(n) or "") for n in range(63, 75))
    p = f"""你是番茄男频历史网文{cfg.BOOK}的主笔。卷二（贞观十九年十一月–二十年二月，安市冬营）第63–74章细纲如下。
问题：第68、71章被查出提前写了“平壤城破/渊盖苏文之死”一类卷四的事，而且第68、70、71三章反复写同一场冲锋、原地打转。
请只重写第68章和第71章的细纲：
- 第68章：放在第67章白衣破阵之后、第69章火药初试之前。不要再写正面冲锋，改写成一个新的推进点（例如：抓到的死士口供暴露营中内应、粮仓被人做了手脚、陆兴汉为守粮仓做出有代价的取舍、与长官或同袍的冲突），为第69章火药登场做铺垫。
- 第71章：放在第70章死士溃败之后、第72章打扫战场之前。一次性事件“渊盖苏文冬季反扑被击退”落在这一章，但写法改为反扑的收尾与余波（追剿残兵、审俘、清算内应、军中论功起争执、陆兴汉为抚恤和军功账算错一笔或吃一个亏），不要和第70章重复。
- 硬性：渊盖苏文本人不到阵前、不受伤、不死，只能通过军令、使者、俘虏口供体现；不写平壤、鸭绿水、乌骨城；不写平壤城破、宝藏王降；时间都是贞观二十年二月，地点安市冬营；不出现火炮火枪等超时代物件；陆兴汉有私心和小算计、会算错。
- 格式与原细纲完全相同：每章以“### 第 N 章：章名”开头，下面逐行“- 字段：内容”，字段依次为：{'、'.join(FIELDS)}。
只输出这两章细纲，不要任何说明。
【修正清单】\n{ops.fixes()[:3000]}
【第63–74章现有细纲】\n{ctx}"""
    for i in range(3):
        r = core.ask(p, "plan", f"ofix68_71_{i}")
        txt = re.sub(r"```\w*", "", r["text"] or "")
        b68, b71 = block(txt, 68), block(txt, 71)
        errs = (["缺第68章"] if not b68 else check(68, b68.group(0).strip())) + (["缺第71章"] if not b71 else check(71, b71.group(0).strip()))
        if errs: log(f"68/71 细纲第{i+1}次不合格：{errs}"); p += f"\n【上次不合格原因，必须改掉】{errs}"; continue
        for n, b in ((68, b68.group(0).strip()), (71, b71.group(0).strip())):
            m = block(s, n); s = s[:m.start()] + b + "\n\n" + s[m.end():]
        wr("novel/outline/vol2.md", s)
        sk = rd("novel/outline/vol2.skeleton.md")
        for n, b in ((68, b68.group(0)), (71, b71.group(0))):
            title = re.search(r"### 第 ?\d+ ?章[：:]\s*(.+)", b).group(1).strip()
            ppl = re.search(r"^- 出场人物[：:]\s*(.+)$", b, re.M).group(1).strip()
            ev = re.search(r"^- 核心事件[：:]\s*(.+)$", b, re.M).group(1).strip()
            tag = "渊盖苏文冬季反扑被击退" if n == 71 else "无"
            sk = re.sub(rf"^第{n}章｜.*$", f"第{n}章｜{title}｜贞观二十年二月｜安市冬营｜{ppl}｜{tag}｜{ev}", sk, flags=re.M)
        wr("novel/outline/vol2.skeleton.md", sk)
        rq = rd("novel/outline/review_queue.md")
        rq = rq.replace("- 第68章：平壤城破/渊盖苏文之死只在卷四", "- ~~第68章：平壤城破/渊盖苏文之死只在卷四~~（12-07 晚已重排细纲）") \
               .replace("- 第71章：平壤城破/渊盖苏文之死只在卷四", "- ~~第71章：平壤城破/渊盖苏文之死只在卷四~~（12-07 晚已重排细纲）")
        wr("novel/outline/review_queue.md", rq)
        wr(DONE, ops.now() + "\n")
        core.commit("datang 卷2细纲第68、71章重排（去掉卷四事件、去重复）", ["novel/outline/vol2.md", "novel/outline/vol2.skeleton.md", "novel/outline/review_queue.md", DONE])
        log("68/71 细纲已重排"); core.summary("- 卷2细纲第68、71章已重排"); return
    log("68/71 细纲三次不合格，留待下轮"); core.summary("- 卷2细纲第68、71章重排三次不合格，下轮再试")

if __name__ == "__main__":
    try: main()
    except core.llm.LLMUnavailable as e: log(f"模型不可用：{e}")
