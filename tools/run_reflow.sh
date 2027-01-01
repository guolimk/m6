#!/usr/bin/env bash
# 功能3: 回流重训 + 回流重验 + 归因 —— 用新批次真值回流,
#        对比'预测时(冻结)'与'回流后(在线)'的档位命中, 展示 失败->成功 归因、重训覆盖率/重校准变化与经验总结。
#
# 用法:
#   tools/run_reflow.sh <新期yaml> <新期conf> [--prev-train <上批yaml> --prev-labels <上批conf>]
# 示例:
#   tools/run_reflow.sh logs/268-277.yaml logs/268-277.conf
#   # 新批次紧接基线(上一批就是基线)时, 禁用默认回流的"上一批":
#   PREV_FEATS=none PREV_LABELS=none tools/run_reflow.sh logs/258-267.yaml logs/258-267.conf
#
# 解读: ↑=失败→成功(回流补入), ↓=成功→失败(漂移), ✓/✗=冻结与在线一致。
set -eu
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 2 ]; then
  echo "用法: run_reflow.sh <新期yaml> <新期conf> [--prev-train 上批yaml --prev-labels 上批conf]" >&2
  exit 2
fi
YAML="$1"; CONF="$2"; shift 2
exec "$DIR/run.sh" reflow --log "$YAML" --new-labels "$CONF" "$@"
