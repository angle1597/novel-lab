#!/usr/bin/env python3
"""全厂进度总表（2026-12-09 学 Gas Town/Taskplane：状态放文件，Hark 只读这一份）。
仓库根运行：python3 tools/status_md.py > STATUS.md。只读不写别的文件，任何书出错就在表里写“读取失败”并返回非零。"""
import json, os, re, subprocess, sys, time, glob
bad = 0
def sh(c):
    return subprocess.run(c, shell=True, capture_output=True, text=True).stdout.strip()
def kv(c):
    return dict(l.split("=", 1) for l in sh(c).splitlines() if "=" in l)
def scan(book):
    fs = sorted(glob.glob(f"{book}/novel/chapters/*.md"))
    sj = q = 0
    for f in fs:
        t = open(f, encoding="utf-8").read()
        sj += t.count("瞬间")
        if t.count("“") != t.count("”"): q += 1
    return len(fs), sj, q
def age(book):
    t = sh(f'git log -1 --format=%ct -E --grep="第[0-9]+章|复核第" -- {book}')
    return f"{(int(time.time())-int(t))//60} 分钟前" if t else "无"
st = {}
try: st = json.load(open("ops/status.json", encoding="utf-8")).get("pipelines", {})
except Exception: pass
def pstate(*names):
    return "；".join(f"{n}:{st[n].get('state')}{'(卡)' if st[n].get('stuck') else ''}" for n in names if n in st) or "未知"
rows = []
for book, title, pipes in [("datang", "大唐", ("datang-main",)), ("wuye", "诡异小区", ("wuye", "wuye-review")), ("qiusheng", "游乐园", ("qiusheng",))]:
    try:
        n, sj, q = scan(book)
        if book == "datang":
            fix = sum(1 for l in open("datang/work/review/待重修.txt", encoding="utf-8") if l.startswith("第")); extra = ""
        elif book == "wuye":
            d = json.load(open("wuye/work/review/fixq.json", encoding="utf-8")); fix = sum(1 for v in d.values() if not v.get("done"))
            s = kv("python3 wuye/work/queue_status.py --github"); extra = f"stuck={s.get('stuck','?')}"
        else:
            s = kv("python3 qiusheng/work/status.py --github"); fix = s.get("hold", "?")
            extra = f"闸门={'开' if s.get('write_enabled')=='1' else '关'} 细纲缺卷={s.get('ovols')}"
        stop = "STOP " if os.path.exists(f"{book}/STOP") else ""
        rows.append(f"| {title} | {n} | {fix} | {sj} | {q} | {age(book)} | {stop}{pstate(*pipes)} {extra} |")
    except Exception as e:
        bad = 1; rows.append(f"| {title} | 读取失败：{type(e).__name__} {e} | | | | | |")
fc = glob.glob("factory/ainovel/output/novel/chapters/*.md")
print(f"# 全厂进度总表（{time.strftime('%Y-%m-%d %H:%M', time.gmtime(time.time()+8*3600))} 北京时间，watchdog 生成）\n")
print("| 书 | 已有章 | 待修 | “瞬间”次数 | 引号不配对章 | 上次出章 | 车道状态 |\n|---|---|---|---|---|---|---|")
print("\n".join(rows))
print(f"\n新底座试跑（factory/ainovel）：{len(fc)} 章；最近卡死记录见 ops/stall_log.md，告警见 watchdog/alerts.md。")
sys.exit(bad)
