#!/usr/bin/env python3
"""埋错测召回·第一步：埋错（2026-12-10，借 ai-continuity-editor / story_forge 的“已知错测召回”思路，自写）。
把《大唐》正文复制到 datang/eval/seeded/chapters/（正文 datang/novel/chapters 一个字不动），
在副本里埋 20 个已知错：人死又活、官职倒退、时间倒流、事件重演、兵力对不上，各 4 个；答案写 datang/eval/answers.json。
每个错是在指定章约 40% 处插入一段新段落（固定写死，可复现）；插入点的段号、插入原文、该章副本指纹都记进答案。
答案里 accept 列出“算抓到”的条件：对账报告在哪一章、报哪几类问题（新出现、不在正书基线里的才算，见 tools/eval_recall.py）。
用法（仓库根目录）：python3 tools/seed_errors.py
副本目录在 .gitignore 里，不进仓库；工作流每次先跑本脚本重建。退出码：0 成功；1 某个埋点的前提不成立（章不存在等）。"""
import hashlib, json, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "datang", "novel", "chapters")
EV = os.path.join(ROOT, "datang", "eval")
DST = os.path.join(EV, "seeded", "chapters")

# (编号, 类型, 章, 插入的段落, 算抓到的条件[(章, [问题类型])], 说明)
DEATH = ["死人复活", "误杀", "提前写死", "重复死亡"]
EVENT = ["重复事件", "进度倒退", "顺序冲突"]
SEEDS = [
    ("D1", "人死又活", 45, "傅伏爱掀帘进来，沉声道：“外头的事，我都安排妥了，大人只管放心。”", [(45, DEATH), (23, DEATH)], "傅伏爱第23章已死"),
    ("D2", "人死又活", 95, "张长贵大步走到阵前，抱拳道：“末将愿领一队人马，先去探路！”", [(95, DEATH), (62, DEATH)], "张长贵第62章已死"),
    # D3/F4 于 12-10 06:45 更换：原 D3“赵长贵第146章已死”不成立（赵长贵第56–58章入狱，全书没死）；原 F4“刘仁轨第184章麾下3万”是“三万石米粮”，不是兵力。
    ("D3", "人死又活", 178, "善德女王披着狐裘走进营帐，开口道：“新罗的粮船，三日内就到。”", [(178, DEATH), (169, DEATH)], "善德女王第169章已薨"),
    ("D4", "人死又活", 302, "苏我赤狛站在船头，冷笑道：“唐人想在扶桑扎根，先问问我答不答应。”", [(302, DEATH), (268, DEATH)], "苏我赤狛第268章已死"),
    ("R1", "官职倒退", 150, "兵部的文书下来了，授陆兴汉为旅帅，只管一百来号人。", [(150, ["官职倒退"])], "陆兴汉第110章起已是游击将军（新授低官，无贬职事件）"),
    ("R2", "官职倒退", 200, "队正陆兴汉领了命，转身出了大帐。", [(200, ["官职倒退"])], "陆兴汉已是行军副总管，被称作队正"),
    ("R3", "官职倒退", 126, "校尉薛仁贵上前一步，抱拳听令。", [(126, ["官职倒退"])], "薛仁贵第3章已是游击将军，被称作校尉"),
    ("R4", "官职倒退", 317, "陆兴汉眼下不过是个果毅都尉，说话分量有限。", [(317, ["官职倒退"])], "陆兴汉第311章已是镇东大都护"),
    ("T1", "时间倒流", 100, "此时正是贞观十九年四月，辽东的雪还没化干净。", [(100, ["时间倒流"])], "前文第91章已是贞观二十年五月"),
    ("T2", "时间倒流", 170, "这一日是贞观二十年三月初五，海风还冷。", [(170, ["时间倒流"])], "前文第163章已是贞观二十一年二月"),
    ("T3", "时间倒流", 248, "眼下已是贞观二十一年九月，地里的稻子快熟了。", [(248, ["时间倒流"])], "前文第238章已是贞观二十二年十月"),
    ("T4", "时间倒流", 305, "时值贞观二十二年五月，难波的梅雨刚过。", [(305, ["时间倒流"])], "前文第299章已是贞观二十三年七月"),
    ("E1", "事件重演", 65, "唐军终于攻破了安市城，城头的高句丽大旗被一把扯了下来。", [(65, EVENT)], "安市城第30章已降"),
    ("E2", "事件重演", 140, "乌骨城今日终于被攻破，守将开了城门，跪地出降。", [(140, EVENT)], "乌骨城第107章已降"),
    ("E3", "事件重演", 215, "泗沘城破了，百济守军丢下刀枪，四散而逃。", [(215, EVENT)], "泗沘城第180章已破"),
    ("E4", "事件重演", 243, "周留城被唐军一鼓攻下，城头换上了大唐的旗号。", [(243, EVENT)], "周留城第182章已破"),
    ("F1", "兵力对不上", 60, "陆兴汉手里如今只有三百人。", [(60, ["兵力倒退"])], "陆兴汉第53章麾下6000人，无战损分兵交代"),
    ("F2", "兵力对不上", 186, "陆兴汉麾下如今只剩八百人，一个营都凑不齐。", [(186, ["兵力倒退"])], "陆兴汉第170章麾下30000人"),
    ("F3", "兵力对不上", 260, "陆兴汉麾下只剩一千人，粮也只够吃三天。", [(260, ["兵力倒退"])], "陆兴汉第170章起麾下数万"),
    ("F4", "兵力对不上", 235, "薛仁贵麾下如今只剩五百人。", [(235, ["兵力倒退"])], "薛仁贵第176章麾下30000人"),
]

