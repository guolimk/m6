#!/bin/sh
# 整轮编排: 预测 -> (有真值且存在更早基线则)核验 -> 回流重训+归因 -> 区间追踪;
# 无真值则预置回流标签模板; 目标即最早批次时只做预测+追踪。
#
# 用法: sh run_round.sh -p <起始-结束>
#   sh run_round.sh -p 258-267     # 已开奖批次: 完整四步
#   sh run_round.sh -p 268-277     # 未开奖批次: 预测 + 生成待填标签模板
#   sh run_round.sh -p 208-257     # 最早批次: 预测(自身走查) + 追踪
set -eu

DIR=$(cd "$(dirname "$0")" && pwd)
LOGS=$(cd "$DIR/../logs" && pwd)

RANGE=""
while [ $# -gt 0 ]; do
  case "$1" in
    -p|--periods) RANGE="$2"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$RANGE" ] || RANGE="208-257"
START="${RANGE%-*}"
END="${RANGE#*-}"

CONF="$LOGS/${START}-${END}.conf"
[ "$START-$END" = "208-257" ] && CONF="$LOGS/period_hl.conf"

# 是否存在更早基线(基线批次为 208-257)
if [ "$START" -gt 208 ]; then HAS_HIST=1; else HAS_HIST=0; fi

# 标签文件是否含真实开奖行(排除 preflow 生成的纯注释模板)
LABELED=0
if [ -f "$CONF" ] && grep -q '^[[:space:]]*[0-9][0-9]*[[:space:]]*:' "$CONF" 2>/dev/null; then LABELED=1; fi

echo "==================== ROUND $START-$END ===================="
echo ">>> [1/4] 预测 $START-$END"
sh "$DIR/run.sh" predict -p "$RANGE"

if [ "$LABELED" = 1 ] && [ "$HAS_HIST" = 1 ]; then
  echo; echo ">>> [2/4] 核验 (标签: $CONF)"
  sh "$DIR/run.sh" verify -p "$RANGE" || true      # 回滚触发时 verify 返回 1, 不中断本轮
  echo; echo ">>> [3/4] 回流重训 + 失败→成功归因"
  sh "$DIR/run.sh" reflow -p "$RANGE" || true
  echo; echo ">>> [4/4] 区间追踪"
  sh "$DIR/run.sh" trace -p "$RANGE"
elif [ "$LABELED" = 1 ]; then
  echo; echo ">>> [2/4] 无更早基线(目标即最早批次), 跳过核验/回流"
  echo ">>> [3/4] 区间追踪"
  sh "$DIR/run.sh" trace -p "$RANGE"
else
  echo; echo ">>> [2/4] 未检测到真实开奖标签 ($CONF), 预置回流标签模板"
  sh "$DIR/run.sh" preflow -p "$RANGE" || true
  echo ">>> 待开奖后回填该 conf, 再执行:"
  echo "    sh run.sh verify -p $RANGE"
  echo "    sh run.sh reflow -p $RANGE"
  echo "    sh run.sh trace  -p $RANGE"
fi
echo "==================== DONE ===================="
