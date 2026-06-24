#!/usr/bin/env bash
# 一键 V1/V2 离线评测：批量过 demo + 调用 evaluate.py
#
# 用法：
#   scripts/run_eval.sh <input_dir>                                      # 默认输出到 test_set/result/eval_out/{v1,v2}/
#   scripts/run_eval.sh <input_dir> <output_dir>                         # 自定义输出目录
#   scripts/run_eval.sh <input_dir> <output_dir> --csv                   # 同时写 CSV
#   scripts/run_eval.sh <input_dir> <output_dir> --by-v2-class           # 按 V2 分类决策分组统计 σ
#   scripts/run_eval.sh <input_dir> <output_dir> --csv --by-v2-class     # 组合
#   scripts/run_eval.sh <input_dir> <output_dir> --csv --keep-wav        # 保留中间 WAV（默认自动删除）
#   scripts/run_eval.sh <input_dir> <output_dir> --target-lufs -16       # 便捷切换响度档
#
# --target-lufs 说明（响度档位快速切换）：
#   便捷加载 presets/lufs_<档>.json（一整套按类别的 Target/Mid/Small/NG 覆盖），等价于
#   --gain-params presets/lufs_<档>.json。档位文件需自备放入 presets/（仓库内提供
#   presets/example.json 作为 JSON schema 示例）。与 --gain-params 互斥。
#
# --by-v2-class 说明：
#   V2 对不同内容类型可使用不同 preset（每类目标电平不同），
#   全局 LUFS-I σ 会因 preset 目标电平不同而虚高，无法公平衡量 V2 均衡能力。
#   此模式读取每文件的 V2 telemetry JSON，按主分类决策（Speech/Music/Mixed/SpeechWithBgm）
#   分组后分别统计 σ，才能正确衡量 V2 在各内容类型上的均衡效果。
#
# 前置：
#   1. 已在 audio_offline_demo/ 下完成 mkdir -p build && cd build && cmake .. && make
#   2. python3 + pip install -r scripts/requirements.txt
#
# 输入目录里所有 *.wav 都会被处理（PCM s16）。

set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "用法: $0 <input_dir> [output_dir] [--csv] [--by-v2-class]" >&2
  exit 2
fi

INPUT_DIR="$1"
OUTPUT_DIR="${2:-}"   # 未指定时用默认值，在 PROJECT_ROOT 解析后填入（见下）
WRITE_CSV=0
BY_V2_CLASS=0
KEEP_WAV=0
FULL=0

GAIN_PARAMS=""   # 可选：透传给 demo 的 --gain-params（文件路径或内联 JSON）
TARGET_LUFS=""   # 可选：落地响度档位（-14/-15/-16），映射到 presets/lufs_<档>.json
shift $(( $# >= 2 ? 2 : $# ))   # 跳过 input_dir / output_dir，余下为可选参数
while [[ $# -gt 0 ]]; do
  case "$1" in
    --csv)          WRITE_CSV=1 ;;
    --by-v2-class)  BY_V2_CLASS=1 ;;
    --keep-wav)     KEEP_WAV=1 ;;
    --full)         FULL=1 ;;
    --gain-params)  GAIN_PARAMS="$2"; shift ;;
    --gain-params=*) GAIN_PARAMS="${1#*=}" ;;
    --target-lufs)  TARGET_LUFS="$2"; shift ;;
    --target-lufs=*) TARGET_LUFS="${1#*=}" ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
  shift
done

# --target-lufs：把档位名解析为 presets/lufs_<档>.json，写入 GAIN_PARAMS
if [[ -n "${TARGET_LUFS}" ]]; then
  if [[ -n "${GAIN_PARAMS}" ]]; then
    echo "--target-lufs 与 --gain-params 互斥，请二选一" >&2; exit 2
  fi
  PRESET_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../presets" && pwd)"
  TARGET_PRESET="${PRESET_DIR}/lufs_${TARGET_LUFS}.json"
  if [[ ! -f "${TARGET_PRESET}" ]]; then
    echo "未知档位 --target-lufs ${TARGET_LUFS}（找不到 ${TARGET_PRESET}）" >&2
    echo "可选档位：$(cd "${PRESET_DIR}" && ls lufs_*.json | sed 's/^lufs_//;s/\.json$//' | tr '\n' ' ')" >&2
    exit 2
  fi
  GAIN_PARAMS="${TARGET_PRESET}"
  echo "[run_eval] 落地响度档位: ${TARGET_LUFS} → ${TARGET_PRESET}"
