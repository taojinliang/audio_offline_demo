#!/usr/bin/env python3
"""THD+N（Total Harmonic Distortion + Noise）测量：纯音输入下的失真量化。

为什么需要：
  AGC 的软压缩 / 限幅器（SoftClip、tanh 等）会引入非线性，把纯正弦输入变出谐波分量。
  这些谐波在真实音乐里也存在但混在内容里听不出，但纯音测试能直接量化。

THD+N 定义：
  THD+N% = sqrt((总能量 - 基频能量) / 基频能量) × 100

  也可以用 dB：THD+N dB = 20*log10(THD+N 比值)，越负越好（更纯）

  典型参考值：
    - 高端 DAC：< 0.001% (-100 dB)
    - 普通消费品：< 0.1% (-60 dB)
    - 软压缩器（轻度）：0.5~2% (-46 ~ -34 dB)
    - 硬限幅：5%+ (-26 dB+)

用法：
  # 1. 合成纯音输入
  python3 thd_n.py --gen-tone /tmp/tone.wav --freq 1000 --level-db -12 --dur 3
  # 2. 用 demo 处理
  ./build/audio_offline_demo /tmp/tone.wav /tmp/v1.wav /tmp/v2.wav
  # 3. 测失真
  python3 thd_n.py --input /tmp/tone.wav --processed /tmp/v1.wav --label V1 \\
                                          --processed /tmp/v2.wav --label V2 --freq 1000

  # 或者 --auto-pipeline 一次跑完（需要传 demo 路径）
  python3 thd_n.py --auto-pipeline --demo /path/to/audio_offline_demo --output /tmp/thd
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys

import numpy as np
import soundfile as sf


SR_DEFAULT = 48000


# ----- 信号合成 -----

def synth_tone(freq: float, level_db: float, dur_s: float, sr: int = SR_DEFAULT) -> np.ndarray:
    t = np.arange(int(dur_s * sr)) / sr
    amp = 10 ** (level_db / 20.0)
    sig = amp * np.sin(2 * math.pi * freq * t)
    return np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)


def write_wav(path: str, data: np.ndarray, sr: int = SR_DEFAULT) -> None:
    sf.write(path, data, sr, subtype='PCM_16')


# ----- THD+N 计算 -----

def measure_thd_n(audio: np.ndarray, sr: int, fundamental_hz: float,
                  exclude_dc_hz: float = 10.0,
                  bandwidth_hi_hz: float = 20000.0) -> tuple[float, float]:
    """对一段音频做 FFT，分离基频与噪声+谐波，返回 (thd_n_pct, thd_n_db)。

    步骤：
      1. 用 Hann 窗减少频谱泄漏
      2. FFT 得到幅度谱
      3. 找 fundamental_hz 对应的 bin（取邻近 ±2 bin 当作基频，避免泄漏漏算）
      4. 在 [exclude_dc_hz, bandwidth_hi_hz] 范围内统计：
         - signal_power = 基频 ±2 bin 的能量
         - noise_distortion_power = 范围内剩余的能量
      5. ratio = sqrt(noise_distortion_power / signal_power)
    """
    if audio.dtype == np.int16:
        x = audio.astype(np.float64) / 32768.0
    else:
        x = audio.astype(np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)

    # 跳过启动暂态（前 100ms）让 AGC 稳定
    skip = min(int(0.1 * sr), len(x) // 4)
    x = x[skip:]
    if len(x) < 2048:
        return float('nan'), float('nan')

    # Hann 窗
    n = len(x)
    win = 0.5 * (1 - np.cos(2 * math.pi * np.arange(n) / (n - 1)))
    xw = x * win

    fft = np.fft.rfft(xw)
    mag_sq = np.abs(fft) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / sr)

    # 用 ±2 bin 容差找基频，避免窗泄漏漏算
    fund_bin = int(round(fundamental_hz * n / sr))
    bin_tol = 2

    # 频段 mask：DC 与超带宽外的 bin 不参与
    in_band = (freqs >= exclude_dc_hz) & (freqs <= bandwidth_hi_hz)

    # 基频 mask：fund_bin ± bin_tol
    fund_mask = np.zeros_like(mag_sq, dtype=bool)
    lo = max(0, fund_bin - bin_tol)
    hi = min(len(mag_sq), fund_bin + bin_tol + 1)
    fund_mask[lo:hi] = True
    fund_mask &= in_band

    signal_power = float(np.sum(mag_sq[fund_mask]))
    noise_dist_power = float(np.sum(mag_sq[in_band & ~fund_mask]))

    if signal_power <= 1e-20:
        return float('nan'), float('nan')

    ratio = math.sqrt(noise_dist_power / signal_power)
    pct = ratio * 100.0
    db = 20.0 * math.log10(ratio + 1e-12)
    return pct, db


# ----- 自动流水线 -----

def auto_pipeline(demo_bin: str, output_dir: str, freq: float, level_db: float, dur_s: float) -> int:
    os.makedirs(output_dir, exist_ok=True)
    tone_path = os.path.join(output_dir, f'tone_{int(freq)}hz_{int(level_db)}dB.wav')
    v1_path = os.path.join(output_dir, 'thd_v1.wav')
    v2_path = os.path.join(output_dir, 'thd_v2.wav')

    # 1. 合成
    write_wav(tone_path, synth_tone(freq, level_db, dur_s))
    print(f'[thd] 合成纯音: {tone_path}  ({freq} Hz @ {level_db} dBFS, {dur_s}s)')

    # 2. demo 跑
    env = os.environ.copy()
    env['AUDIO_DEMO_QUIET'] = '1'
    r = subprocess.run([demo_bin, tone_path, v1_path, v2_path],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        return r.returncode

    # 3. 测原始 + V1 + V2
    print()
    for label, path in [('original', tone_path), ('V1', v1_path), ('V2', v2_path)]:
        audio, sr = sf.read(path, dtype='int16', always_2d=False)
        pct, db = measure_thd_n(audio, sr, freq)
        print(f'  {label:10s}  THD+N = {pct:7.4f}%   ({db:+6.1f} dB)')
    return 0


# ----- CLI -----

def parse_args(argv):
    ap = argparse.ArgumentParser(description='THD+N 失真测量', formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_mutually_exclusive_group(required=True)
    sub.add_argument('--gen-tone', metavar='OUT.wav', help='合成测试纯音 WAV 并退出')
    sub.add_argument('--input', metavar='ORIG.wav', help='给定原始纯音 + processed，分别测 THD+N')
    sub.add_argument('--auto-pipeline', action='store_true', help='合成 → 跑 demo → 测，一条龙')

    ap.add_argument('--freq', type=float, default=1000.0, help='测试频率 Hz（默认 1000）')
    ap.add_argument('--level-db', type=float, default=-12.0, help='测试电平 dBFS（默认 -12）')
    ap.add_argument('--dur', type=float, default=3.0, help='时长（秒，默认 3）')

    ap.add_argument('--processed', action='append', default=[], help='处理后音频，可重复')
    ap.add_argument('--label', action='append', default=[], help='与 --processed 配对的标签')

    # auto-pipeline 用
    ap.add_argument('--demo', help='audio_offline_demo 二进制（auto-pipeline 必需）')
    ap.add_argument('--output', default='./thd_eval', help='auto-pipeline 输出目录')
    return ap.parse_args(argv)


def main(argv) -> int:
    args = parse_args(argv)

    if args.gen_tone:
        write_wav(args.gen_tone, synth_tone(args.freq, args.level_db, args.dur))
        print(f'已写入: {args.gen_tone}  ({args.freq} Hz @ {args.level_db} dBFS, {args.dur}s)')
        return 0

    if args.auto_pipeline:
        if not args.demo or not os.access(args.demo, os.X_OK):
            print('错误：--auto-pipeline 需要 --demo <可执行 demo 路径>', file=sys.stderr)
            return 2
        return auto_pipeline(args.demo, args.output, args.freq, args.level_db, args.dur)

    # --input + --processed 模式
    orig, sr = sf.read(args.input, dtype='int16', always_2d=False)
    pct0, db0 = measure_thd_n(orig, sr, args.freq)
    print(f'原始 ({args.input}):')
    print(f'  THD+N = {pct0:7.4f}%   ({db0:+6.1f} dB)')

    labels = args.label if args.label else [f'p{i+1}' for i in range(len(args.processed))]
    if len(labels) < len(args.processed):
        labels += [f'p{i+1}' for i in range(len(labels), len(args.processed))]

    print()
    print('处理后:')
    for path, label in zip(args.processed, labels):
        a, s = sf.read(path, dtype='int16', always_2d=False)
        pct, db = measure_thd_n(a, s, args.freq)
        delta_db = db - db0
        worse = '↑失真增加' if delta_db > 0.5 else ('↓失真减少' if delta_db < -0.5 else '~ 持平')
        print(f'  {label:10s}  THD+N = {pct:7.4f}%   ({db:+6.1f} dB)   ΔdB={delta_db:+5.1f}   {worse}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
