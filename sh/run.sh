#!/bin/sh
# 极简入口: 只需 -p <期号区间>, 自动解析数据文件并训练/预测/核验/回流/追踪。
#
# 用法:
#   sh run.sh predict -p 268-277      # 预测新批次(默认 -v=最新有标签批次, 当前 258-267)
#   sh run.sh predict -p 268-277 -v 258-267   # 锁版本: 训练截断<=267期, 输出存 logs/258-267/268-277.log
#   sh run.sh verify  -p 278-287 -v 258-267   # 用指定版本(训练<=267)核验并判定命中
#   sh run.sh verify  -p 258-267      # 开奖后核验
#   sh run.sh reflow  -p 258-267      # 回流重训 + 重验 + 失败→成功归因
#   sh run.sh trace   -p 258-267      # 区间追踪(单期: sh run.sh trace -p 258-267 --period 261)
#   sh run.sh compare -p 278-287      # 各版本并排对比(紧凑两行+命中红色高亮)
#   sh run.sh preflow -p 268-277      # 预置回流标签模板(待填)
#   sh run.sh round   -p 258-267      # 整轮: 预测→核验→回流→追踪
#
# 文件命名约定(自动解析, 无需手动传路径):
#   特征 -> logs/A-B.yaml 或 logs/A-B.log
#   标签 -> logs/A-B.conf  (基线 208-257 为 logs/period_hl.conf)
#   训练历史 -> 所有"结束期 < A"的批次自动拼接(含基线 208-257)
#
# 版本锁定(predict/verify):
#   -v A-B  训练数据硬截断到 B 期, 结果可复现; 不同版本对同一目标可 A/B 对比质量升降。
#   缺省    自动取"最新含真实标签的批次"(当前 258-267)。
#   输出    predict 的终端输出同步保存到 logs/<版本>/<目标>.log
# compare 自动扫描 logs/<版本>/ 下已锁定该区间的版本并排展示。
#
# 可用环境变量覆盖默认参数: TIERS  FUSE_W  MIN_TRAIN
set -eu

DIR=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$DIR/.." && pwd)
PY="$ROOT/tools/pool_forecast.py"
LOGS="$ROOT/logs"

CMD="${1:-}"
[ $# -gt 0 ] && shift

RANGE=""
VERSION=""
PASS=""
while [ $# -gt 0 ]; do
  case "$1" in
    -p|--periods) RANGE="$2"; shift 2 ;;
    -v|--version) VERSION="$2"; shift 2 ;;
    *) PASS="$PASS $1"; shift ;;
  esac
done
[ -n "$RANGE" ] || RANGE="208-257"
START="${RANGE%-*}"
END="${RANGE#*-}"

# ---- 版本锁定: -v A-B 训练截断<=B期; 缺省=最新含真实标签的批次 ----
resolve_version() {
  best=""; bestB=-1
  for c in "$LOGS/period_hl.conf" "$LOGS"/[0-9]*-[0-9]*.conf; do
    [ -f "$c" ] || continue
    grep -q '^[[:space:]]*[0-9][0-9]*[[:space:]]*:' "$c" 2>/dev/null || continue
    r=$(basename "$c"); r=${r%.conf}
    if [ "$r" = "period_hl" ]; then a=208; b=257; else a=${r%-*}; b=${r#*-}; fi
    case "${a}${b}" in ''|*[!0-9]*) continue ;; esac
    if [ "$b" -gt "$bestB" ]; then bestB="$b"; best="$a-$b"; fi
  done
  printf '%s' "$best"
}
if [ "$CMD" = "predict" ] || [ "$CMD" = "verify" ]; then
  [ -n "$VERSION" ] || VERSION=$(resolve_version)
  [ -n "$VERSION" ] || { echo "错误: 未找到任何含真实标签的版本批次" >&2; exit 2; }
  VERSION_B="${VERSION#*-}"
  case "$VERSION_B" in ''|*[!0-9]*) echo "错误: -v 版本格式应为 A-B (如 258-267)" >&2; exit 2 ;; esac
else
  VERSION_B=999999
fi

# ---- 定位目标批次特征文件(优先精确 A-B; trace 允许单期/子区间, 回退到包含它的批次) ----
TGT_F=""
BATCH_A="$START"; BATCH_B="$END"
for ext in yaml log; do
  if [ -f "$LOGS/$START-$END.$ext" ]; then TGT_F="$LOGS/$START-$END.$ext"; break; fi
