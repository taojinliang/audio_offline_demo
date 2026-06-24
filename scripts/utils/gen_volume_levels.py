"""gen_volume_levels.py — 为每个 wav 生成 10 个音量档位的副本

音量档位：0/-3/-6/-9/-12/-15/-18/-21/-24/-27 dB
输出布局：<output>/<NdB>/<orig_name>.wav

用法（从 audio_offline_demo/ 根目录运行）：
  python3 scripts/utils/gen_volume_levels.py \\
      <src_dir1> [<src_dir2> ...] \\
      --output test_set/custom_data/origin/music

典型场景：把 30s 归一化后的 MIR-1K 文件扩展成多音量版本，供 mix_speech_music.py 使用：
  python3 scripts/utils/gen_volume_levels.py \\
      test_set/public_data/MIR-1K/MIR-1K/Wavfile/train \\
      --output test_set/custom_data/origin/music
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

LEVELS_DB = [0, -3, -6, -9, -12, -15, -18, -21, -24, -27]
INT16_MAX = 32767


def level_dirname(db: int) -> str:
    return f"{db}dB"


def process_file(src: Path, out_root: Path) -> str:
    data, sr = sf.read(str(src), dtype="int16", always_2d=True)
    src_f = data.astype(np.float64)

    for db in LEVELS_DB:
        gain = 10.0 ** (db / 20.0)
        scaled = np.round(src_f * gain)
        scaled = np.clip(scaled, -INT16_MAX - 1, INT16_MAX).astype(np.int16)
        out_dir = out_root / level_dirname(db)
        out_dir.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_dir / src.name), scaled, sr, subtype="PCM_16")

    peak = int(np.max(np.abs(data.astype(np.int32))))
    return f"ok orig_peak={peak}"


def main(src_dirs: list[Path], out_root: Path) -> None:
    files = []
    for d in src_dirs:
        if not d.is_dir():
            print(f"[warn] 目录不存在，跳过: {d}", file=sys.stderr)
            continue
        files.extend(sorted(d.glob("*.wav")))
    if not files:
        print("error: 未找到任何 wav 文件", file=sys.stderr)
        sys.exit(1)

    print(f"found {len(files)} source files; levels = {LEVELS_DB}")
    print(f"out_root = {out_root}")

    for i, p in enumerate(files, 1):
        status = process_file(p, out_root)
        if i % 20 == 0 or i == len(files):
            print(f"  [{i}/{len(files)}] {p.parent.name}/{p.name}  {status}")
    print(f"done. processed={len(files)}  total_outputs={len(files) * len(LEVELS_DB)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src_dirs", nargs="+", type=Path,
                        help="源 wav 目录（可多个）")
    parser.add_argument("--output", "-o", type=Path, required=True,
                        help="输出根目录，子目录按音量档位自动创建（如 test_set/custom_data/origin/music）")
    args = parser.parse_args()
    main(args.src_dirs, args.output)
