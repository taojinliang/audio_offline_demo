#!/usr/bin/env python3
"""Gain Reduction Histogram：从 input/output 包络反推每帧 gain，输出分布与统计。

为什么需要：
  evaluate.py 给"结果指标"，但不告诉你 AGC 在素材上"具体做了什么"。Gain Histogram 直接
  量化了：
    - AGC 平均拉升/压制了多少 dB
    - 多少时间在抬升 vs 下压
    - 最大抬升/最大下压（极端值）
    - gain 是否抖动（Jain 风评估）

实现：
  通过 input vs output 的 RMS 包络反推 gain（不需要算法 dump 接口）：
    gain(t) ≈ output_envelope_db(t) − input_envelope_db(t)

用法：
  python3 gain_histogram.py --input original.wav \\
      --processed v1.wav --label V1 \\
      --processed v2.wav --label V2

  python3 gain_histogram.py --input ... --processed ... --csv trace.csv
"""

from __future__ import annotations

import argparse
import math
import sys

import numpy as np
import soundfile as sf


def envelope_db(audio: np.ndarray, sr: int, win_ms: float = 30.0) -> np.ndarray:
    """对音频做 win_ms RMS 平滑，返回 dBFS 时序。"""
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if audio.dtype == np.int16:
        x = audio.astype(np.float64) / 32768.0
    else:
        x = audio.astype(np.float64)
    alpha = 1.0 - math.exp(-1.0 / (win_ms * 1e-3 * sr))
    env_sq = np.empty_like(x)
    prev = 0.0
    for i, v in enumerate(x):
        prev = (1.0 - alpha) * prev + alpha * (v * v)
        env_sq[i] = prev
    rms = np.sqrt(env_sq + 1e-12)
    return 20.0 * np.log10(rms + 1e-12)


