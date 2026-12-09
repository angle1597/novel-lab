#!/usr/bin/env python3
"""qiusheng 细纲剧情审（2026-12-09 省心架构 v2，纯代码，不调模型）。在 qiusheng/ 下运行：
  python3 work/outline_audit.py [--from A --to B] [--write]
查：章名是钩子类型名/“第N章”/重名/红线词；骨架事件与前面章雷同（字符二元组相似度）；一次性事件重复；退场角色再出场；
死亡/血腥字眼（人物死后复活的源头）；章尾钩子套路句；每卷前3章细纲有没有换到本卷地图；台账升级与骨架/细纲对不上。
--write：结果写 novel/outline/audit.md，需模型重做的章写 novel/outline/hold.json（{"chapters": {章号: [问题...]}}）。
hold.json 里的章：正文流水线写到这里就停下等修（不写坏细纲），repair 模式逐章按问题重做，最多3轮，仍不过就标“待精修”放行。"""
import json, os, re, sys, argparse
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "work"))
import ledger as LG
N = lambda p: os.path.join(ROOT, p)
CFG = json.load(open(N("book.json"), encoding="utf-8")); VOLS = [tuple(v) for v in CFG["vols"]]
HOOK_LABELS = ["未完成动作", "铭牌改字", "新信息揭露", "两难抛出", "账算错露馅", "敲门或来电", "反转对白", "倒计时", "代价落地",
               "身份松动", "频道新消息", "设施冲突", "物件异常", "未达目标", "真相揭露", "敲门声", "兑现升级", "账算错", "新消息"]
CLICHE = ["这只是开始", "才刚刚开始", "他不知道的是", "没有人知道", "风暴正在酝酿", "暗处有一双眼睛", "真正的考验", "等待他的是", "今夜注定", "命运"]
DEATH = re.compile(r"(?<![锁堵焊卡封累闷憋烦饿困别会得])死了(?!心)|死去|身亡|遇难|尸体|丧命|毙命|咽气|殉职|殉难|(?:他|她|人|员工)牺牲了")
BLOOD = re.compile(r"血肉模糊|鲜血喷|开膛|断肢|爆头|虐杀|屠杀")
MIL = re.compile(r"退伍|老兵|军用|士兵|部队|军队|军人|军区|战士们")
MINOR = re.compile(r"小学生|中学生|初中生|高中生|未成年|[0-9一二三四五六七八九十]{1,2}岁的(?:孩子|男孩|女孩)")
META = re.compile(r"第[一二三四五六七八]章结束|本卷完|未完待续|\$\\rightarrow\$")
MAPKEY = {2: "河|雾|水", 3: "林|森林|轨", 4: "沙|戈壁|风", 5: "雪|冰|寒", 6: "春|游园会", 7: "鹿|迁徙", 8: "环线|潮眼"}
RED_TITLE = ["逆袭", "重生", "穿越", "霸总"]

def rd(p):
    try: return open(N(p), encoding="utf-8").read()
    except FileNotFoundError: return ""

def vol_of(n): return LG.vol_of(n, VOLS)

def skel():
    out = {}
    for k in range(1, len(VOLS) + 1):
        for m in re.finditer(r"^\s*第\s*(\d+)\s*章\s*[｜|](.*)$", rd(f"novel/outline/vol{k}.skeleton.md"), re.M):
            out[int(m[1])] = [x.strip() for x in re.split(r"[｜|]", m[2])]
    return out

def details():
    out = {}
    for k in range(1, len(VOLS) + 1):
        s = rd(f"novel/outline/vol{k}.md")
        for m in re.finditer(r"^### 第 ?(\d+) ?章[：:]\s*([^\n]*)\n(.*?)(?=^### 第 ?\d+ ?章|\Z)", s, re.S | re.M):
            out[int(m[1])] = (m[2].strip(), m[3])
    return out

def field(blk, name):
    m = re.search(rf"^-\s*\**{name}\**[：:]\s*\**(.*)$", blk, re.M)
    return m.group(1).strip() if m else ""

def bigrams(t):
    t = re.sub(r"[^\u4e00-\u9fff]", "", t); t = re.sub("宗铖|爽点|打断|但是|但|设施|升级|试乘", "", t)
    return {t[i:i + 2] for i in range(len(t) - 1)}

def title_of(n, S, D):
    if n in D: return D[n][0]
    return S.get(n, ["", ""])[0] if n in S else ""

