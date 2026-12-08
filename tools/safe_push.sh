#!/usr/bin/env bash
# 所有写仓库的工作流/脚本共用的安全推送：fetch+rebase 重试（默认5次），冲突按文件归属自动解，失败显性退出码1。
# 用法：bash tools/safe_push.sh [-m 提交说明] [-o 本job自己的路径或glob]... [-- 要提交的路径...]
# 详细规则见 tools/safe_push.py 文件头。
set -euo pipefail
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/safe_push.py" "$@"
