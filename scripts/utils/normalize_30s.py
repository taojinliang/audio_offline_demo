"""normalize_30s.py — 把指定目录下的 wav 文件裁剪/补齐到恰好 30s（原地修改）

规则：
  - duration > 30s：以文件名为随机种子确定性地随机裁剪（可重现）
  - duration < 30s：tile 重复后截断
  - duration == 30s：跳过

用法（从 audio_offline_demo/ 根目录运行）：
  python3 scripts/utils/normalize_30s.py <dir1> [<dir2> ...]

典型用法（处理原始 MIR-1K 音乐文件后再执行 gen_volume_levels.py）：
  python3 scripts/utils/normalize_30s.py \\
      test_set/public_data/MIR-1K/MIR-1K/Wavfile/train \\
      test_set/public_data/MIR-1K/MIR-1K/Wavfile/test
"""

import argparse
import hashlib
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

TARGET_SECONDS = 30.0


def seeded_rng(name: str) -> np.random.Generator:
    h = int(hashlib.sha256(name.encode()).hexdigest()[:16], 16)
    return np.random.default_rng(h)


def process_file(path: Path) -> str:
    data, sr = sf.read(str(path), dtype="int16", always_2d=True)
    target = int(round(TARGET_SECONDS * sr))
    n = data.shape[0]

    if n == target:
        return "skip"

    if n > target:
        rng = seeded_rng(path.name)
        start = int(rng.integers(0, n - target + 1))
        out = data[start: start + target]
        action = f"crop start={start/sr:.2f}s (orig {n/sr:.2f}s)"
    else:
        reps = (target + n - 1) // n
        tiled = np.tile(data, (reps, 1))
        out = tiled[:target]
        action = f"tile x{reps} (orig {n/sr:.2f}s)"

    sf.write(str(path), out, sr, subtype="PCM_16")
    return action


def main(dirs: list[Path]) -> None:
    files = []
    for d in dirs:
        if not d.is_dir():
            print(f"[warn] 目录不存在，跳过: {d}", file=sys.stderr)
            continue
        files.extend(sorted(d.glob("*.wav")))
    print(f"found {len(files)} wav files in {[str(d) for d in dirs]}")

    counts = {"skip": 0, "crop": 0, "tile": 0}
    for i, p in enumerate(files, 1):
        action = process_file(p)
        key = "skip" if action == "skip" else ("crop" if action.startswith("crop") else "tile")
        counts[key] += 1
        print(f"  [{i}/{len(files)}] {p.parent.name}/{p.name}  {action}")
    print(f"done. crop={counts['crop']} tile={counts['tile']} skip={counts['skip']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dirs", nargs="+", type=Path,
                        help="包含 wav 文件的目录（可多个，原地修改）")
    args = parser.parse_args()
    main(args.dirs)
