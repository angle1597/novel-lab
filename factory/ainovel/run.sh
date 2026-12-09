#!/usr/bin/env bash
# 新底座一轮：在 factory/ainovel 目录跑 ainovel-cli headless（有存档就断点续写），写到 TARGET 章或到时间就停，
# 每 20 分钟把 output/ 和 runs/ 提交推送。失败显性：没新章、卡住（STALL_MIN 分钟没新章）、进程异常退出 → 退出码 1。
# 环境：TARGET（目标总章数）BUDGET_MIN（本轮最长分钟）STALL_MIN  RUN_ID；从仓库根目录调用：bash factory/ainovel/run.sh
set -euo pipefail
ROOT=$(pwd); D="$ROOT/factory/ainovel"; cd "$D"
TARGET=${TARGET:-3}; BUDGET_MIN=${BUDGET_MIN:-320}; STALL_MIN=${STALL_MIN:-75}; RUN_ID=${RUN_ID:-local}
LOG="$D/runs/$RUN_ID.md"; mkdir -p runs
now(){ TZ=Asia/Shanghai date '+%m-%d %H:%M'; }
count(){ { find output/novel/chapters -maxdepth 1 -name "*.md" 2>/dev/null || :; } | wc -l | tr -d " "; }
secret_guard(){
  for v in GEMINI_API_KEY GEMINI_API_KEY_2 GROQ_API_KEY ZAI_API_KEY; do
    x="${!v:-}"; [ -z "$x" ] && continue
    if grep -rqF -- "$x" output runs 2>/dev/null; then echo "::error::产物里出现了 $v 的明文，拒绝提交"; exit 1; fi
  done
}
save(){
  secret_guard; local c; c=$(count)
  (cd "$ROOT" && bash tools/safe_push.sh -m "factory/ainovel: ${c}章（$1）" -o factory/ainovel -- factory/ainovel/output factory/ainovel/runs)
}
q429(){ grep -c "HTTP 429" output/novel/logs/headless.log 2>/dev/null || :; }
last429(){ grep "HTTP 429" output/novel/logs/headless.log 2>/dev/null | tail -1 | grep -oE "^time=[^l]*" | sed 's/time=//' || true; }

rm -f output/novel/.ainovel.lock
START_N=$(count); T0=$(date +%s)
if [ -f output/novel/meta/run.json ]; then MODE=续写; ARGS=(--headless); else MODE=开书; ARGS=(--headless --prompt-file prompt.txt); fi
echo "# 轮次 $RUN_ID（$MODE，目标 $TARGET 章）" > "$LOG"
echo "- 开始 $(now) 北京时间，已有 $START_N 章" >> "$LOG"
"$D/bin/ainovel-cli" "${ARGS[@]}" </dev/null > runs/stdout.tmp 2> runs/stderr.tmp &
PID=$!
last_n=$START_N; last_t=$(date +%s); last_save=$(date +%s); why=""
while kill -0 $PID 2>/dev/null; do
  sleep 30
  n=$(count); t=$(date +%s)
  if [ "$n" != "$last_n" ]; then echo "- $(now) 第 $n 章落盘（累计429 $(q429) 次）" >> "$LOG"; last_n=$n; last_t=$t; fi
  if [ "$n" -ge "$TARGET" ]; then why="到目标${TARGET}章"; break; fi
  if [ $((t - T0)) -ge $((BUDGET_MIN * 60)) ]; then why="到本轮时限${BUDGET_MIN}分钟"; break; fi
  if [ $((t - last_t)) -ge $((STALL_MIN * 60)) ]; then why="卡住：${STALL_MIN}分钟没有新章"; break; fi
  if [ $((t - last_save)) -ge 1200 ]; then save "进行中"; last_save=$t; fi
done
RC=0
if kill -0 $PID 2>/dev/null; then
  kill -INT $PID; for i in $(seq 1 60); do kill -0 $PID 2>/dev/null || break; sleep 1; done
  kill -0 $PID 2>/dev/null && kill -KILL $PID; wait $PID 2>/dev/null || true
else
  wait $PID || RC=$?; why="${why:-引擎自己退出（退出码 $RC）}"
fi
rm -f output/novel/.ainovel.lock
N=$(count); MIN=$(( ($(date +%s) - T0) / 60 ))
{
  echo "- 结束 $(now)：$why；本轮新增 $((N - START_N)) 章，共 $N 章，用时 $MIN 分钟，速度 $(python3 -c "print(round(($N-$START_N)*60/max($MIN,1),2))") 章/小时"
  echo "- headless.log 累计：429 $(q429) 次，最后一次 429：$(last429)；重试 $(grep -c '重试' output/novel/logs/headless.log 2>/dev/null || true) 次"
  echo "- stderr 末尾："; echo '```'; tail -n 15 runs/stderr.tmp | cut -c1-300; echo '```'
} >> "$LOG"
cat "$LOG" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
rm -f runs/stdout.tmp runs/stderr.tmp
save "$why"
echo "chapters=$N" >> "${GITHUB_OUTPUT:-/dev/null}"
if [ "$N" -le "$START_N" ]; then echo "::error::本轮没有新章（$why）"; exit 1; fi
case "$why" in 卡住*) echo "::error::$why"; exit 1;; esac
if [ "$RC" != 0 ]; then echo "::error::引擎异常退出 $RC"; exit 1; fi
