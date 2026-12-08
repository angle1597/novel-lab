"""写作提示词的原创性注入（只读）：禁区 + 多章复用描写 + 本章待修句子。
用法（work/ 下的脚本）：
    sys.path.insert(0, os.path.join(<仓库根>, "originality")); import prompt_hook as OH
    OH.block("wuye")            # 禁区 + 复用描写，放进所有写作/修稿提示词
    OH.chapter_note("wuye", 84)  # 第84章若在原创性待修队列，返回必须换写法的句子，否则 ""
禁区文件缺失直接报错（失败显性）；待修队列文件还没生成（首次扫描前）时返回空。"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))

def _queue(book):
    p = os.path.join(HERE, "state", f"queue_{book}.json")
    if not os.path.exists(p): return {}
    return json.load(open(p, encoding="utf-8"))

def block(book):
    txt = open(os.path.join(HERE, f"禁区.{book}.md"), encoding="utf-8").read().strip()
    reused = _queue(book).get("reused", [])[:12]
    if reused:
        txt += "\n- 下面这些描写已在多章逐字重复。物象和口癖本身可以保留，但不得再逐字照抄这些句子，换新的写法：" + "；".join(f"“{s}”" for s in reused)
    return txt

def chapter_note(book, n):
    q = _queue(book).get("chapters", {}).get(str(n))
    if not q: return ""
    lines = "\n".join(f"- {s}" for s in q.get("rewrite", [])[:12])
    return (f"【原创性审查：本章上一稿{'；'.join(q.get('why', []))}。重写时下列句子/段落必须整体换成新的写法和新的细节，不得保留原句】\n" + lines).strip()
