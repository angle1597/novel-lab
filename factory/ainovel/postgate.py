#!/usr/bin/env python3
"""新底座硬闸门（12-10）：引擎出章后逐章检查，不过就按细纲扩写/重写，最多3次；过不了的章移到 output/novel/待精修/，不留在正文。
检查：不计空白字数 2800–4300｜不含“瞬间”｜引号配对（“”数量相等）。走本地中转 127.0.0.1:8787（Gemini Flash-Lite 两 key 轮换）。
用法：python3 postgate.py [章节目录]；输出每章结果到 stdout，并写 runs/postgate.json。退出码 0 恒定，由调用方读 JSON。"""
import glob, json, os, re, sys, urllib.request
D = os.path.dirname(os.path.abspath(__file__)); NOVEL = os.path.join(D, "output/novel")
URL = "http://127.0.0.1:8787/v1/chat/completions"
def wc(t): return len(re.sub(r"\s", "", t))
def issues(t):
    r = []; n = wc(t)
    if n < 2800: r.append(f"字数{n}不足2800")
    if n > 4300: r.append(f"字数{n}超4300")
    if "瞬间" in t: r.append(f"含“瞬间”×{t.count('瞬间')}")
    if t.count("“") != t.count("”"): r.append("引号不配对")
    return r
def ask(p):
    body = {"model": "auto-lite", "temperature": 0.8, "messages": [{"role": "user", "content": p}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer x"})
    return json.loads(urllib.request.urlopen(req, timeout=600).read())["choices"][0]["message"]["content"]
def clean(s):
    s = re.sub(r"^```\w*\n|\n```\s*$", "", s.strip()); return s.replace("瞬间", "刹那").replace('"', "")
def outline_of(n):
    try:
        for o in json.load(open(os.path.join(NOVEL, "outline.json"), encoding="utf-8")):
            if o.get("chapter") == n: return json.dumps(o, ensure_ascii=False)
    except Exception: pass
    return ""
def fix(n, t, why, tries):
    need = "扩写到 3000–3800 字" if any("不足" in w for w in why) else "压缩到 4000 字以内" if any("超" in w for w in why) else "保持长度"
    p = f"""你是番茄男频网文主笔。下面是第{n}章现稿，门禁问题：{'；'.join(why)}。请{need}，输出完整的新章正文（只输出正文，不要解释、标题行可保留）。
硬要求：不计空白 2800–4300 字；全文不出现“瞬间”二字；所有对白用全角引号“”且成对；基本一句一段，叙事段不超50字；
扩写靠具体动作、物件、价格数字、你来我往的对白，禁止总结升华和空泛环境描写；不改变已有情节与结局、不新增人物死伤。
【本章细纲】{outline_of(n)}
【现稿】
{t}"""
    return clean(ask(p))
def main():
    cd = sys.argv[1] if len(sys.argv) > 1 else os.path.join(NOVEL, "chapters")
    pend = os.path.join(NOVEL, "待精修"); res = []
    for f in sorted(glob.glob(os.path.join(cd, "*.md"))):
        n = int(re.search(r"\d+", os.path.basename(f)).group()); t = open(f, encoding="utf-8").read()
        why = issues(t); first = list(why); k = 0
        while why and k < 3:
            k += 1
            try:
                new = fix(n, t, why, k)
                if new and len(new) > 200: t = new
            except Exception as e:
                print(f"第{n}章第{k}次调用失败：{e}", file=sys.stderr)
            why = issues(t)
        ok = not why
        if ok and k: open(f, "w", encoding="utf-8").write(t.rstrip() + "\n")
        if not ok:
            os.makedirs(pend, exist_ok=True); open(os.path.join(pend, os.path.basename(f)), "w", encoding="utf-8").write(t)
            os.remove(f)
        res.append({"n": n, "pass": ok, "tries": k, "first": first, "left": why, "chars": wc(t)})
        print(res[-1], flush=True)
    os.makedirs(os.path.join(D, "runs"), exist_ok=True)
    json.dump(res, open(os.path.join(D, "runs/postgate.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
main()
