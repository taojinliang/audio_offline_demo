"""mix_speech_music.py — 把每条语音与每条音乐在各音量档位下混音

输入目录结构（--root 下）：
  speech/*.wav          原始语音（stereo 48k，约 30s）
  music/<vol>/*.wav     各音量档位的音乐（gen_volume_levels.py 生成）

输出（mono 16k s16）：
  mixed/<vol>/<speech_stem>__<music_stem>.wav

用法（从 audio_offline_demo/ 根目录运行）：
  python3 scripts/utils/mix_speech_music.py
  python3 scripts/utils/mix_speech_music.py \\
      --root test_set/custom_data/origin
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

SCRIPT_DIR  = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent.parent          # audio_offline_demo/
DEFAULT_ROOT = PROJECT_DIR / "test_set" / "custom_data" / "origin"

TARGET_SR      = 16000
TARGET_SAMPLES = TARGET_SR * 30
INT16_MIN = -32768
INT16_MAX = 32767


def load_as_mono16k(path: Path) -> np.ndarray:
    data, sr = sf.read(str(path), dtype="int16", always_2d=True)
    mono = data[:, 0]
    if sr != TARGET_SR:
        if sr % TARGET_SR == 0:
            down = sr // TARGET_SR
            mono = resample_poly(mono.astype(np.float64), 1, down)
            mono = np.clip(np.round(mono), INT16_MIN, INT16_MAX).astype(np.int16)
        else:
            raise ValueError(f"{path}: unsupported sr {sr}, must be a multiple of {TARGET_SR}")
    if mono.shape[0] >= TARGET_SAMPLES:
        mono = mono[:TARGET_SAMPLES]
    else:
        raise ValueError(f"{path}: too short ({mono.shape[0]} < {TARGET_SAMPLES} samples)")
    return mono


def mix_and_write(speech: np.ndarray, music: np.ndarray, out_path: Path) -> int:
    s32 = speech.astype(np.int32) + music.astype(np.int32)
    clipped = int(np.sum((s32 > INT16_MAX) | (s32 < INT16_MIN)))
    s16 = np.clip(s32, INT16_MIN, INT16_MAX).astype(np.int16)
    sf.write(str(out_path), s16, TARGET_SR, subtype="PCM_16")
    return clipped


def main(root: Path) -> None:
    speech_dir = root / "speech"
    music_root = root / "music"
    out_root   = root / "mixed"

    if not speech_dir.is_dir():
        print(f"error: speech dir not found: {speech_dir}", file=sys.stderr)
        sys.exit(1)
    if not music_root.is_dir():
        print(f"error: music dir not found: {music_root}", file=sys.stderr)
        sys.exit(1)

    speech_paths = sorted(speech_dir.glob("*.wav"))
    speeches = {p.stem: load_as_mono16k(p) for p in speech_paths}
    print(f"loaded {len(speeches)} speech files from {speech_dir}")

    vol_dirs = sorted(p for p in music_root.iterdir() if p.is_dir())
    print(f"vol dirs: {[d.name for d in vol_dirs]}")
    print(f"output root: {out_root}")

    total_out = total_samples = total_clipped = 0

    for vd in vol_dirs:
        out_dir = out_root / vd.name
        out_dir.mkdir(parents=True, exist_ok=True)
        music_files = sorted(vd.glob("*.wav"))
        for mp in music_files:
            music = load_as_mono16k(mp)
            for sname, speech in speeches.items():
                out_name = f"{sname}__{mp.stem}.wav"
                clipped = mix_and_write(speech, music, out_dir / out_name)
                total_out += 1
                total_samples += TARGET_SAMPLES
                total_clipped += clipped
        print(
            f"  {vd.name:>6}: {len(music_files)*len(speeches)} outputs  "
            f"clip_so_far={total_clipped} ({100*total_clipped/max(total_samples,1):.3f}%)"
        )

    print(
        f"done. files={total_out}  clipped_samples={total_clipped}/"
        f"{total_samples} ({100*total_clipped/max(total_samples,1):.3f}%)"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT,
                        help=f"数据根目录，需含 speech/ 和 music/<vol>/ 子目录（默认: {DEFAULT_ROOT}）")
    args = parser.parse_args()
    main(args.root)
