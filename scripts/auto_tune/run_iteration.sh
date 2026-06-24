#!/usr/bin/env bash
# 单轮自主调优驱动：编译 → 分类器评测(train) → AGC评测(train全量, by-v2-class) → 追加 ledger
#
# 用法: run_iteration.sh <iter_id> <base_f1> [note]
#
# 环境变量：
#   JOBS=8              loudness 评测并行度（默认 8）
#   REUSE_CLASSIFIER=1  跳过分类器重评，复用已有 _eval_report.json（AGC-only 轮用，分类器输出与 AGC preset 无关）
#   WINDOW_MS=200       分类器聚合窗口（默认 200，已实测锁定为最佳）
set -euo pipefail

ITER_ID="${1:?need iter_id}"
BASE_F1="${2:?need base_f1}"
NOTE="${3:-}"

JOBS="${JOBS:-8}"
REUSE_CLASSIFIER="${REUSE_CLASSIFIER:-0}"
WINDOW_MS="${WINDOW_MS:-200}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"          # audio_offline_demo
REPO_ROOT="$(cd "${DEMO_ROOT}/.." && pwd)"
PY="${DEMO_ROOT}/.venv/bin/python"
AP_DIR="${REPO_ROOT}/open-aemon3/kwai/core/player/operator/audio_processing"
DEFINES="${AP_DIR}/audio_processing_defines.h"
LR_MODEL="${AP_DIR}/modules/media_classifier/media_content_classifier_lr_model.h"
TRAIN_DIR="${DEMO_ROOT}/test_set/test_data/train"
CLF_REPORT="${DEMO_ROOT}/test_set/result/_eval_report.json"
OUT_DIR="${DEMO_ROOT}/test_set/result/auto_tune"     # 迭代中间产物落盘目录
AGC_OUT="${OUT_DIR}/agc_eval_iter${ITER_ID}"
SNAP="${OUT_DIR}/snapshots/iter_${ITER_ID}.json"

echo "[iter ${ITER_ID}] 1/5 编译 demo"
( cd "${DEMO_ROOT}/build" && make -j4 ) >/dev/null

echo "[iter ${ITER_ID}] 2/5 快照 preset + 源 hash"
"${PY}" "${SCRIPT_DIR}/param_snapshot.py" --defines "${DEFINES}" --lr-model "${LR_MODEL}" --out "${SNAP}" >/dev/null

if [[ "${REUSE_CLASSIFIER}" == "1" && -f "${CLF_REPORT}" ]]; then
  echo "[iter ${ITER_ID}] 3/5 分类器评测 → 复用已有 _eval_report.json（REUSE_CLASSIFIER=1）"
else
  echo "[iter ${ITER_ID}] 3/5 分类器评测(train, window=${WINDOW_MS}ms)"
  "${PY}" "${DEMO_ROOT}/scripts/classifier_eval/classify_eval.py" \
      --mode train --second-level-window-ms "${WINDOW_MS}" >/dev/null
fi

echo "[iter ${ITER_ID}] 4/5 AGC评测(train全量, by-v2-class, JOBS=${JOBS})"
rm -rf "${AGC_OUT}"; mkdir -p "${AGC_OUT}"
TMP_IN="${AGC_OUT}/_in"; mkdir -p "${TMP_IN}"
# 全量训练集 4 类，类名前缀避免跨类同名覆盖；绝对符号链接保证可读
for c in speech speech_with_bgm music mixed; do
  for w in "${TRAIN_DIR}/${c}"/*.wav; do
    [ -e "$w" ] && ln -sf "$w" "${TMP_IN}/${c}__$(basename "$w")"
  done
done
echo "[iter ${ITER_ID}]   AGC 输入: $(ls "${TMP_IN}" | wc -l | tr -d ' ') wav"
JOBS="${JOBS}" AUDIO_DEMO_QUIET=1 "${DEMO_ROOT}/scripts/agc_eval/run_eval.sh" \
    "${TMP_IN}" "${AGC_OUT}" --csv --by-v2-class > "${AGC_OUT}/run_eval.log" 2>&1
echo "[iter ${ITER_ID}]   AGC 评测完成 → ${AGC_OUT}/result_*.csv"

echo "[iter ${ITER_ID}] 5/5 解析 + 追加 ledger"
"${PY}" "${SCRIPT_DIR}/metrics_ledger.py" \
  --classifier-report "${CLF_REPORT}" \
  --agc-result-dir "${AGC_OUT}" \
  --out-dir "${OUT_DIR}" \
  --iter-id "${ITER_ID}" --base-f1 "${BASE_F1}" --note "${NOTE}"

echo "[iter ${ITER_ID}] done. ledger: ${OUT_DIR}/ledger.md"
