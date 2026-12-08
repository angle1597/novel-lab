#!/usr/bin/env bash
# 用法: bash work/check_chapter.sh <章节文件>
F="$(realpath "$1")"; B="$(dirname "$(realpath "$0")")/../book.json"; MINC=$(python3 -c "import json;print(json.load(open('$B'))['chars_hard_min'])"); MAXC=$(python3 -c "import json;print(json.load(open('$B'))['chars_hard_max'])"); R="$(dirname "$(realpath "$0")")/../../refs"; W="$(dirname "$(realpath "$0")")"
echo "===== 1. oh-story 句式扫描"; node "$R/oh-story-claudecode/skills/story-deslop/scripts/check-ai-patterns.js" --check --mode=long "$F"; A=$?
echo "===== 2. oh-story 退化扫描"; node "$R/oh-story-claudecode/skills/story-deslop/scripts/check-degeneration.js" --check --fail-on=blocking "$F"; B=$?
echo "===== 3. general-novel 7Gate 闸口"; python3 "$R/general-novel-skill/scripts/check_text.py" "$F" --min-chars $MINC --max-chars $MAXC | tail -25; C=${PIPESTATUS[0]}
echo "===== 4. humanizer 去味指数（≥90 过）"; IDX=$(node "$R/humanizer-novel/engine/cli.js" "$F" --model claude | python3 -c "import sys,json;print(json.load(sys.stdin)['index'])"); echo "index=$IDX"
echo "===== 5. 自制扫描"; python3 "$W/custom_scan.py" "$F"; E=$?
echo "===== 6. sloptrim-zh detect_zh（Apache-2.0；ai_tell_score ≤20 即 clean 过）"
SJ=$(python3 "$R/sloptrim-zh/scripts/detect_zh.py" "$F" 2>/dev/null)
SL=$(echo "$SJ" | python3 -c "import sys,json
try: d=json.load(sys.stdin)
except Exception: print(-1); sys.exit()
m=d.get('_metrics',{})
for k,v in d.items():
    if k!='_metrics' and isinstance(v,dict): print('SLOPTRIM\t'+k+'\t'+json.dumps(v,ensure_ascii=False),file=sys.stderr)
print(m.get('ai_tell_score',-1))" 2>&1 >/dev/null; echo "$SJ" | python3 -c "import sys,json
try: print(json.load(sys.stdin)['_metrics']['ai_tell_score'])
except Exception: print(-1)")
echo "$SL" | grep '^SLOPTRIM' ; S=$(echo "$SL" | tail -1); echo "sloptrim_score=$S"
echo "===== 汇总: patterns=$A degeneration=$B gate=$C index=$IDX custom=$E sloptrim=$S"
[ $B -eq 0 ] && [ $C -eq 0 ] && [ $E -eq 0 ] && [ "${IDX:-0}" -ge 90 ] && [ "${S:--1}" -ge 0 ] && [ "${S:-99}" -le 20 ] && echo "总判定：通过" || echo "总判定：未通过"
