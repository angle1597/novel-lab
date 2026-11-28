#!/usr/bin/env bash
# 无人值守跑一个引擎到第3章（或到时限）。用法: run_engine.sh <ainovel|studio> <时限分钟>
# 全程不人工干预；本脚本只做“启动 / 续跑同一条命令 / 到第3章停”，这三件事算引擎自身的无人值守能力。
set -u
E=$1; LIMIT=$(( $2 * 60 )); ROOT=$GITHUB_WORKSPACE; WD=$ROOT/runs/$E; RES=$ROOT/results/$E
mkdir -p "$WD" "$RES" /tmp/bin; cd "$WD"; cp "$ROOT/lab/prompt.md" prompt.md
T0=$(date +%s); reason=""; calls=0; fails=0
nch() { find . -path '*output/novel/chapters/*' \( -name '*.md' -o -name '*.txt' \) 2>/dev/null | wc -l; }
left() { echo $(( LIMIT - ($(date +%s) - T0) )); }
log() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a "$RES/driver.log"; }
if [ "$E" = ainovel ]; then
  ainovel-cli --headless --prompt-file prompt.md > "$RES/stream.txt" 2> "$RES/events.log" &
  PID=$!; calls=1
  while kill -0 $PID 2>/dev/null; do
    n=$(nch); [ "$n" -ge 3 ] && { reason="reached_3_chapters"; log "第3章已落盘，停引擎"; kill -INT $PID; sleep 30; kill -9 $PID 2>/dev/null; break; }
    [ "$(left)" -le 0 ] && { reason="time_limit"; log "到时限，停引擎（已有 $n 章）"; kill -INT $PID; sleep 30; kill -9 $PID 2>/dev/null; break; }
    sleep 30
  done
  wait $PID 2>/dev/null; rc=$?; [ -z "$reason" ] && { reason="engine_exited rc=$rc"; log "引擎自行退出 rc=$rc，已有 $(nch) 章"; }
else
  novel-studio --check > "$RES/check.log" 2>&1; log "--check rc=$?"
  log "开书：--pipeline --new-novel"
  timeout $(left) novel-studio --pipeline --new-novel --prompt-file prompt.md >> "$RES/stream.txt" 2>> "$RES/events.log"; rc=$?; calls=1
  log "开书命令 rc=$rc 章数=$(nch)"
  last=$(nch); stuck=0
  while [ "$(nch)" -lt 3 ]; do
    [ "$(left)" -le 60 ] && { reason="time_limit"; break; }
    DIR=$(ls -d data/runs/*/ 2>/dev/null | head -1)
    [ -z "$DIR" ] && { reason="no_run_dir rc=$rc"; log "没有生成书目目录，停止"; break; }
    timeout $(left) novel-studio --pipeline --dir "${DIR%/}" >> "$RES/stream.txt" 2>> "$RES/events.log"; rc=$?; calls=$((calls+1))
    [ $rc -ne 0 ] && fails=$((fails+1))
    n=$(nch); log "续跑第 $calls 次 rc=$rc 章数=$n"
    if [ "$n" -gt "$last" ]; then stuck=0; last=$n; else stuck=$((stuck+1)); fi
    # 同一处连续 4 次续跑无新章且都失败 → 判定卡死（正常情况下几次续跑才出一章：规划/预演/封存/渲染各占一次）
    [ $stuck -ge 8 ] && { reason="stuck_8_resumes"; log "连续 8 次续跑没有新章，判卡死"; novel-studio --diag --dir "${DIR%/}" > "$RES/diag.log" 2>&1; break; }
    [ $rc -ne 0 ] && [ $fails -ge 6 ] && [ $stuck -ge 4 ] && { reason="repeated_errors"; log "反复报错，停止"; novel-studio --diag --dir "${DIR%/}" > "$RES/diag.log" 2>&1; break; }
  done
  [ -z "$reason" ] && reason="reached_3_chapters"
fi
python3 - "$RES/status.json" <<PY
import json,sys; json.dump({"engine":"$E","exit_reason":"$reason","elapsed_min":round(($(date +%s)-$T0)/60,1),"chapters_on_disk":$(nch),"driver_invocations":$calls,"failed_invocations":$fails,"human_interventions":0},open(sys.argv[1],"w"),ensure_ascii=False)
PY
log "结束：$reason，$(nch) 章，用时 $(( ($(date +%s)-T0)/60 )) 分钟"