fi

if [[ ${FULL} -eq 1 ]]; then
  [[ ${BY_V2_CLASS} -eq 0 ]] && { BY_V2_CLASS=1; echo "[run_eval] --full 隐含开启 --by-v2-class"; }
  [[ ${WRITE_CSV} -eq 0 ]]   && { WRITE_CSV=1;   echo "[run_eval] --full 隐含开启 --csv"; }
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# 默认输出目录：归到 test_set/result/eval_out（与其他评测产物同位）
OUTPUT_DIR="${OUTPUT_DIR:-${PROJECT_ROOT}/test_set/result/eval_out}"
DEMO_BIN="${PROJECT_ROOT}/build/audio_offline_demo"
EVAL_PY="${SCRIPT_DIR}/evaluate.py"
# 并行度：loudness 计算（evaluate.py）的进程池大小，默认 1（串行，行为不变）。
# 大语料评测时设 JOBS=8 之类可大幅提速，例如：JOBS=8 run_eval.sh ...
JOBS="${JOBS:-1}"

if [[ ! -x "${DEMO_BIN}" ]]; then
  echo "demo 二进制不存在或无可执行权限: ${DEMO_BIN}" >&2
  echo "请先：cd ${PROJECT_ROOT} && mkdir -p build && cd build && cmake .. && make -j" >&2
  exit 1
fi
if [[ ! -f "${EVAL_PY}" ]]; then
  echo "评测脚本不存在: ${EVAL_PY}" >&2
  exit 1
fi

TEL_DIR="${OUTPUT_DIR}/telemetry_v2"
mkdir -p "${OUTPUT_DIR}/v1" "${OUTPUT_DIR}/v2"
[[ ${BY_V2_CLASS} -eq 1 ]] && mkdir -p "${TEL_DIR}"

echo "[run_eval] 输入目录: ${INPUT_DIR}"
echo "[run_eval] 输出目录: ${OUTPUT_DIR}"
[[ ${BY_V2_CLASS} -eq 1 ]] && echo "[run_eval] 模式: --by-v2-class（按 V2 主决策分组统计）"

