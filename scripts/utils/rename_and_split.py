"""rename_and_split.py — 给 origin/ 下混音文件追加 __<vol> 后缀，并 3:1 拆分到 train/ test/

输入：<custom_data_root>/origin/{mixed,speech_with_bgm}/<vol>/*.wav
操作：
  1. 每个 wav 改名为 <stem>__<vol>.wav（幂等：已含后缀则跳过）
  2. 每个 vol 目录内按文件名排序，i % 4 == 0 → test，其余 → train
  3. 文件复制（origin 保留改名后的文件）

输出：
  <custom_data_root>/train/{mixed,speech_with_bgm}/*.wav
  <custom_data_root>/test/{mixed,speech_with_bgm}/*.wav

用法（从 audio_offline_demo/ 根目录运行）：
  python3 scripts/utils/rename_and_split.py
  python3 scripts/utils/rename_and_split.py \\
      --root test_set/custom_data
"""

import argparse
import shutil
import sys
from pathlib import Path

SCRIPT_DIR  = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent.parent          # audio_offline_demo/
DEFAULT_ROOT = PROJECT_DIR / "test_set" / "custom_data"

CLASSES = ["mixed", "speech_with_bgm"]


def rename_in_place(class_dir: Path) -> dict[str, list[Path]]:
    """原地改名：<stem>.wav → <stem>__<vol>.wav，幂等。"""
    result: dict[str, list[Path]] = {}
    for vol_dir in sorted(p for p in class_dir.iterdir() if p.is_dir()):
        vol = vol_dir.name
        suffix = f"__{vol}.wav"
        renamed: list[Path] = []
        for f in sorted(vol_dir.glob("*.wav")):
            if f.name.endswith(suffix):
                renamed.append(f)
                continue
            new_path = f.with_name(f.stem + f"__{vol}.wav")
            if new_path.exists():
                raise FileExistsError(f"target exists: {new_path}")
            f.rename(new_path)
            renamed.append(new_path)
        result[vol] = sorted(renamed)
        print(f"  renamed {class_dir.name}/{vol}: {len(renamed)} files")
    return result


def split_and_copy(
    files_by_vol: dict[str, list[Path]], train_dir: Path, test_dir: Path
) -> tuple[int, int]:
    train_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)
    n_train = n_test = 0
    for vol, files in files_by_vol.items():
        v_train = v_test = 0
        for i, src in enumerate(files):
            dst_dir = test_dir if (i % 4 == 0) else train_dir
            shutil.copy2(src, dst_dir / src.name)
            if dst_dir is test_dir:
                v_test += 1
            else:
                v_train += 1
        print(f"  split {vol}: train={v_train} test={v_test}")
        n_train += v_train
        n_test += v_test
    return n_train, n_test


def main(custom_data_root: Path) -> None:
    origin = custom_data_root / "origin"
    train  = custom_data_root / "train"
    test   = custom_data_root / "test"

    if not origin.is_dir():
        print(f"error: origin dir not found: {origin}", file=sys.stderr)
        sys.exit(1)

    for cls in CLASSES:
        src_dir = origin / cls
        if not src_dir.is_dir():
            print(f"skip {cls}: {src_dir} not a dir")
            continue
        print(f"== {cls} ==")
        files_by_vol = rename_in_place(src_dir)
        total = sum(len(v) for v in files_by_vol.values())
        n_train, n_test = split_and_copy(files_by_vol, train / cls, test / cls)
        print(f"  total={total} -> train={n_train} test={n_test}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT,
                        help=f"custom_data 根目录，需含 origin/ 子目录（默认: {DEFAULT_ROOT}）")
    args = parser.parse_args()
    main(args.root)
