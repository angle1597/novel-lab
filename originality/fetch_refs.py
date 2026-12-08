"""抓取竞品公开可读的前若干章（番茄网页版免登录可读部分），只生成比对指纹。

- 原文只落在 originality/refs_raw/（已 .gitignore，不进仓库、不进正文），用于本地/CI 比对；
- 仓库里只提交 refs/fp_<key>.json：13字/8字片段的哈希 + 句级4字片段哈希 + 章名 + 简介（简介是作品页公开宣传语，用于结构层对照）。
- 番茄正文用私用区字体混淆，解码表 charset.json 来自开源项目 ying-ck/fanqienovel-downloader（src/charset.json）。
用法：python3 originality/fetch_refs.py [--chapters 10] [--only key]
"""
import argparse, json, os, re, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
import fingerprint as FP

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "refs_raw"); OUT = os.path.join(HERE, "refs")
CS_URL = "https://raw.githubusercontent.com/ying-ck/fanqienovel-downloader/main/src/charset.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}

def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:
            err = e; time.sleep(3 + 3 * i)
    raise RuntimeError(f"抓取失败 {url}: {err}")

def charset():
    p = os.path.join(RAW, "charset.json")
    if not os.path.exists(p):
        os.makedirs(RAW, exist_ok=True); open(p, "w", encoding="utf-8").write(get(CS_URL))
    return json.load(open(p, encoding="utf-8-sig"))

def decode(t, cs):
    a, b = 58344, 58715
    return "".join(cs[0][ord(c) - a] if a <= ord(c) <= b and cs[0][ord(c) - a] != "?" else c for c in t)

def fanqie(book_id, n, cs):
    page = get(f"https://fanqienovel.com/page/{book_id}")
    m = re.search(r'"abstract":"(.*?)","', page)
    abstract = json.loads('"' + m.group(1) + '"') if m else ""
    # 目录：reader 链接按出现顺序，去重
    ids, seen = [], set()
    for cid in re.findall(r'/reader/(\d+)', page):
        if cid not in seen: seen.add(cid); ids.append(cid)
    titles = re.findall(r'<a[^>]+href="/reader/\d+"[^>]*>([^<]{1,60})</a>', page)
    chs = []
    for cid in ids[:n + 2]:
        h = get(f"https://fanqienovel.com/reader/{cid}")
        mt = re.search(r'"title":"(第[^"]{0,40}?)"', h)
        mc = re.search(r'"content":"(.*?)","', h)
        if not mc: continue
        body = decode(json.loads('"' + mc.group(1) + '"'), cs)
        body = re.sub(r"<[^>]+>", "\n", body); body = re.sub(r"\n{2,}", "\n", body).strip()
        title = json.loads('"' + mt.group(1) + '"') if mt else ""
        if not title.startswith("第") or len(body) < 500: continue   # 跳过“作品相关/最新章节”等
        chs.append({"title": title, "text": body})
        if len(chs) >= n: break
        time.sleep(1.5)
    return abstract, titles, chs

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--chapters", type=int, default=10); ap.add_argument("--only")
    a = ap.parse_args()
    comp = json.load(open(os.path.join(HERE, "competitors.json"), encoding="utf-8"))
    cs = charset(); os.makedirs(OUT, exist_ok=True); bad = []
    for book, items in comp.items():
        for it in items:
            if a.only and it["key"] != a.only: continue
            if it.get("source") != "fanqie":
                print(f"[skip] {it['title']}：{it.get('source')} 无免登录正文，只用简介/章名做结构层"); continue
            try:
                abstract, titles, chs = fanqie(it["id"], a.chapters, cs)
            except Exception as e:
                bad.append(f"{it['title']}: {e}"); continue
            if not chs: bad.append(f"{it['title']}: 0 章可读"); continue
            d = os.path.join(RAW, it["key"]); os.makedirs(d, exist_ok=True)
            for i, c in enumerate(chs, 1):
                open(os.path.join(d, f"{i:03d}.txt"), "w", encoding="utf-8").write(f"# {c['title']}\n{c['text']}\n")
            fp = FP.build_ref(it, abstract, titles, chs)
            json.dump(fp, open(os.path.join(OUT, f"fp_{it['key']}.json"), "w", encoding="utf-8"), ensure_ascii=False)
            print(f"[ok] {it['title']}：{len(chs)} 章，{sum(len(c['text']) for c in chs)} 字 → 指纹 {len(fp['ngram13'])} 段")
    if bad:
        print("抓取失败：\n" + "\n".join(bad)); sys.exit(1)

if __name__ == "__main__":
    main()