done
if [ -z "$TGT_F" ] && [ "$CMD" = "trace" ]; then
  for f in "$LOGS"/*.yaml "$LOGS"/*.log; do
    [ -f "$f" ] || continue
    base=$(basename "$f"); rng=${base%.*}; a=${rng%-*}; b=${rng#*-}
    case "$a$b" in *[!0-9]*) continue ;; esac
    if [ "$a" -le "$START" ] && [ "$END" -le "$b" ]; then TGT_F="$f"; BATCH_A="$a"; BATCH_B="$b"; break; fi
  done
fi

# ---- 标签文件 ----
if [ "$BATCH_A-$BATCH_B" = "208-257" ]; then
  TGT_C="$LOGS/period_hl.conf"
else
  TGT_C="$LOGS/${BATCH_A}-${BATCH_B}.conf"
fi

# ---- 拼接训练历史: 所有"结束期 < BATCH_A"的批次 ----
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM
HIST_F=""
HIST_L=""
add_hist() {  # $1=conf路径  $2=起始  $3=结束
  [ "$3" -le "$VERSION_B" ] || return 0
  [ "$3" -lt "$BATCH_A" ] || return 0
  fe=""
  for ext in yaml log; do
    if [ -f "$LOGS/$2-$3.$ext" ]; then fe="$LOGS/$2-$3.$ext"; break; fi
  done
  [ -n "$fe" ] || return 0
  [ -f "$1" ] || return 0
  HIST_F="$HIST_F $fe"
  HIST_L="$HIST_L $1"
}
add_hist "$LOGS/period_hl.conf" 208 257
for c in "$LOGS"/[0-9]*-[0-9]*.conf; do
  [ -f "$c" ] || continue
  r=$(basename "$c"); r=${r%.conf}
  a=${r%-*}; b=${r#*-}
  case "$a$b" in *[!0-9]*) continue ;; esac
  add_hist "$c" "$a" "$b"
done

# 无更早批次(目标即最早批次): 用目标自身走查(仅 predict/trace 有意义)
SELF=0
if [ -z "$HIST_F" ] && [ -n "$TGT_F" ]; then
  HIST_F="$TGT_F"; HIST_L="$TGT_C"; SELF=1
fi

: > "$TMP/hist.yaml"
: > "$TMP/hist.conf"
if [ -n "$HIST_F" ]; then cat $HIST_F > "$TMP/hist.yaml"; fi
if [ -n "$HIST_L" ]; then cat $HIST_L > "$TMP/hist.conf"; fi

need_feats() { [ -n "$TGT_F" ] || { echo "错误: 找不到目标特征文件 logs/$START-$END.yaml|.log" >&2; exit 2; }; }
need_conf()  { [ -f "$TGT_C" ] || { echo "错误: 找不到标签文件 $TGT_C" >&2; echo "      先跑: sh run.sh preflow -p $START-$END" >&2; exit 2; }; }

case "$CMD" in
  predict)
    need_feats
    OUTDIR="$LOGS/$VERSION"
    mkdir -p "$OUTDIR"
    OUT="$OUTDIR/$START-$END.log"
    {
      echo "===== LOCKED VERSION=$VERSION  TARGET=$START-$END  $(date '+%Y-%m-%d %H:%M:%S') ====="
      echo "# 训练截断<=${VERSION_B}期 | TIERS=${TIERS:-2,5,10,15} FUSE_W=${FUSE_W:-0.5} MIN_TRAIN=${MIN_TRAIN:-25} EXTRA=$PASS"
      echo "# 训练 conf:${HIST_L}"
    } > "$OUT"
    if python3 "$PY" predict --train "$TMP/hist.yaml" --conf "$TMP/hist.conf" \
        --log "$TGT_F" $PASS >> "$OUT" 2>&1; then rc=0; else rc=$?; fi
    cat "$OUT"
    echo "[已锁定输出] $OUT"
    exit "$rc"
    ;;
  verify)
    need_feats; need_conf
    echo "[版本] VERIFY VERSION=$VERSION (训练截断<=${VERSION_B}期)"
    python3 "$PY" verify --conf "$TMP/hist.conf" --train "$TMP/hist.yaml" \
      --log "$TGT_F" --new-labels "$TGT_C" $PASS ;;
  compare)
    need_feats
    VERS=""
    for d in "$LOGS"/*/; do
      [ -d "$d" ] || continue
      v=$(basename "$d")
      case "$v" in ''|*[!0-9-]*) continue ;; esac
      [ -f "$d/$START-$END.log" ] || continue
      VERS="$VERS $v"
    done
    [ -n "$VERS" ] || { echo "错误: 未找到已锁定 $START-$END 的版本目录 logs/*/$START-$END.log" >&2
                        echo "      先跑: sh run.sh predict -p $START-$END -v <版本>" >&2; exit 2; }
    python3 "$PY" compare --conf "$TMP/hist.conf" --train "$TMP/hist.yaml" \
      --log "$TGT_F" --new-labels "$TGT_C" --start "$START" --end "$END" \
      --versions "$VERS" $PASS ;;
  reflow)
    need_feats; need_conf
    python3 "$PY" reflow --conf "$TMP/hist.conf" --train "$TMP/hist.yaml" \
      --log "$TGT_F" --new-labels "$TGT_C" $PASS ;;
  trace)
    LOGR="$TMP/hist.yaml"; NL="$TMP/hist.conf"
    [ -n "$TGT_F" ] && LOGR="$TGT_F"
    [ -f "$TGT_C" ] && NL="$TGT_C"
    case " $PASS " in
      *" --period "*) : ;;
      *) PASS="$PASS --period $RANGE" ;;
    esac
    python3 "$PY" trace --conf "$TMP/hist.conf" --train "$TMP/hist.yaml" \
      --log "$LOGR" --new-labels "$NL" $PASS ;;
  preflow)
    python3 "$PY" preflow --new-labels "$TGT_C" --log "$LOGS/$START-$END.yaml" \
      --start "$START" --end "$END" $PASS ;;
  round)
    sh "$DIR/run_round.sh" -p "$RANGE" ;;
  *)
    echo "用法: sh run.sh <predict|verify|reflow|trace|compare|preflow|round> -p <起始-结束> [-v <版本A-B>]" >&2
    echo "  例: sh run.sh predict -p 268-277 -v 258-267" >&2
    exit 2 ;;
esac
