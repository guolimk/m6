#!/usr/bin/env bash
# 命中码候选池 —— 统一入口 (predict / verify / reflow / trace)
#
# 用法:
#   tools/run.sh predict --log <新期yaml> [--start A --end B] [额外参数...]
#   tools/run.sh verify  --log <待测yaml> --new-labels <待测conf> [额外参数...]
#   tools/run.sh reflow  --log <新期yaml> --new-labels <新期conf> [额外参数...]
#   tools/run.sh trace   --period <期号> [--mode frozen|online] [--log <yaml> --new-labels <conf>]
#
# 默认路径/参数可用环境变量覆盖:
#   BASE_FEATS  BASE_LABELS  PREV_FEATS  PREV_LABELS  TIERS  FUSE_W  MIN_TRAIN
#   置 PREV_FEATS=none / PREV_LABELS=none 可禁用"上一批复流训练集"(例如新批次自身是第一批更新时)。
set -eu

DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$DIR/.." && pwd)"
PY="$DIR/pool_forecast.py"

BASE_FEATS="${BASE_FEATS:-$ROOT/logs/208-257.yaml}"
BASE_LABELS="${BASE_LABELS:-$ROOT/logs/period_hl.conf}"
PREV_FEATS="${PREV_FEATS:-$ROOT/logs/258-267.yaml}"
PREV_LABELS="${PREV_LABELS:-$ROOT/logs/258-267.conf}"
TIERS="${TIERS:-2,5,10,15}"
FUSE_W="${FUSE_W:-0.5}"
MIN_TRAIN="${MIN_TRAIN:-25}"

CMD="${1:-}"
if [ $# -gt 0 ]; then shift; fi

# 上一批(可回流)的历史: 文件存在才拼接; 置 none 则禁用
prev_opts=""
if [ "$PREV_FEATS" != "none" ] && [ -f "$PREV_FEATS" ]; then
  prev_opts="$prev_opts --extra-train $PREV_FEATS"
fi
if [ "$PREV_LABELS" != "none" ] && [ -f "$PREV_LABELS" ]; then
  prev_opts="$prev_opts --extra-labels $PREV_LABELS"
fi

case "$CMD" in
  predict)
    exec python3 "$PY" predict --train "$BASE_FEATS" --conf "$BASE_LABELS" \
      $prev_opts --tiers "$TIERS" --fuse-w "$FUSE_W" "$@" ;;
  verify)
    exec python3 "$PY" verify --conf "$BASE_LABELS" --train "$BASE_FEATS" \
      --tiers "$TIERS" --fuse-w "$FUSE_W" --min-train "$MIN_TRAIN" "$@" ;;
  reflow)
    exec python3 "$PY" reflow --conf "$BASE_LABELS" --train "$BASE_FEATS" \
      $prev_opts --tiers "$TIERS" --fuse-w "$FUSE_W" --min-train "$MIN_TRAIN" "$@" ;;
  trace)
    exec python3 "$PY" trace --conf "$BASE_LABELS" --train "$BASE_FEATS" \
      $prev_opts --tiers "$TIERS" --fuse-w "$FUSE_W" "$@" ;;
  *)
    echo "用法: run.sh <predict|verify|reflow|trace> [参数...]" >&2
    echo "  例: run.sh predict --log logs/268-277.yaml" >&2
    exit 2 ;;
esac