def audit(a=1, b=None):
    b = b or CFG["last"]; S = skel(); D = details(); L = LG.load(N("novel/facts.md"), CFG)
    P = {}
    add = lambda n, x: P.setdefault(n, []).append(x)
    titles = {}
    for n in range(1, b + 1):
        t = title_of(n, S, D)
        t2 = re.sub(r"\s", "", t)
        if a <= n:
            if not t2 or re.fullmatch(r"第\d+章", t2) or t2 in HOOK_LABELS:
                add(n, f"章名“{t}”是钩子类型名/空名，要换成4–10字、具体、有画面的章名")
            elif t2 in titles:
                add(n, f"章名“{t}”与第{titles[t2]}章重名")
            if any(w in t for w in RED_TITLE): add(n, f"章名含红线词：{t}")
        titles.setdefault(t2, n)
    ev = {n: bigrams(S[n][5] if len(S.get(n, [])) > 5 else "") for n in S}
    for n in range(a, b + 1):
        if n not in S: add(n, "缺骨架行"); continue
        if n not in D: add(n, "缺细纲")
        for m in range(max(1, n - 120), n):
            if m in ev and ev[n] and ev[m]:
                inter = len(ev[n] & ev[m]); j = inter / max(1, len(ev[n] | ev[m])); c = inter / max(1, min(len(ev[n]), len(ev[m])))
                if j >= 0.45 or (c >= 0.6 and min(len(ev[n]), len(ev[m])) >= 6 and m >= n - 40): add(n, f"骨架事件和第{m}章雷同（相似度{j:.2f}），要换一种爽法/换一个场景"); break
        blk = D.get(n, ("", ""))[1]; row = "｜".join(S[n])
        txt = row + blk
        if DEATH.search(txt) and not re.search(r"回忆|生前|早年|去世多年|旧事", txt):
            add(n, f"出现死亡字眼“{DEATH.search(txt).group(0)}”：本书人物不死（不血腥、人不杀人），改成重伤/失踪/离园")
        if BLOOD.search(txt): add(n, f"血腥描写“{BLOOD.search(txt).group(0)}”")
        if MIL.search(txt): add(n, f"出现军事字眼“{MIL.search(txt).group(0)}”：本书不写军队/军人，换成普通职业（货车司机、电焊工、保安）")
        if MINOR.search(txt): add(n, f"出现未成年人“{MINOR.search(txt).group(0)}”：主要角色全成年，未成年人不担剧情、不受伤")
        if META.search(txt): add(n, f"细纲里有出戏的元文字“{META.search(txt).group(0)}”")
        hook = (S[n][7] if len(S[n]) > 7 else "") + field(blk, "章尾钩子")
        for c in CLICHE:
            if c in hook: add(n, f"章尾钩子用了套路句“{c}”")
        for w in CFG.get("bad_words", []):
            if w in txt: add(n, f"出现禁用词“{w}”")
        e = L["chapters"].get(str(n)) or {}
        facs = [u.get("facility") for u in e.get("upgrades") or []]
        col = S[n][4] if len(S[n]) > 4 else ""
        lv_after = LG.levels_at(L, CFG, n)
        for m in re.finditer(r"(" + "|".join(LG._FACS) + r")[^｜，；]{0,3}?升(?:至|到)?(\d)级", col):
            f, to = m[1], int(m[2])
            if f not in facs and to > lv_after.get(f, 0):
                add(n, f"骨架写{f}升到{to}级，但台账本章没有这次升级（材料/卷上限/用电不允许，台账里{f}是{lv_after.get(f,0)}级），细纲要改成“想升没升成/只修不升”")
    # 卷间地图
    for k, (va, vb) in enumerate(VOLS, 1):
        if k in MAPKEY and a <= va <= b:
            t = "".join("｜".join(S.get(n, [])) + D.get(n, ("", ""))[1] for n in range(va, va + 3))
            if t and not re.search(MAPKEY[k], t): add(va, f"卷{k}前3章没写出本卷新地图（应有：{MAPKEY[k]}）")
    # 账本：一次性事件重复、退场再出场（validate 的剧情部分）
    ents = [L["chapters"].get(str(n)) for n in range(1, b + 1) if L["chapters"].get(str(n))]
    rows = {n: "｜".join(S[n]) + D.get(n, ("", ""))[1] for n in S}
    VP, _ = LG.validate(LG.empty(CFG), [dict(e) for e in ents], 1, b, CFG, rows)
    for x in VP:
        m = re.match(r"第(\d+)章", x)
        if m and int(m[1]) >= a and ("重复" in x or "退场" in x): add(int(m[1]), x)
    return P

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--from", dest="a", type=int, default=1); ap.add_argument("--to", dest="b", type=int, default=0)
    ap.add_argument("--write", action="store_true"); x = ap.parse_args()
    P = audit(x.a, x.b or None)
    lines = [f"# 细纲剧情审（脚本，第{x.a}–{x.b or CFG['last']}章）", "", f"共 {len(P)} 章有问题。", ""]
    for n in sorted(P): lines.append(f"- 第{n}章：" + "；".join(P[n]))
    print("\n".join(lines))
    if x.write:
        open(N("novel/outline/audit.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
        old = {}
        try: old = json.load(open(N("novel/outline/hold.json"), encoding="utf-8"))
        except Exception: pass
        tries = old.get("tries", {})
        json.dump({"chapters": {str(n): P[n] for n in sorted(P)}, "tries": tries}, open(N("novel/outline/hold.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
