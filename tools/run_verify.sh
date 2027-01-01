#!/usr/bin/env bash
# 功能2: 开奖后核验 —— 指定"预测 N 期的各自命中号码 conf 文件"。
#
# 用法:
#   tools/run_verify.sh <待测yaml> <待测conf> [--conf 基线conf --train 基线yaml]
# 示例:
#   tools/run_verify.sh logs/268-277.yaml logs/268-277.conf
#
# 退出码: 0=回滚判定无异常; 1=触发扩池/回退基线 (见输出末尾【P7 回滚判定】)。
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 2 ]; then
  echo "用法: run_verify.sh <待测yaml> <待测conf> [--conf 基线conf --train 基线yaml]" >&2
  exit 2
fi
YAML="$1"; CONF="$2"; shift 2
exec "$DIR/run.sh" verify --log "$YAML" --new-labels "$CONF" "$@"
