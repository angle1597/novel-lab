#!/usr/bin/env python3
"""bible 阶段：用免费模型按种子简报生成 00-定位、01-设定集、02-总纲、05-反AI味手册（以大唐手册为底改写）。
在 wuye/ 下运行：python3 work/bible.py [--force]
已存在且合格的文件跳过；生成后做格式自检，不合格自动带着问题重试（最多2次）。书名只从 book.json 读，产出里一律替换成“本书”。"""
import argparse, os, re, sys, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autowrite as A
A.LOG = A.N("work/bible.log")
C = A.CFG

def gen(path, prompt, tag, validate):
    if os.path.exists(A.N(path)) and not FORCE and not validate(A.rd(path)):
        A.log(f"{path} 已存在且合格，跳过"); return
    extra = ""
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
    return lambda s: "缺少：" + "、".join(k for k in keys if k not in s) if any(k not in s for k in keys) else ""

def v_outline(s):
    rng = []
    for line in s.splitlines():
        m = re.search(r"^\d+\.\s*\*\*.*?\*\*\s*[（(]\s*(\d+)\s*[–\-—~]\s*(\d+)\s*章?\s*[）)]", line)
        if m: rng.append((int(m[1]), int(m[2])))
    want = [tuple(v) for v in C["vols"]]
    if rng[:len(want)] != want:
        return f"八卷行格式或章节区间不对。必须恰好8行，格式“1. **卷一《卷名》**（1–40）：……”，区间依次为 " + "、".join(f"{a}–{b}" for a, b in want) + f"；你给的是 {rng}"
    if "核心冲突" not in s: return "每卷必须写“核心冲突：”"
    return ""

