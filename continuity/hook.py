"""连贯性审查 → 两书复核/修稿流程的接口（只读）。仿 originality/prompt_hook.py。
用法（work/ 下的脚本）：
    sys.path.insert(0, os.path.join(<仓库根>, "continuity")); import hook as CH
    CH.chapters("datang")       # 连贯性修稿队列里的章号（升序）
    CH.note("datang", 84)       # 第84章的问题单文字（带逐字原文和改法），放进修稿提示词；不在队列返回 ""
    CH.issues("datang", 84)     # 同上，结构化列表 [{type, desc, quote, how}]
    CH.sig("datang", 84)        # 本章问题单指纹：重新审查后问题变了指纹就变（复核据此判断这一版是否处理过）
队列文件 continuity/state/queue_<书>.json 由 continuity/check.py 生成；还没生成时返回空。"""
import hashlib, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_TRIES = 2   # 每章同一版问题单最多按连贯性修 2 次，防死循环

def _queue(book):
    p = os.path.join(HERE, "state", f"queue_{book}.json")
    if not os.path.exists(p): return {}
    return json.load(open(p, encoding="utf-8"))

def chapters(book):
    return sorted(int(k) for k in _queue(book).get("chapters", {}))

def issues(book, n):
    return list((_queue(book).get("chapters", {}).get(str(n)) or {}).get("issues", []))

def note(book, n):
    L = issues(book, n)
    if not L: return ""
    lines = "\n".join(f"- [{x.get('type','')}] {x.get('desc','')}；原文：“{x.get('quote','')}”；改法：{x.get('how','')}" for x in L)
    return "【连贯性审查：本章与前文矛盾或读不通，下列问题必须改掉（只改相关句段，剧情主线不变，改完不得再与前文矛盾）】\n" + lines

def sig(book, n):
    L = issues(book, n)
    if not L: return ""
    return hashlib.md5(json.dumps([[x.get("type"), x.get("quote")] for x in L], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
