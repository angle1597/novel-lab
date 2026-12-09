#!/usr/bin/env python3
"""短章 beat 扩写（2026-12-09，借 leenbj/novel-creator-skill 的 Beat Sheet → Beat 扩写 思路，自己实现）。两书共用。
字数不足时不整章重写：
  1) 让模型把“本章细纲 + 现稿”拆成 4–6 个场景节拍（地点、人物、小冲突、现稿里写足/写薄/没写），每拍给出现稿里该拍最后一句原文作插入锚点；
  2) 只挑“薄/缺”的拍（最多 3 个），逐个单独扩写成场景，插在锚点句所在段之后；锚点对不上就插在章尾 3 段之前（保章末）。
  扩写硬约束：不出本拍剧情范围、不提前写下一拍、环境描写≤3句、禁形容词堆砌（不连用修饰语、不堆四字词、不用比喻串），靠动作、物件、对白往来撑字数。
调用：expand(text, outline, need, ask_json, ask_text, clean, count, n=, title=, rules=, cards=, log=) → 新稿或 None。
  ask_json(prompt, tag) -> dict|None；ask_text(prompt, tag) -> str；clean(raw) -> str|None（各书自己的补写段落门）；count(text) -> 字数。"""
import re

PUNCT = re.compile(r"[\s“”\"'‘’，。！？、；：…—\-（）()《》]")
def norm(s): return PUNCT.sub("", s or "")

PILE = re.compile(r"(仿佛|宛如|犹如|好似|恍若)")
FOUR = re.compile(r"(?:[\u4e00-\u9fff]{4}[，、]){3,}")   # 四字词逗号串连三次以上
DEDE = re.compile(r"的[^，。！？“”]{1,5}的[^，。！？“”]{1,5}的")

def piled(piece):
    """形容词堆砌粗检：比喻词>1、四字词串、“的…的…的”连缀≥2 处 → 不收。"""
    return len(PILE.findall(piece)) > 1 or bool(FOUR.search(piece)) or len(DEDE.findall(piece)) >= 2

def beat_prompt(n, title, outline, text, need, cards=""):
    return f"""你是长篇网文的责任编辑。第{n}章《{title}》现稿比要求少约{need}字。不要改稿，先把这一章拆成场景节拍。
把本章细纲和现稿对照，按时间顺序列 4–6 个场景节拍（beat），每拍一个地点、一个小冲突。规则：至少一个冲突型节拍；不能连续两个同类型；最后一拍是本章结尾那场戏（不扩写它，保章末）。
对每拍判断现稿写得怎样：足（已有完整动作和对白往来）/薄（只有一两句交代或一笔带过）/缺（细纲有、现稿没写）。
anchor：从现稿逐字照抄这一拍之前（缺）或这一拍里（薄）的最后一句原文 8–30 字，扩写会插在这句所在段之后；照抄不了就留空。
只输出一个 JSON：{{"beats":[{{"id":1,"type":"冲突|铺垫|揭示|情感|过场","summary":"这一拍发生什么(≤40字)","where":"地点","who":["在场人物"],"conflict":"小冲突/阻碍(≤30字)","state":"足|薄|缺","anchor":"原文句","grow":"薄/缺的拍要补出什么具体内容(≤60字)"}}]}}
{cards}
【本章细纲】\n{outline or '（缺，按现稿已有情节判断）'}
【现稿】\n{text}"""

