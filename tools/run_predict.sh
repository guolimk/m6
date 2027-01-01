#!/usr/bin/env bash
# 功能1: 先跑预测 —— 指定"后面 N 期"的 yaml 数据文件路径, 输出四档位预测集合。
#
# 用法:
#   tools/run_predict.sh <新期yaml> [--start A --end B] [--prev-train <上批yaml> --prev-labels <上批conf>]
# 示例:
#   tools/run_predict.sh logs/268-277.yaml
#   tools/run_predict.sh logs/278-287.yaml --prev-train logs/268-277.yaml --prev-labels logs/268-277.conf
#
# 说明: 默认用 208-257 为基线、258-267 为回流训练集; 传入 --prev-train/--prev-labels 可切换为"上一批"。
#       --start/--end 缺省时自动取新期文件中的最小/最大期号。
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 1 ]; then
  echo "用法: run_predict.sh <新期yaml数据文件路径> [--start A --end B] [--prev-train 上批yaml --prev-labels 上批conf]" >&2
  exit 2
fi
NEW="$1"; shift
exec "$DIR/run.sh" predict --log "$NEW" "$@"