def main():
    global FORCE
    ap = argparse.ArgumentParser(); ap.add_argument("--force", action="store_true"); FORCE = ap.parse_args().force
    seed = A.seed(); hero = C["protagonist"]; vols = "、".join(f"卷{i}（{a}–{b}）" for i, (a, b) in enumerate(C["vols"], 1))
    head = f"""你是番茄男频头部编辑兼主笔，正在为一本{C['genre']}新书做开书设定。
{A.ANTI_COPY}
【种子简报（作者定稿，必须遵守，不得改动主角、开局、代价和红线）】\n{seed}
【红线】{C['redlines']}
输出用中文 Markdown，不要写书名（用“本书”代指），不要任何开场白或结尾说明。\n"""

    gen("novel/00-定位.md", head + f"""写 00-定位.md：标题“# 定位”，8–12 条“- ”要点：平台与品类、目标篇幅（{len(C['vols'])}卷{C['last']}章、每章{C['chars_min']}–{C['chars_max']}字、百万字以上）、一句话卖点、核心爽点循环、对标读者、与市面规则怪谈书的差异（规则来自物业通知、物业费/阳寿账、业主群生态）、短剧/漫剧改编友好点、基调、发布时如实勾选“使用AI”。""",
        "dingwei", need("# 定位", "卖点", "短剧"))

    gen("novel/01-设定集.md", head + f"""写 01-设定集.md（6000–9000字），用这些二级标题，顺序不变：
## 一、一句话
## 二、创作宪法（任何一章都不能违反）：10–14条，含原创底线、红线、主角不完美、诡异有逻辑、不设系统面板。
## 三、规则体系：物业通知怎么变成规则（必须张贴在哪、必须盖公章、生效时间、约束范围含{hero}自己、措辞漏洞怎么被钻、多张通知冲突怎么算、撕掉/涂改/过期怎么算）；列 6–10 条后续可用的通知类型（罚单、停车位拍卖、噪音整改、违建拆除、业委会改选、垃圾分类……），每条一句玩法。
## 四、代价机制：阳寿怎么扣（按字数？按约束对象？给出明确可算账的规则和数字）、写错字反噬的具体后果、公章的来历与限制、阳寿能不能赚回来（如何赚、上限），要能让{hero}每卷都算账。
## 五、人物卡：主角{hero}（年龄、外貌一句、性格、口癖、职业习惯、缺点、小算计、欲望与恐惧、成长线）；核心配角6–8人（业主、保安、保洁、维修工、对门邻居、业委会成员等，每人：身份、口音/口癖、私心、和{hero}的关系变化、短剧辨识度）；骂过{hero}的业主群像3–5人（后面被打脸）。人名自己起，避开烂大街网文名，不用任何已有作品人名。
## 六、诡异生态：诡异为什么降临（只给作者知道的底层逻辑，正文慢慢露）、诡异的几类（各有逻辑和弱点）、它们为什么也要守物业规则。
## 七、反派势力：鬼物业、鬼业委会、其他“规则执笔人”（各有自己的规则媒介，不能和{hero}重复）、业主里偷改通知的人；每个势力：首领、手段、目标、在哪一卷登场与落幕。
## 八、场景地图：锦华小区（虚构城市名自己起）的楼栋、电梯、物业办公室、地下车库、业主群等常用场景，标明短剧拍摄友好的固定场景6–8个；升级路线：一栋楼→整个小区→片区→全市物业联盟。
## 九、文风：叙述视角、语言风格、对白特色、通知原文的写法（「」括起、单独成段、像真实物业通知那样一本正经又好笑）。""",
        "sheding", need("创作宪法", "规则体系", "代价机制", "人物卡", "反派势力", hero))

    setting = A.rd("novel/01-设定集.md")
    gen("novel/02-总纲.md", head + f"""【已定设定集】\n{setting}\n
写 02-总纲.md：标题“# 总纲：全书{C['last']}章，每章{C['chars_min']}–{C['chars_max']}字”。
## 一、八卷：恰好8行编号列表，每行格式严格为：
1. **卷一《卷名》**（1–40）：核心冲突：……；主要通知：……；卷末高潮：……；升级/代价：……；打脸对象：……。
区间依次为：{vols}。地盘按“一栋楼→整个小区→片区→全市物业联盟”逐步升级，第8卷大结局。
## 二、主线与暗线（主线1条、暗线2–3条、感情线克制且不写后宫）。
## 三、卷一节拍：按“1–3、4–8、9–14、15–20、21–30、31–40”分段，每段一句；1–3章必须是：{C['opening_rule']}
## 四、节奏规则：通知爽点循环多久一次、打脸多久一次、阳寿代价多久兑现一次、短剧名场面每3章至少一个。""",
        "zonggang", v_outline)

    base = A.rd("novel/05-反AI味手册.base.md")
    gen("novel/05-反AI味手册.md", head + f"""【已定设定集（节选）】\n{setting[:5000]}\n
下面是另一本历史书用的反AI味手册。请改写成本书专用版，输出完整手册：
- 保留所有通用条款（三层诊断、Tier1/Tier2 词表、句号节奏、破折号/冒号规则、写前六项、写完体检流程和通过标准），措辞可以不动。
- 删掉历史文专用条款：唐代、史料、古称、军中话、陆兴汉、牛黑子等旧书人物和物象。
- “本书作者指纹”按{hero}重写：物业经理的职业视角（看什么都算物业费、维修基金、阳寿账）、反复出现的物象、口癖、动词偏好。
- 怪异预算种子池换成本书的都市诡异小细节（6条，永不回收，不血腥）。
- 配角声口按设定集人物重写。
- 新增“本书条款”小节：通知原文写法（「」括起、单独成段、一本正经又好笑）；每章算一次账；规则约束{hero}自己；原创底线（不照搬任何已有规则怪谈书）；短剧名场面；不过度血腥；不宣扬迷信；不写系统面板。
标题用“# 05 反AI味手册（本书专用，{datetime.date.today()}）”。
【原手册】\n{base}""",
        "shouce", need("Tier 1", "本书条款", hero))

    if not os.path.exists(A.N("novel/03-细纲.md")):
        A.wr("novel/03-细纲.md", "# 细纲（滚动）\n\n格式：每章一节，以“### 第 N 章：章名”开头。由流水线按总纲每次10章生成。\n")
    if not os.path.exists(A.N("novel/04-伏笔与时间线.md")):
        A.wr("novel/04-伏笔与时间线.md", "# 伏笔与时间线\n\n## 伏笔\n\n## 时间线（正文已写到的）\n\n## 怪异预算（每章一个，永不回收；各卷流水线另记在 tracking/volK/weird.md）\n")
    if not os.path.exists(A.N("novel/progress.md")):
        A.wr("novel/progress.md", "# 进度\n- 已完成：0章\n- 各卷进度：work/progress.volK.txt\n")
    if not os.path.exists(A.N("novel/tracking/context-card.md")):
        A.wr("novel/tracking/context-card.md", f"# 上下文卡（开书前）\n① 诡异降临前的白天，锦华小区，{hero}还是物业经理。\n② {hero}：28岁，阳寿未动；即将被业主投票开除。\n③ 已生效通知：无。\n④ 活跃伏笔：无。\n⑤ 最近章节：无（本书第1章开篇）。\n⑥ 更早内容：无。\n⑦ 第1章承诺：{C['opening_rule']}\n")
    A.push("bible 骨架文件")
    A.log("bible 阶段完成")

if __name__ == "__main__":
    main()
