#!/usr/bin/env bash
# sweep_window_ms.sh — 批量扫描 second_level_window_ms 对分类器准确率的影响
#
# 用法：
#   cd <project_root>/audio_offline_demo
#   ./scripts/sweep_window_ms.sh [--mode train|test] [--verbose] [--no-rerun]
#
# 对 200 / 400 / 600 / 800 / 1000 五种窗口分别：
#   1. 运行 demo，把每个 wav 的分类器输出 dump 到独立目录
#   2. 用 classify_eval.py 计算混淆矩阵、P/R/F1
#   3. 把各 window 的汇总数字打印到终端方便横向对比
#
# 依赖：build/audio_offline_demo 已编译

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
DEMO="$PROJECT_DIR/build/audio_offline_demo"
TEST_SET="$PROJECT_DIR/test_set"
RESULT_DIR="$TEST_SET/result"

WINDOWS=(200 400 600 800 1000)
MODE="train"
EXTRA_ARGS=()

# 解析参数
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)      MODE="$2"; shift 2 ;;
    --verbose)   EXTRA_ARGS+=("--verbose"); shift ;;
    --no-rerun)  EXTRA_ARGS+=("--no-rerun"); shift ;;
    *)           echo "unknown arg: $1"; exit 2 ;;
  esac
done

if [[ ! -f "$DEMO" ]]; then
  echo "[sweep] error: demo binary not found at $DEMO"
  echo "[sweep] 请先编译：cd audio_offline_demo && cmake -B build && cmake --build build -j"
  exit 1
fi

echo "[sweep] demo  = $DEMO"
echo "[sweep] mode  = $MODE"
echo "[sweep] windows = ${WINDOWS[*]} ms"
echo ""

# 收集每个 window 的 overall 结果，最后打横向对比表
declare -a SUMMARY_LINES

for WMS in "${WINDOWS[@]}"; do
  CSV_DIR="$RESULT_DIR/_classifier_dumps_${WMS}ms"
  REPORT="$RESULT_DIR/_eval_report_window${WMS}ms_${MODE}.json"

  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo "[sweep] second_level_window_ms = ${WMS}ms  (${MODE})"
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

  python3 "$SCRIPT_DIR/classify_eval.py" \
    --test-set "$TEST_SET" \
    --demo "$DEMO" \
    --mode "$MODE" \
    --csv-dir "$CSV_DIR" \
    --report "$REPORT" \
    --second-level-window-ms "$WMS" \
    "${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}"

  # 从 JSON 提取 overall 数字
  if command -v python3 &>/dev/null && [[ -f "$REPORT" ]]; then
    SUMMARY=$(python3 - "$REPORT" <<'PYEOF'
import json, sys
r = json.load(open(sys.argv[1]))
o = r["overall"]
cm = r["per_class_metrics"]
f1s = " ".join(f"{cm[c]['f1']:.3f}" for c in ["speech","speech_with_bgm","music","mixed"])
print(f"  acc={o['accuracy']:.3f}  macroF1={o['macro_f1']:.3f}  wF1={o['weighted_f1']:.3f}"
      f"  [sp={cm['speech']['f1']:.3f} swb={cm['speech_with_bgm']['f1']:.3f}"
      f" mu={cm['music']['f1']:.3f} mx={cm['mixed']['f1']:.3f}]")
PYEOF
)
    SUMMARY_LINES+=("window=${WMS}ms${SUMMARY}")
  fi
  echo ""
done

# 横向对比汇总
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "[sweep] 横向对比汇总 (mode=${MODE}, use_second_decision=True)"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
for line in "${SUMMARY_LINES[@]}"; do
  echo "  $line"
done
echo ""
echo "[sweep] 报告目录: $RESULT_DIR"
echo "[sweep] JSON 文件: _eval_report_window{200..1000}ms_${MODE}.json"
