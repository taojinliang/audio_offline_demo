#!/usr/bin/env python3
"""阶跃响应测量：合成 step input → 调 demo 跑 V1/V2 → 测增益收敛时间。

衡量 AGC 算法的 attack/release 实际行为，是稳态指标（evaluate.py）的关键补充。

用法：
  python3 step_response.py --demo /path/to/audio_offline_demo --output /tmp/step_eval
  python3 step_response.py --demo ... --from-db -10 --to-db -30 --tag release
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

import numpy as np
import soundfile as sf


SR = 48000  # 阶跃信号统一用 48k 单声道（demo 与 V2 算法都按真实 Fs 自适应）
TONE_HZ = 440  # 测试音载波


@dataclass
class StepMetrics:
    t63_ms: float       # gain 达到目标 63% 时间（一阶时间常数 τ）
    t95_ms: float       # gain 达到目标 95% 时间（3τ，可闻"对齐"点）
    t99_ms: float       # gain 达到目标 99% 时间
    overshoot_db: float # 收敛过冲（>0 表示有振铃；负值表示未到位）
    steady_db: float    # 收敛后稳态输出 dB
    initial_db: float   # 阶跃前一刻稳态输出 dB


# ------------- 信号合成 -------------

def synth_step_tone(from_db: float, to_db: float, dur_each_s: float = 3.0) -> np.ndarray:
    """合成 stepped tone：前 dur_each_s 秒 from_db，后 dur_each_s 秒 to_db。
    用 440Hz 正弦做载波，方便后面用包络追踪。"""
    n_each = int(dur_each_s * SR)
    t1 = np.arange(n_each) / SR
    t2 = np.arange(n_each) / SR
    a1 = 10 ** (from_db / 20.0)
    a2 = 10 ** (to_db / 20.0)
    # 用连续相位拼接，避免阶跃处由波形不连续引入额外瞬态
    phase_offset = 2 * math.pi * TONE_HZ * dur_each_s
    s1 = a1 * np.sin(2 * math.pi * TONE_HZ * t1)
    s2 = a2 * np.sin(2 * math.pi * TONE_HZ * t2 + phase_offset)
    sig = np.concatenate([s1, s2])
    sig16 = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    return sig16


# ------------- 包络与 gain 提取 -------------

def envelope_db(audio: np.ndarray, sr: int, win_ms: float = 30.0) -> np.ndarray:
    """对 int16 音频做窗 win_ms 的 RMS 平滑，返回 dBFS 时序（每个样本一个值）。"""
    x = audio.astype(np.float64) / 32768.0
    alpha = 1.0 - math.exp(-1.0 / (win_ms * 1e-3 * sr))
    env_sq = np.empty_like(x)
    prev = 0.0
    for i, v in enumerate(x):
        prev = (1.0 - alpha) * prev + alpha * (v * v)
        env_sq[i] = prev
    rms = np.sqrt(env_sq + 1e-12)
    return 20.0 * np.log10(rms + 1e-12)


def measure_step_response(input_audio: np.ndarray, output_audio: np.ndarray,
                          sr: int, step_at_s: float) -> StepMetrics:
    """测量阶跃响应：
       input_audio 已知是阶跃信号（前 step_at_s 一段 / 后另一段），
       output_audio 是 AGC 处理后的输出。
       gain(t) ≈ output_envelope_db(t) - input_envelope_db(t)。
    """
    in_env = envelope_db(input_audio, sr, win_ms=20.0)
    out_env = envelope_db(output_audio, sr, win_ms=20.0)
    n = min(len(in_env), len(out_env))
    in_env = in_env[:n]
    out_env = out_env[:n]
    gain = out_env - in_env  # dB

    step_idx = int(step_at_s * sr)
    # 阶跃前最后 200ms 的稳态：忽略最后 50ms 防 IIR 提前响应
    pre_settled = gain[max(0, step_idx - int(0.20 * sr)) : max(0, step_idx - int(0.05 * sr))]
    initial_db = float(np.mean(pre_settled)) if pre_settled.size else 0.0

    # 阶跃后最后 500ms 的稳态：取尾部认为已收敛
    post_settled = gain[step_idx + int(0.5 * sr):]
    if post_settled.size < sr // 10:
        # 后段不够，取最后 1/3
        post_settled = gain[int(2 * n / 3):]
    steady_db = float(np.mean(post_settled[-int(0.5 * sr):])) if post_settled.size else float('nan')

    delta = steady_db - initial_db
    if abs(delta) < 0.1:
        # 阶跃未引起明显增益变化，退化处理
        return StepMetrics(t63_ms=float('nan'), t95_ms=float('nan'), t99_ms=float('nan'),
                           overshoot_db=0.0, steady_db=steady_db, initial_db=initial_db)

    # 在 step_idx 之后，找 gain 第一次跨越 initial + r * delta 的时间
    post = gain[step_idx:]

    def find_cross_ms(ratio: float) -> float:
        target = initial_db + ratio * delta
        # 阶跃方向：delta>0 (up) 找首次 >= target；delta<0 (down) 找首次 <= target
        if delta > 0:
            mask = post >= target
        else:
            mask = post <= target
        idx = np.argmax(mask) if mask.any() else -1
        if idx < 0 or not mask[idx]:
            return float('nan')
        return idx * 1000.0 / sr

    t63 = find_cross_ms(0.632)
    t95 = find_cross_ms(0.95)
    t99 = find_cross_ms(0.99)

    # 过冲：post 段越过 steady 之后的最大 overshoot
    if delta > 0:
        overshoot = float(max(0.0, np.max(post) - steady_db))
    else:
        overshoot = float(max(0.0, steady_db - np.min(post)))

    return StepMetrics(t63, t95, t99, overshoot, steady_db, initial_db)


# ------------- gain trace CSV -------------

def write_gain_csv(path: str, sr: int, traces: dict) -> None:
    """traces: { 'V1_gain_db': np.array, 'V2_gain_db': np.array, ... }"""
    keys = list(traces.keys())
    n = min(len(v) for v in traces.values())
    with open(path, 'w') as f:
        f.write('time_ms,' + ','.join(keys) + '\n')
        # 100Hz 采样输出（每 sr/100 个样本一行）
        step = max(1, sr // 100)
        for i in range(0, n, step):
            row = [f'{i * 1000.0 / sr:.2f}']
            for k in keys:
                row.append(f'{traces[k][i]:.3f}')
            f.write(','.join(row) + '\n')


# ------------- 主流程 -------------

def run_demo(demo_bin: str, in_wav: str, out_v1: str, out_v2: str) -> int:
    env = os.environ.copy()
    env['AUDIO_DEMO_QUIET'] = '1'
    r = subprocess.run([demo_bin, in_wav, out_v1, out_v2],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
    return r.returncode


def fmt_metrics(name: str, m: StepMetrics) -> str:
    def f(v):
        if isinstance(v, float) and math.isnan(v):
            return '   n/a'
        return f'{v:7.1f}'
    return (f'  {name}:\n'
            f'    T63%       = {f(m.t63_ms)} ms    ← gain 达到目标 63% 时间（一阶 τ）\n'
            f'    T95%       = {f(m.t95_ms)} ms    ← 3τ，可闻"对齐"点\n'
            f'    T99%       = {f(m.t99_ms)} ms\n'
            f'    overshoot  = {m.overshoot_db:7.2f} dB    ← 过冲（>0 振铃）\n'
            f'    initial_db = {m.initial_db:7.2f}\n'
            f'    steady_db  = {m.steady_db:7.2f}\n')


def main() -> int:
    ap = argparse.ArgumentParser(description='AGC 阶跃响应测量')
    ap.add_argument('--demo', required=True, help='audio_offline_demo 二进制路径')
    ap.add_argument('--output', default='./step_eval', help='输出目录')
    ap.add_argument('--from-db', type=float, default=-30.0, help='阶跃前电平 dBFS')
    ap.add_argument('--to-db', type=float, default=-10.0, help='阶跃后电平 dBFS')
    ap.add_argument('--dur-each', type=float, default=3.0, help='每段时长（秒）')
    ap.add_argument('--tag', default=None, help='输出文件名标签（默认 attack/release 自动判断）')
    args = ap.parse_args()

    if not os.path.isfile(args.demo) or not os.access(args.demo, os.X_OK):
        sys.stderr.write(f'demo 二进制不可执行: {args.demo}\n')
        return 1

    os.makedirs(args.output, exist_ok=True)
    auto_tag = 'attack' if args.to_db > args.from_db else 'release'
    tag = args.tag or auto_tag

    in_wav = os.path.join(args.output, f'step_input_{tag}.wav')
    out_v1 = os.path.join(args.output, f'step_v1_{tag}.wav')
    out_v2 = os.path.join(args.output, f'step_v2_{tag}.wav')
    csv_path = os.path.join(args.output, f'gain_trace_{tag}.csv')

    # 1) 合成阶跃信号
    sig = synth_step_tone(args.from_db, args.to_db, args.dur_each)
    sf.write(in_wav, sig, SR, subtype='PCM_16')
    print(f'[step] Generated step input: {in_wav}')
    print(f'       前 {args.dur_each}s = {args.from_db} dBFS, 后 {args.dur_each}s = {args.to_db} dBFS')

    # 2) 跑 demo
    rc = run_demo(args.demo, in_wav, out_v1, out_v2)
    if rc != 0:
        sys.stderr.write(f'demo failed (rc={rc})\n')
        return rc

    # 3) 测量
    in_audio, sr_in = sf.read(in_wav, dtype='int16', always_2d=False)
    v1_audio, _ = sf.read(out_v1, dtype='int16', always_2d=False)
    v2_audio, _ = sf.read(out_v2, dtype='int16', always_2d=False)
    assert sr_in == SR

    v1_metrics = measure_step_response(in_audio, v1_audio, SR, args.dur_each)
    v2_metrics = measure_step_response(in_audio, v2_audio, SR, args.dur_each)

    print(f'\n[step] V1 {tag} response:')
    print(fmt_metrics('V1', v1_metrics))
    print(f'[step] V2 {tag} response:')
    print(fmt_metrics('V2', v2_metrics))

    # 4) gain trace CSV
    in_env = envelope_db(in_audio, SR, 20.0)
    v1_env = envelope_db(v1_audio, SR, 20.0)
    v2_env = envelope_db(v2_audio, SR, 20.0)
    n = min(len(in_env), len(v1_env), len(v2_env))
    write_gain_csv(csv_path, SR, {
        'V1_gain_db': v1_env[:n] - in_env[:n],
        'V2_gain_db': v2_env[:n] - in_env[:n],
        'input_db':   in_env[:n],
    })
    print(f'[step] gain trace CSV: {csv_path}')

    # 5) 对比小结
    print(f'\n[step] 对比小结（{tag}）:')
    if not math.isnan(v1_metrics.t95_ms) and not math.isnan(v2_metrics.t95_ms):
        ratio = v1_metrics.t95_ms / max(1.0, v2_metrics.t95_ms)
        which = 'V2 比 V1 快' if ratio > 1 else 'V1 比 V2 快'
        print(f'  T95% 速度比: {which} {ratio:.2f}x')
    print(f'  steady 偏差: V1={v1_metrics.steady_db:+.2f} dB, V2={v2_metrics.steady_db:+.2f} dB')

    return 0


if __name__ == '__main__':
    sys.exit(main())