def compute_gain(input_audio: np.ndarray, output_audio: np.ndarray, sr: int,
                 win_ms: float = 30.0, silence_floor_db: float = -60.0) -> np.ndarray:
    """gain(t) = output_db − input_db；input 低于 silence_floor 的帧标记为 NaN（无意义）。"""
    in_env = envelope_db(input_audio, sr, win_ms)
    out_env = envelope_db(output_audio, sr, win_ms)
    n = min(len(in_env), len(out_env))
    in_env = in_env[:n]
    out_env = out_env[:n]
    gain = out_env - in_env
    gain[in_env < silence_floor_db] = np.nan  # 静音段 gain 不可信
    # 跳过 IIR 暖机
    skip = min(int(0.1 * sr), n // 4)
    gain[:skip] = np.nan
    return gain


def render_ascii_histogram(gain: np.ndarray, bin_width_db: float = 1.0,
                           range_db: tuple[float, float] = (-15.0, 25.0),
                           bar_width: int = 40) -> str:
    valid = gain[~np.isnan(gain)]
    if valid.size == 0:
        return '  (no valid gain samples)'

    bins = np.arange(range_db[0], range_db[1] + bin_width_db, bin_width_db)
    counts, edges = np.histogram(valid, bins=bins)
    total = counts.sum()
    if total == 0:
        return '  (no samples in range)'

    max_count = counts.max()
    lines = []
    for i, c in enumerate(counts):
        if c == 0 and not (range_db[0] <= edges[i] <= range_db[1]):
            continue
        bar_len = int(round(bar_width * c / max_count)) if max_count > 0 else 0
        pct = 100.0 * c / total
        marker = '|0|' if abs(edges[i]) < bin_width_db / 2 else '   '
        lines.append(f'  {edges[i]:+6.1f} dB {marker} {"█" * bar_len:<{bar_width}}  {c:>8d}  ({pct:5.2f}%)')
    return '\n'.join(lines)


def gain_stats(gain: np.ndarray) -> dict:
    """计算 gain 时序的统计量。"""
    valid = gain[~np.isnan(gain)]
    if valid.size == 0:
        return {}
    return {
        'mean':       float(np.mean(valid)),
        'median':     float(np.median(valid)),
        'std':        float(np.std(valid)),
        'p10':        float(np.percentile(valid, 10)),
        'p90':        float(np.percentile(valid, 90)),
        'min':        float(np.min(valid)),
        'max':        float(np.max(valid)),
        'pct_boost':  float(100.0 * np.sum(valid > 1.0) / valid.size),  # 抬升占比 (>+1dB)
        'pct_cut':    float(100.0 * np.sum(valid < -1.0) / valid.size),  # 下压占比 (<-1dB)
        'pct_neutral': float(100.0 * np.sum(np.abs(valid) <= 1.0) / valid.size),
    }


def parse_args(argv):
    ap = argparse.ArgumentParser(description='Gain Reduction Histogram', formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', required=True, help='原始音频')
    ap.add_argument('--processed', required=True, action='append', help='处理后音频，可重复')
    ap.add_argument('--label', action='append', default=[], help='与 --processed 配对的标签')
    ap.add_argument('--win-ms', type=float, default=30.0, help='RMS 包络窗口（ms，默认 30）')
    ap.add_argument('--csv', help='可选：把 gain 时序输出到 CSV')
    return ap.parse_args(argv)


def main(argv) -> int:
    args = parse_args(argv)

    in_audio, in_sr = sf.read(args.input, always_2d=False)
    print(f'输入: {args.input}  ({in_sr} Hz, {len(in_audio)/in_sr:.2f}s)')
    print()

    labels = args.label if args.label else [f'p{i+1}' for i in range(len(args.processed))]
    if len(labels) < len(args.processed):
        labels += [f'p{i+1}' for i in range(len(labels), len(args.processed))]

    traces = {}
    for path, label in zip(args.processed, labels):
        proc_audio, proc_sr = sf.read(path, always_2d=False)
        if proc_sr != in_sr:
            print(f'警告：{label} 采样率 {proc_sr} 与输入 {in_sr} 不一致，跳过', file=sys.stderr)
            continue
        gain = compute_gain(in_audio, proc_audio, in_sr, args.win_ms)
        stats = gain_stats(gain)
        if not stats:
            print(f'{label}: 无有效 gain 数据')
            continue

        print(f'=== {label} ===')
        print(f'  mean={stats["mean"]:+.2f} dB   median={stats["median"]:+.2f} dB   std={stats["std"]:.2f}')
        print(f'  range: [{stats["min"]:+.2f}, {stats["max"]:+.2f}] dB    p10/p90: [{stats["p10"]:+.2f}, {stats["p90"]:+.2f}]')
        print(f'  时间占比: 抬升 (>+1dB) {stats["pct_boost"]:5.1f}%   下压 (<-1dB) {stats["pct_cut"]:5.1f}%   中性 {stats["pct_neutral"]:5.1f}%')
        print()
        print('  gain 直方图：')
        print(render_ascii_histogram(gain))
        print()
        traces[label] = gain

    # 跨样本对比小结
    if len(traces) >= 2:
        print('对比小结：')
        for lbl, g in traces.items():
            v = g[~np.isnan(g)]
            print(f'  {lbl:10s}  mean={float(np.mean(v)):+.2f} dB   |gain|_max={float(np.max(np.abs(v))):.2f} dB   active={100*np.mean(np.abs(v)>1.0):.1f}%')

    if args.csv:
        n = min(len(t) for t in traces.values())
        labels_csv = list(traces.keys())
        with open(args.csv, 'w') as f:
            f.write('time_ms,' + ','.join(labels_csv) + '\n')
            step = max(1, in_sr // 100)
            for i in range(0, n, step):
                row = [f'{i*1000.0/in_sr:.2f}']
                for lbl in labels_csv:
                    val = traces[lbl][i]
                    row.append(f'{val:.3f}' if not math.isnan(val) else '')
                f.write(','.join(row) + '\n')
        print(f'\nCSV 已写入: {args.csv}')

    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