def flesh_prompt(n, title, beat, nxt, before, after, want, rules=""):
    return f"""你是长篇网文主笔。给第{n}章《{title}》补写一个场景节拍，约{want}到{want + 250}字，只输出要插入的正文段落本身。
【要补写的节拍】{beat.get('summary','')}；地点：{beat.get('where','')}；在场：{'、'.join(beat.get('who') or [])}；小冲突：{beat.get('conflict','')}；要补出：{beat.get('grow','')}
【下一拍（不许提前写，只为衔接）】{(nxt or {}).get('summary', '（章尾，不要改）')}
硬约束：
- 只写本拍范围内的事，不提前引入下一拍的冲突，不改已有情节和结局，不新增人物死伤、升官、兵力变化。
- 环境描写最多3句；不堆形容词：一个名词前最多一个修饰语，不连用四字词，不用“仿佛/宛如/犹如”比喻串；不写总结、感悟、升华。
- 用具体动作、手里的物件、你来我往的对白（有打断、有讨价还价）撑起场景；人物说话有各自口气。
- 前后都要接得上：开头接【插入点之前】最后一句，结尾能自然接到【插入点之后】第一句；人物位置要连续，换地方先写怎么过去的。
- 对白全角“”，旁白不用破折号，不要章头、小标题、说明、英文。
{rules}
【插入点之前（截取）】\n{before[-2500:]}
【插入点之后（截取）】\n{after[:1200]}"""

def _paras(text):
    head, b = (text.split("\n", 1) if text.startswith("# ") and "\n" in text else ("", text))
    sep = "\n\n" if "\n\n" in b.strip() else "\n"
    return head, [p for p in b.split("\n") if p.strip()], sep

def _anchor_idx(paras, anchor, fallback):
    a = norm(anchor)
    if len(a) >= 6:
        for i, p in enumerate(paras):
            if a in norm(p): return i + 1
        for i, p in enumerate(paras):   # 锚点被模型略改：用前 10 字再找一次
            if a[:10] in norm(p): return i + 1
    return fallback

def expand(text, outline, need, ask_json, ask_text, clean, count, n=0, title="", rules="", cards="", log=print, max_beats=3, cap=None):
    """返回扩写后的整章文本（已插入），或 None（节拍表失败/一拍都没收）。cap：字数上限，超了就停。"""
    bs = ask_json(beat_prompt(n, title, outline, text, need, cards), f"beat{n}")
    beats = [b for b in ((bs or {}).get("beats") or []) if isinstance(b, dict)]
    if not (3 <= len(beats) <= 7):
        log(f"第{n}章 beat 扩写：节拍表不合格（{len(beats)}拍），退回旧扩写"); return None
    thin = [i for i, b in enumerate(beats[:-1]) if str(b.get("state", "")).strip() in ("缺", "薄")]
    thin.sort(key=lambda i: 0 if beats[i].get("state") == "缺" else 1)
    thin = sorted(thin[:max_beats])
    if not thin:
        log(f"第{n}章 beat 扩写：模型认为各拍都写足了，选篇幅最短的非末拍补细节")
        thin = [0]
    per = max(300, need // len(thin) + 120)
    got = 0
    for j, i in enumerate(reversed(thin)):   # 从后往前插，前面的锚点位置不受影响
        b = beats[i]; nxt = beats[i + 1] if i + 1 < len(beats) else None
        head, paras, sep = _paras(text)
        k = _anchor_idx(paras, b.get("anchor", ""), max(2, len(paras) - 3))
        k = min(k, max(2, len(paras) - 3))   # 不插进章尾 3 段
        before, after = sep.join(paras[:k]), sep.join(paras[k:])
        raw = ask_text(flesh_prompt(n, title, b, nxt, before, after, per, rules), f"beat{n}_{b.get('id', i)}")
        piece = clean(raw)
        if not piece or count(piece) < 150:
            log(f"第{n}章 beat {b.get('id', i)} 扩写不合格，丢弃"); continue
        if piled(piece):
            log(f"第{n}章 beat {b.get('id', i)} 形容词/比喻堆砌，丢弃"); continue
        piece = sep.join(x.strip() for x in piece.split("\n") if x.strip())
        new = (head + "\n\n" if head and sep == "\n\n" else head + "\n" if head else "") + sep.join(paras[:k] + [piece] + paras[k:]) + "\n"
        if cap and count(new) > cap:
            log(f"第{n}章 beat {b.get('id', i)} 插入后超上限，丢弃"); continue
        text = new; got += 1
        log(f"第{n}章 beat {b.get('id', i)}（{b.get('state')}·{b.get('summary','')[:20]}）补 {count(piece)} 字，插在第{k}段后")
    return text if got else None
