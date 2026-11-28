#!/usr/bin/env python3
"""汇总一个引擎的产出：章节字数、段长、对话比、AI味体检、请求数/429/token、耗时。用法: metrics.py <engine>"""
import sys, os, re, json, glob, subprocess, statistics, shutil
E = sys.argv[1]; RUN = f"runs/{E}"; RES = f"results/{E}"
os.makedirs(f"{RES}/chapters", exist_ok=True); os.makedirs(f"{RES}/setting", exist_ok=True)
nat = lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", os.path.basename(p))]
chs = sorted([p for p in glob.glob(f"{RUN}/**/output/novel/chapters/*", recursive=True) if p.endswith((".md", ".txt"))], key=nat)
for p in glob.glob(f"{RUN}/**/output/novel/*", recursive=True):
    if os.path.isfile(p) and os.path.getsize(p) < 400_000 and re.search(r"(premise|outline|character|world|compass|book|foundation|rules)", os.path.basename(p), re.I):
        shutil.copy(p, f"{RES}/setting/")
han = lambda s: len(re.findall(r"[\u4e00-\u9fff]", s))
rows = []
for i, p in enumerate(chs, 1):
    t = open(p, encoding="utf-8", errors="ignore").read()
    dst = f"{RES}/chapters/{i:03d}_{os.path.basename(p)}"; shutil.copy(p, dst)
    body = "\n".join(l for l in t.splitlines() if not l.startswith("#"))
    paras = [l.strip() for l in body.splitlines() if l.strip()]
    pl = [han(x) for x in paras if han(x) > 0]
    dia = "".join(re.findall(r"[“「]([^”」]*)[”」]", body))
    dlines = sum(1 for x in paras if re.match(r"^[“「]", x) or re.search(r"[：:]\s*[“「]", x))
    chk = subprocess.run(["bash", "work/check_chapter.sh", dst], capture_output=True, text=True).stdout
    summ = re.search(r"汇总: (.*)", chk); idx = re.search(r"index=(\S+)", chk); sl = re.search(r"sloptrim_score=(\S+)", chk)
    pat = re.search(r"patterns=(\d+)", chk)
    rows.append({"file": os.path.basename(p), "han": han(body), "chars": len(body), "paras": len(paras),
                 "para_mean": round(statistics.mean(pl), 1) if pl else 0, "para_median": statistics.median(pl) if pl else 0,
                 "para_max": max(pl) if pl else 0, "dialogue_ratio": round(han(dia) / max(1, han(body)), 3), "dialogue_paras": dlines,
                 "humanizer_index": idx.group(1) if idx else None, "sloptrim_score": sl.group(1) if sl else None,
                 "check_summary": summ.group(1) if summ else None, "check_pass": "总判定：通过" in chk})
    open(f"{RES}/chapters/{i:03d}.check.txt", "w").write(chk)
led = []
if os.path.exists(f"{RES}/ledger.jsonl"):
    led = [json.loads(l) for l in open(f"{RES}/ledger.jsonl") if l.strip()]
by = {}
for r in led:
    k = r.get("model") or "?"; b = by.setdefault(k, {"ok": 0, "fail": 0, "in": 0, "out": 0})
    b["ok" if r["ok"] else "fail"] += 1; b["in"] += r.get("in") or 0; b["out"] += r.get("out") or 0
st = json.load(open(f"{RES}/status.json")) if os.path.exists(f"{RES}/status.json") else {}
first = ""
if chs:
    t = open(chs[0], encoding="utf-8", errors="ignore").read()
    body = "\n".join(l for l in t.splitlines() if not l.startswith("#")).strip()
    n = 0; out = []
    for ch in body:
        out.append(ch); n += 1 if "\u4e00" <= ch <= "\u9fff" or ch.isalnum() else 0
        if n >= 300: break
    first = "".join(out)
m = {"engine": E, "status": st, "chapters": rows, "chapter_count": len(rows),
     "requests": {"total": len(led), "ok": sum(r["ok"] for r in led), "fail": sum(not r["ok"] for r in led),
                  "rate_limited": sum(1 for r in led if r.get("err") and ("429" in r["err"] or "RateLimit" in r["err"])),
                  "by_model": by},
     "ch1_first300": first}
json.dump(m, open(f"{RES}/metrics.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: m[k] for k in ["chapter_count", "requests", "status"]}, ensure_ascii=False))
for r in rows: print(r["file"], r["han"], r["para_mean"], r["dialogue_ratio"], r["check_summary"])