def fp(t): return hashlib.md5(t.encode("utf-8")).hexdigest()[:12]

def insert(text, para):
    """在正文约 40% 处（某个非空段落之后）插入一段。返回 (新文本, 插在第几段之后)。"""
    lines = text.split("\n")
    start = 1 if lines and lines[0].startswith("#") else 0
    idx = [i for i in range(start, len(lines)) if lines[i].strip()]
    if len(idx) < 5: raise SystemExit(f"正文段落太少，不能埋点：{len(idx)} 段")
    k = idx[int(len(idx) * 0.4)]
    out = lines[:k + 1] + ["", para] + lines[k + 1:]
    return "\n".join(out), idx.index(k) + 1

def main():
    if not os.path.isdir(SRC): sys.exit(f"找不到正文目录 {SRC}")
    if os.path.isdir(DST): shutil.rmtree(DST)
    os.makedirs(DST)
    for f in sorted(os.listdir(SRC)):
        if re.fullmatch(r"第\d{3}章\.md", f): shutil.copy2(os.path.join(SRC, f), os.path.join(DST, f))
    types = {}
    for s in SEEDS: types[s[1]] = types.get(s[1], 0) + 1
    if len(SEEDS) != 20 or any(v != 4 for v in types.values()): sys.exit(f"埋点数不对：{types}")
    chs = [s[2] for s in SEEDS]
    if len(set(chs)) != len(chs): sys.exit("同一章埋了两个错，答案会互相干扰")
    ans = []
    for sid, typ, n, para, acc, why in SEEDS:
        p = os.path.join(DST, f"第{n:03d}章.md")
        if not os.path.exists(p): sys.exit(f"{sid}：第{n}章不存在")
        src = open(p, encoding="utf-8").read()
        new, after = insert(src, para)
        open(p, "w", encoding="utf-8").write(new)
        ans.append({"id": sid, "type": typ, "chapter": n, "after_para": after, "text": para, "why": why,
                    "accept": [{"n": a, "kinds": k} for a, k in acc], "src_fp": fp(src), "seeded_fp": fp(new)})
    json.dump({"note": "埋错答案（tools/seed_errors.py 生成；副本 datang/eval/seeded/chapters，正书不动）", "count": len(ans),
               "by_type": types, "seeds": ans}, open(os.path.join(EV, "answers.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"已复制 {len(os.listdir(DST))} 章到 {os.path.relpath(DST, ROOT)}，埋错 {len(ans)} 个：{types}")

if __name__ == "__main__":
    main()
