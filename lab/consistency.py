#!/usr/bin/env python3
"""一次评审调用（judge 组 = glm-4.7-flash）：设定一致性 + 简报遵从度。用法: consistency.py <engine>"""
import sys, os, json, glob, urllib.request, re
E = sys.argv[1]; RES = f"results/{E}"
chs = sorted(glob.glob(f"{RES}/chapters/[0-9][0-9][0-9]_*"))[:3]
if not chs: json.dump({"error": "没有章节"}, open(f"{RES}/consistency.json", "w")); sys.exit()
st = ""
for p in sorted(glob.glob(f"{RES}/setting/*")):
    st += f"\n### {os.path.basename(p)}\n" + open(p, encoding="utf-8", errors="ignore").read()[:12000]
st = st[:30000]
txt = "".join(f"\n\n=== 第{i}章 ===\n" + open(p, encoding="utf-8").read()[:9000] for i, p in enumerate(chs, 1))
brief = open("lab/prompt.md", encoding="utf-8").read()
q = f"""你是严格的网文编辑。下面是创作合同、引擎自己生成的设定/大纲、以及前三章正文。
请只输出一个 JSON 对象，字段：
"consistency_score"(1-10，正文与设定、规则、人物前后是否一致),
"issues"(数组，每项 {{"type":"设定矛盾|规则矛盾|人物OOC|时间线|设定没落地|其他","evidence":"引用原文≤60字","where":"第N章"}}，最多8项),
"golden3": {{"ch1_incident_within_300":true/false,"named_chars_le3":true/false,"named_chars":["…"],"cliffhanger_each":[true/false,true/false,true/false]}},
"dialogue_conflict_scene_each":[true/false,true/false,true/false],
"padding_suspected":[true/false,true/false,true/false],
"rules_horror_fit": 1-10, "overall_readability": 1-10, "one_line_verdict":"≤40字"

【创作合同】
{brief}

【引擎设定/大纲（节选）】
{st}

【正文】
{txt}"""
req = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions",
    data=json.dumps({"model": "judge", "messages": [{"role": "user", "content": q}], "temperature": 0.2, "max_tokens": 4000}).encode(),
    headers={"Authorization": "Bearer sk-local-only", "Content-Type": "application/json"})
try:
    r = json.load(urllib.request.urlopen(req, timeout=900))
    c = r["choices"][0]["message"]["content"]; mm = re.search(r"\{.*\}", c, re.S)
    out = json.loads(mm.group(0)) if mm else {"raw": c}
    out["_judge_model"] = r.get("model")
except Exception as e:
    out = {"error": str(e)[:300]}
json.dump(out, open(f"{RES}/consistency.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False)[:1500])
