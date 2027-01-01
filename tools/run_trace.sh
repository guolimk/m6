#!/usr/bin/env bash
# 功能4: 单期跟踪分析 —— 对某一期展示各档位命中/未命中、各模型名次、成功/失败路径与因素。
#
# 用法:
#   tools/run_trace.sh <期号> [--mode frozen|online] [--log <yaml> --new-labels <conf>]
#                       [--prev-train <上批yaml> --prev-labels <上批conf>]
# 示例:
#   tools/run_trace.sh 261 --log logs/258-267.yaml --new-labels logs/258-267.conf
#   tools/run_trace.sh 261 --mode frozen            # 用预测时视角(仅历史已知)复盘
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 1 ]; then
  echo "用法: run_trace.sh <期号> [--mode frozen|online] [--log <yaml> --new-labels <conf>]" >&2
  exit 2
fi
P="$1"; shift
exec "$DIR/run.sh" trace --period "$P" "$@"
