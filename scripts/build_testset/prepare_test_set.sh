#!/usr/bin/env bash
# 测试集准备脚本：把任意媒体文件（mp4/mov/aac/m4a/mp3/flac/wav/...）
# 批量转成 PCM 16-bit interleaved WAV，符合 audio_offline_demo 的输入格式。
#
# 三种分类模式：
#   preserve    保留输入目录结构（默认；推荐：你提前按内容类型分好目录）
#   auto-prefix 按文件名前缀自动分类（live_/ugc_/pgc_/music_/speech_/edge_）
#   flat        不分类，全部平铺到输出目录

set -euo pipefail

# === 默认参数 ===
SR=48000
MAX_DUR=60
MIN_DUR=3
MODE="preserve"
TRIM=true
STATS=true
DRY_RUN=false
KEEP_CHANNELS=true   # 保留原声道数；false 时强制下混到单声道

usage() {
  cat << 'EOF'
Usage: prepare_test_set.sh <input_dir> <output_dir> [options]

把输入目录下所有媒体文件转为 PCM 16-bit WAV，输出到 output_dir。
ffmpeg 必须在 PATH 中。

Modes:
  --mode preserve     保留输入目录结构（默认）
                      in/live/a.mp4 + in/music/b.aac
                      → out/live/a.wav + out/music/b.wav
  --mode auto-prefix  按文件名前缀自动分类
                      live_001.mp4 → out/live/，music_xx.aac → out/music/
                      支持前缀：live_/ugc_/pgc_/music_/speech_/edge_，
                      其他文件归到 out/other/
  --mode flat         全平铺到 output_dir 根目录

Options:
  --sr <Hz>           目标采样率（默认 48000）
  --min-dur <s>       最短时长，短于此值跳过（默认 3s，保证 LUFS-S/LRA 可算）
  --max-dur <s>       最长时长，长于此值会被裁剪（默认 60s）
  --no-trim           不裁剪长文件，整段保留
  --mono              强制下混到单声道（默认保留原声道数）
  --no-stats          完成后不打印分类统计
  --dry-run           只打印计划，不实际转换
  -h, --help          显示此帮助

典型用法：
  # 1. 提前按类型组织好原始素材
  mkdir -p test_src/{live,ugc,music,speech,edge}
  cp /path/to/直播录屏/*.mp4 test_src/live/
  cp /path/to/UGC短视频/*.mp4 test_src/ugc/
  cp /path/to/音乐/*.flac     test_src/music/
  cp /path/to/播客/*.m4a      test_src/speech/
  cp /path/to/边界case/*.wav  test_src/edge/

  # 2. 一键转换
  ./scripts/prepare_test_set.sh test_src/ test_set/

  # 3. 跑评测（默认输出 test_set/result/eval_out/）
  ./scripts/run_eval.sh test_set/  test_set/result/eval_out/
EOF
}

# === 解析参数 ===
[[ $# -lt 2 ]] && { usage; exit 2; }
INPUT_DIR="$1"; OUTPUT_DIR="$2"; shift 2

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)      MODE="$2"; shift 2 ;;
    --sr)        SR="$2"; shift 2 ;;
    --min-dur)   MIN_DUR="$2"; shift 2 ;;
    --max-dur)   MAX_DUR="$2"; shift 2 ;;
    --no-trim)   TRIM=false; shift ;;
    --mono)      KEEP_CHANNELS=false; shift ;;
    --no-stats)  STATS=false; shift ;;
    --dry-run)   DRY_RUN=true; shift ;;
    -h|--help)   usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

# === 前置检查 ===
[[ ! -d "$INPUT_DIR" ]] && { echo "ERROR: Input dir not found: $INPUT_DIR" >&2; exit 1; }
command -v ffmpeg  >/dev/null || { echo "ERROR: ffmpeg not in PATH"  >&2; exit 1; }
command -v ffprobe >/dev/null || { echo "ERROR: ffprobe not in PATH" >&2; exit 1; }

# 防呆：禁止 input/output 同目录
in_abs=$(cd "$INPUT_DIR" && pwd)
out_abs=$(mkdir -p "$OUTPUT_DIR" && cd "$OUTPUT_DIR" && pwd)
if [[ "$in_abs" == "$out_abs" ]]; then
  echo "ERROR: input_dir 与 output_dir 不能相同（会覆盖原文件）" >&2
  exit 1
fi

# === 工具函数 ===

# 用 ffprobe 拿时长（秒），失败返回 0
get_duration_s() {
  ffprobe -v quiet -of csv=p=0 -show_entries format=duration "$1" 2>/dev/null || echo "0"
}

# 输出相对路径（按 MODE 决定）
target_rel_path() {
  local in_file="$1"
  local in_dir="$2"
  local rel="${in_file#$in_dir/}"
  local stem
  stem=$(basename "$rel")
  stem="${stem%.*}"

  case "$MODE" in
    preserve)
      # 保留目录，扩展名换 .wav
      echo "${rel%.*}.wav"
      ;;
    auto-prefix)
      local cat="other"
      for p in live ugc pgc music speech edge; do
        if [[ "$stem" == ${p}_* ]]; then
          cat="$p"
          break
        fi
      done
      echo "${cat}/${stem}.wav"
      ;;
    flat)
      echo "${stem}.wav"
      ;;
    *) echo "ERR: unknown mode" >&2; exit 2 ;;
  esac
}

# 浮点比较：返回 0 表示真，1 表示假
fp_lt() { awk -v a="$1" -v b="$2" 'BEGIN{ exit !(a<b) }'; }
fp_gt() { awk -v a="$1" -v b="$2" 'BEGIN{ exit !(a>b) }'; }

# === 计数器 ===
n_total=0; n_done=0; n_skip_short=0; n_skip_decode=0; n_skip_exists=0

if $KEEP_CHANNELS; then ch_label="原声道"; else ch_label="单声道(下混)"; fi
echo "[prepare] input:  $INPUT_DIR"
echo "[prepare] output: $OUTPUT_DIR"
echo "[prepare] mode:   $MODE, sr=${SR}Hz, dur=[${MIN_DUR}, ${MAX_DUR}]s, trim=${TRIM}, channels=${ch_label}"
$DRY_RUN && echo "[prepare] *** DRY RUN (无实际写入) ***"
echo

# === 主循环 ===
# find 兼容 BSD（macOS）和 GNU find，用 -iname 多 OR
while IFS= read -r -d '' src; do
  n_total=$((n_total + 1))

  dur=$(get_duration_s "$src")
  if [[ -z "$dur" ]] || fp_lt "$dur" "$MIN_DUR"; then
    printf '  [skip-short] %-50s (%.2fs < %ds)\n' "$src" "$dur" "$MIN_DUR"
    n_skip_short=$((n_skip_short + 1))
    continue
  fi

  rel_out=$(target_rel_path "$src" "$INPUT_DIR")
  out="$OUTPUT_DIR/$rel_out"

  if [[ -f "$out" ]]; then
    printf '  [skip-exist] %s\n' "$rel_out"
    n_skip_exists=$((n_skip_exists + 1))
    continue
  fi

  # 准备 ffmpeg 参数（用字符串拼接避免 set -u 对空数组报错）
  trim_args=""
  if $TRIM && fp_gt "$dur" "$MAX_DUR"; then
    trim_args="-t $MAX_DUR"
  fi
  channel_args=""
  if ! $KEEP_CHANNELS; then
    channel_args="-ac 1"
  fi

  if $DRY_RUN; then
    extra=""
    [[ -n "$trim_args" ]] && extra=" trim=${MAX_DUR}s"
    printf '  [dry-run] %s → %s (dur=%.2fs%s)\n' "$src" "$rel_out" "$dur" "$extra"
    continue
  fi

  mkdir -p "$(dirname "$out")"

  # shellcheck disable=SC2086  # 故意 word split $trim_args/$channel_args
  if ffmpeg -y -loglevel error \
       -i "$src" \
       -vn \
       -ar "$SR" \
       -acodec pcm_s16le \
       $channel_args \
       $trim_args \
       "$out" 2>/dev/null; then
    printf '  [ok]         %s\n' "$rel_out"
    n_done=$((n_done + 1))
  else
    printf '  [skip-decode] %s\n' "$src" >&2
    rm -f "$out"
    n_skip_decode=$((n_skip_decode + 1))
  fi
done < <(find "$INPUT_DIR" -type f \( \
  -iname '*.mp4' -o -iname '*.mov' -o -iname '*.mkv' -o -iname '*.avi' -o \
  -iname '*.webm' -o -iname '*.flv' -o -iname '*.m4v' -o -iname '*.ts' -o \
  -iname '*.aac' -o -iname '*.m4a' -o -iname '*.mp3' -o -iname '*.ogg' -o \
  -iname '*.opus' -o -iname '*.flac' -o -iname '*.wav' -o -iname '*.aiff' -o \
  -iname '*.wma' -o -iname '*.amr' \
\) -print0)

# === Summary ===
echo
echo "===== Summary ====="
printf '  Total found:      %d\n' "$n_total"
printf '  Converted:        %d\n' "$n_done"
printf '  Skipped (短):     %d\n' "$n_skip_short"
printf '  Skipped (已存在): %d\n' "$n_skip_exists"
printf '  Skipped (解码失败): %d\n' "$n_skip_decode"

if $STATS && ! $DRY_RUN && [[ "$n_done" -gt 0 ]]; then
  echo
  echo "===== Per-category 统计 ====="
  # 列出 OUTPUT_DIR 下所有含 .wav 的目录（含根目录），按目录统计文件数 + 总时长
  while IFS= read -r d; do
    cnt=$(find "$d" -maxdepth 1 -name '*.wav' | wc -l | tr -d ' ')
    [[ "$cnt" -eq 0 ]] && continue
    total_s=$(find "$d" -maxdepth 1 -name '*.wav' -exec ffprobe -v quiet \
              -of csv=p=0 -show_entries format=duration {} \; \
              | awk '{s+=$1} END {printf "%.1f", s}')
    rel_d="${d#$OUTPUT_DIR/}"
    [[ "$rel_d" == "$d" ]] && rel_d="(root)"
    printf '  %-20s  %3d 个 / %s s\n' "$rel_d" "$cnt" "$total_s"
  done < <(find "$OUTPUT_DIR" -type d | sort)
fi

echo
echo "[prepare] 完成。下一步："
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "  cd $(dirname "$(dirname "$SCRIPT_DIR")")"
echo "  ./scripts/agc_eval/run_eval.sh $OUTPUT_DIR test_set/result/eval_out --csv"