shopt -s nullglob
INPUTS=( "${INPUT_DIR}"/*.wav )
if [[ ${#INPUTS[@]} -eq 0 ]]; then
  echo "未在 ${INPUT_DIR} 找到 .wav 文件" >&2
  exit 1
fi

gp_arg=()
[[ -n "${GAIN_PARAMS}" ]] && gp_arg=(--gain-params "${GAIN_PARAMS}")
for f in "${INPUTS[@]}"; do
  name="$(basename "$f")"
  stem="${name%.wav}"
  tel_arg=""
  [[ ${BY_V2_CLASS} -eq 1 ]] && tel_arg="--telemetry-json ${TEL_DIR}/${stem}.json"
  AUDIO_DEMO_QUIET=1 "${DEMO_BIN}" "$f" "${OUTPUT_DIR}/v1/${name}" "${OUTPUT_DIR}/v2/${name}" \
    ${tel_arg} ${gp_arg[@]+"${gp_arg[@]}"} 2>&1 | grep -E "input|done"
done

echo
CSV_ARG=""
[[ ${WRITE_CSV} -eq 1 ]] && CSV_ARG="--csv ${OUTPUT_DIR}/result.csv"

if [[ ${BY_V2_CLASS} -eq 0 ]]; then
  echo "[run_eval] 评测对比（全局）："
  python3 "${EVAL_PY}" --jobs "${JOBS}" \
    --label original "${INPUT_DIR}"/*.wav \
    --label V1 "${OUTPUT_DIR}/v1"/*.wav \
    --label V2 "${OUTPUT_DIR}/v2"/*.wav \
    ${CSV_ARG}
else
  # 按 V2 主决策分组：读 telemetry JSON，找各文件 decision_pct 最高的类别
  echo "[run_eval] 按 V2 分类决策分组评测："
  JOBS="${JOBS}" python3 - "${INPUT_DIR}" "${OUTPUT_DIR}" "${TEL_DIR}" "${EVAL_PY}" ${CSV_ARG} <<'PYEOF'
import sys, json, glob, os, subprocess, shutil

input_dir, output_dir, tel_dir, eval_py = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
csv_arg = sys.argv[5:] if len(sys.argv) > 5 else []
jobs = os.environ.get("JOBS", "1")

CLASS_NAMES = ["Unknown", "Speech", "Music", "Mixed", "SpeechWithBgm"]

# 每文件找主决策
groups = {c: [] for c in CLASS_NAMES}
tel_files = glob.glob(os.path.join(tel_dir, "*.json"))
found_stems = set()

for tf in sorted(tel_files):
    stem = os.path.splitext(os.path.basename(tf))[0]
    found_stems.add(stem)
    with open(tf) as fh:
        data = json.load(fh)
    pct = data.get("decision_pct", {})
    dominant = max(pct, key=pct.get) if pct else "Unknown"
    groups[dominant].append(stem)

# 找没有 telemetry 的文件（fallback → Unknown）
for wav in glob.glob(os.path.join(input_dir, "*.wav")):
    stem = os.path.splitext(os.path.basename(wav))[0]
    if stem not in found_stems:
        groups["Unknown"].append(stem)

# 逐组调 evaluate.py
for cls, stems in groups.items():
    if not stems:
        continue
    orig_wavs = [os.path.join(input_dir, s + ".wav") for s in stems]
    v1_wavs   = [os.path.join(output_dir, "v1", s + ".wav") for s in stems]
    v2_wavs   = [os.path.join(output_dir, "v2", s + ".wav") for s in stems]
    # 过滤掉不存在的（容错）
    orig_wavs = [w for w in orig_wavs if os.path.exists(w)]
    v1_wavs   = [w for w in v1_wavs   if os.path.exists(w)]
    v2_wavs   = [w for w in v2_wavs   if os.path.exists(w)]
    if not orig_wavs:
        continue
    print(f"\n{'='*60}")
    print(f"[V2-class: {cls}]  {len(orig_wavs)} 文件")
    print(f"{'='*60}")
    csv_for_cls = []
    if csv_arg:
        # csv_arg 例: ['--csv', '/path/result.csv'] → 改为 per-class 后缀
        csv_path = csv_arg[1] if len(csv_arg) >= 2 else ""
        if csv_path:
            cls_csv = csv_path.replace(".csv", f"_{cls}.csv")
            csv_for_cls = ["--csv", cls_csv]
    cmd = [sys.executable, eval_py, "--jobs", jobs,
           "--label", f"original({cls})", *orig_wavs,
           "--label", f"V1({cls})",       *v1_wavs,
           "--label", f"V2({cls})",       *v2_wavs,
           *csv_for_cls]
    subprocess.run(cmd)
PYEOF
fi

# --full：evaluate 跑完后生成 FULL_REPORT.md（此时 v1/v2 仍在，供 gain 计算）
if [[ ${FULL} -eq 1 ]]; then
  echo "[run_eval] --full 生成完整报告 FULL_REPORT.md"
  python3 "${SCRIPT_DIR}/full_report.py" \
    --output-dir "${OUTPUT_DIR}" --input-dir "${INPUT_DIR}" --jobs "${JOBS}"
fi

# 评测完成后删除中间 WAV（默认行为）；--keep-wav 可跳过
if [[ ${KEEP_WAV} -eq 0 ]]; then
  rm -rf "${OUTPUT_DIR}/v1" "${OUTPUT_DIR}/v2"
  echo "[run_eval] 中间 WAV 已清理（v1/ v2/ 已删除），保留 CSV / telemetry / FULL_REPORT.md。"
  echo "[run_eval] 如需保留 WAV，下次使用 --keep-wav 参数。"
fi
