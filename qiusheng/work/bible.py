#!/usr/bin/env python3
"""qiusheng bible 阶段：检查 00-定位、01-设定集、02-总纲、05-反AI味手册是否齐全合格；缺的或不合格的用免费模型按种子简报补写。
在 qiusheng/ 下运行：python3 work/bible.py [--force]
2026-12-09 开书时四个文件由 Hark 手写定稿（种子简报、设定集、总纲含八卷分卷节拍）；本脚本默认只做校验，合格就跳过，不覆盖。
--force 会用免费模型重写（慎用，会覆盖手写稿）。书名只从 book.json 读，产出里一律替换成“本书”。"""
import argparse, os, re, sys, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
A.LOG = A.N("work/bible.log")
C = A.CFG
FORCE = False

def gen(path, prompt, tag, validate):
    if os.path.exists(A.N(path)) and not FORCE and not validate(A.rd(path)):
        A.log(f"{path} 已存在且合格，跳过"); return
    extra = ""; out = ""; bad = ""
    for t in range(3):
        out = A.strip_title(A.llm(prompt + extra, f"bible_{tag}_{t}")).strip()
        out = re.sub(r"^```\w*\n|\n```$", "", out).strip()
        bad = validate(out)
        if not bad:
            A.wr(path, out + "\n"); A.log(f"{path} 生成合格（{len(out)}字）"); A.push(f"bible {tag}"); return
        A.log(f"{path} 第{t+1}次不合格：{bad}")
        extra = f"\n\n【上次输出的问题，这次必须改掉】{bad}"
    A.wr(path, out + "\n"); A.log(f"{path} 三次仍有问题，先收下：{bad}"); A.push(f"bible {tag}（待查）")

def need(*keys):
    return lambda s: ("缺少：" + "、".join(k for k in keys if k not in s)) if any(k not in s for k in keys) else ""

def v_outline(s):
    rng = []
    for line in s.splitlines():
        m = re.search(r"^\d+\.\s*\*\*.*?\*\*\s*[（(]\s*(\d+)\s*[–\-—~]\s*(\d+)\s*章?\s*[）)]", line)
        if m: rng.append((int(m[1]), int(m[2])))
    want = [tuple(v) for v in C["vols"]]
    if rng[:len(want)] != want:
        return f"八卷行格式或章节区间不对。必须恰好8行，格式“1. **卷一《卷名》**（1–40）：核心冲突：……”，区间依次为 " + "、".join(f"{a}–{b}" for a, b in want) + f"；你给的是 {rng}"
    if "核心冲突" not in s: return "每卷必须写“核心冲突：”"
    if "## 五、分卷节拍" not in s: return "缺“## 五、分卷节拍”（卷二到卷八每卷5段，格式“- （a–b）：……”）"
    return ""

def main():
    global FORCE
    ap = argparse.ArgumentParser(); ap.add_argument("--force", action="store_true"); FORCE = ap.parse_args().force
    seed = A.seed(); hero = C["protagonist"]
    head = f"""你是番茄男频头部编辑兼主笔，正在为一本{C['genre']}新书做开书设定。
{A.ANTI_COPY}
【种子简报（作者定稿，必须遵守，不得改动主角、开局、代价和红线）】\n{seed}
【红线】{C['redlines']}
输出用中文 Markdown，不要写书名（用“本书”代指），不要任何开场白或结尾说明。\n"""
    gen("novel/00-定位.md", head + "写 00-定位.md：标题“# 定位”，8–12 条“- ”要点：平台与品类、篇幅、一句话卖点、核心爽点循环、对标读者、与同类差异、政策合规、短剧/漫剧改编友好点、基调、发布时如实勾选“使用AI”。",
        "dingwei", need("# 定位", "卖点", "短剧"))
    gen("novel/01-设定集.md", head + f"写 01-设定集.md（8000–12000字），二级标题依次：## 一、一句话 ## 二、创作宪法 ## 三、契与契界 ## 四、设施与升级 ## 五、代价与限制 ## 六、人物卡 ## 七、地图与分卷换地 ## 八、文风。主角{hero}。",
        "sheding", need("创作宪法", "契与契界", "设施与升级", "代价与限制", "人物卡", hero))
    setting = A.rd("novel/01-设定集.md")
    gen("novel/02-总纲.md", head + f"【已定设定集】\n{setting}\n写 02-总纲.md：## 一、八卷（8行，“1. **卷一《卷名》**（1–40）：核心冲突：……”）## 二、主线与暗线 ## 三、卷一节拍 ## 四、节奏规则 ## 五、分卷节拍。1–3章：{C['opening_rule']}",
        "zonggang", v_outline)
    base = A.rd("novel/05-反AI味手册.base.md")
    gen("novel/05-反AI味手册.md", head + f"【已定设定集（节选）】\n{setting[:5000]}\n把下面的通用反AI味手册改写成本书专用版，保留通用条款，作者指纹按{hero}重写，新增“本书条款”（含政策红线）。标题“# 05 反AI味手册（本书专用，{datetime.date.today()}）”。\n【原手册】\n{base}",
        "shouce", need("Tier 1", "本书条款", hero, "政策红线"))
    if not os.path.exists(A.N("novel/03-细纲.md")):
        A.wr("novel/03-细纲.md", "# 细纲（滚动）\n\n本书细纲按卷写在 novel/outline/volK.md（按骨架 novel/outline/volK.skeleton.md 逐段生成）。\n")
    if not os.path.exists(A.N("novel/04-伏笔与时间线.md")):
        A.wr("novel/04-伏笔与时间线.md", "# 伏笔与时间线\n\n## 伏笔\n- 唐果的妹妹唐芽（卷一提起，卷三有消息，卷六重逢作证）\n- 1998年环线旧规划与闻国栋（卷二末露旧铁轨，卷三铭牌，卷六揭开，卷八兑现）\n- 宗铖恐高与试乘高度（每卷高一点，大结局坐到摩天轮顶）\n\n## 时间线（正文已写到的）\n\n## 怪异预算（每章一个，永不回收；各卷流水线另记在 tracking/volK/weird.md）\n")
    if not os.path.exists(A.N("novel/progress.md")):
        A.wr("novel/progress.md", "# 进度\n- 已完成：0章（正文未放开，等 Hark 确认）\n")
    if not os.path.exists(A.N("novel/tracking/context-card.md")):
        A.wr("novel/tracking/context-card.md", f"# 上下文卡（开书前）\n① 荒潮降临前的晚上，澜州东郊青禾乐园（破产清算中，明天拍卖）。\n② {hero}：26岁，留守夜班维修工，恐高；身边只有来清点资产的破产管理人。\n③ 领地台账：开书时只有售票亭1级、配电房1级（老柴油机20kW），其余设施0级；资源与员工见 facts.md。\n④ 活跃伏笔：无。\n⑤ 最近章节：无（本书第1章开篇）。\n⑥ 更早内容：无。\n⑦ 第1章承诺：{C['opening_rule']}\n")
    A.push("bible 校验与骨架文件")
    A.log("bible 阶段完成")

if __name__ == "__main__":
    main()
