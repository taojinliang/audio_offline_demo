#!/usr/bin/env python3
"""PESQ（ITU-T P.862）主观感知质量评测：与"理想响度归一参考"对比。

为什么需要：
  evaluate.py 测的都是客观稳态指标（响度、动态、泵浦），但**听感**好坏不一定能从这些数字
  直接读出。PESQ 是国际电信联盟标准，与 MOS（Mean Opinion Score）主观打分高度相关，
  常用于评估编解码器、降噪、AGC 等的感知质量损失。

参考信号怎么定？
  AGC 改变了响度（这是它的"功能"，不是失真），所以不能直接拿原始音频做参考——会被 PESQ
  当成"音量不一致"扣分。本工具的做法：
    1. 把原始音频用线性增益归一化到 target_lufs（无失真，理想 AGC 的等效行为）
    2. 用归一化后的音频作为参考
    3. PESQ(reference, V1_output) 与 PESQ(reference, V2_output) 对比
    4. 谁的分数更高，谁更接近"无失真理想归一"

PESQ 输入要求：
  - 8k 单声道（窄带 NB）或 16k 单声道（宽带 WB）
  - 本工具自动 resample 到 16k WB 模式

用法：
  python3 pesq_score.py --reference original.wav \\
      --processed v1.wav --label V1 \\
      --processed v2.wav --label V2 \\
      --target-lufs -16
"""

from __future__ import annotations

import argparse
import math
import sys

import numpy as np
import soundfile as sf
import pyloudnorm as pyln
from scipy.signal import resample_poly

try:
    from pesq import pesq, NoUtterancesError, BufferTooShortError
    _HAVE_PESQ = True
except ImportError:
    _HAVE_PESQ = False


def load_mono(path: str) -> tuple[np.ndarray, int]:
    audio, sr = sf.read(path, always_2d=True)
    mono = audio.mean(axis=1).astype(np.float32)
    return mono, sr


def normalize_to_target_lufs(audio: np.ndarray, sr: int, target_lufs: float) -> np.ndarray:
    """对参考信号施加纯线性增益，把整片响度对齐到 target_lufs。
       这模拟了"完美 AGC"——只调音量、不引入失真。"""
    meter = pyln.Meter(sr)
    try:
        integrated = meter.integrated_loudness(audio)
    except Exception:
        return audio
    if not math.isfinite(integrated) or integrated <= -70:
        return audio
    gain_db = target_lufs - integrated
    gain_linear = 10 ** (gain_db / 20.0)
    return (audio * gain_linear).astype(np.float32)


def to_pesq_input(audio: np.ndarray, sr: int, target_sr: int = 16000) -> np.ndarray:
    """resample 到 PESQ 要求的采样率（NB=8000, WB=16000），并 clip 到 [-1, 1]。"""
    if sr != target_sr:
        audio = resample_poly(audio, target_sr, sr)
    return np.clip(audio, -1.0, 1.0).astype(np.float32)


def compute_pesq(ref: np.ndarray, deg: np.ndarray, sr: int = 16000, mode: str = 'wb') -> float:
    """计算 PESQ 分。
       wb: 宽带（16k）→ 范围 1.04 ~ 4.64
       nb: 窄带（8k） → 范围 -0.5 ~ 4.5
    """
    n = min(len(ref), len(deg))
    if n < sr * 2:  # PESQ 至少需要 ~2s 的音频
        return float('nan')
    return pesq(sr, ref[:n], deg[:n], mode)


def interpret_score(score: float, mode: str) -> str:
    """把 PESQ 数字转成可读描述（MOS 等价）。"""
    if math.isnan(score):
        return 'n/a (太短或对齐失败)'
    if mode == 'wb':
        # WB-PESQ 的解读（参考 ITU-T P.862.2）
        if score >= 4.0: return '极好（接近原始）'
        if score >= 3.5: return '好（轻微可闻劣化）'
        if score >= 3.0: return '可接受（明显劣化但不烦人）'
        if score >= 2.5: return '一般（劣化烦人）'
        return '差（明显失真/音质损伤）'
    else:
        if score >= 3.8: return '极好'
        if score >= 3.0: return '好'
        if score >= 2.5: return '可接受'
        return '差'


def parse_args(argv):
    ap = argparse.ArgumentParser(description='PESQ 感知质量评测', formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--reference', required=True, help='原始音频（会被归一到 target-lufs 作参考）')
    ap.add_argument('--processed', required=True, action='append', help='处理后音频（可重复）')
    ap.add_argument('--label', action='append', default=[], help='与 --processed 配对的标签')
    ap.add_argument('--target-lufs', type=float, default=-16.0,
                    help='参考信号归一目标（应与 AGC 的 TargetLevelDbfs 一致；默认 -16）')
    ap.add_argument('--mode', choices=['wb', 'nb'], default='wb', help='PESQ 模式：wb=16k，nb=8k')
    return ap.parse_args(argv)


def main(argv) -> int:
    if not _HAVE_PESQ:
        print('错误：pesq 未安装。请：pip3 install pesq', file=sys.stderr)
        return 2

    args = parse_args(argv)
    target_sr = 16000 if args.mode == 'wb' else 8000

    # 1. 加载并归一参考
    ref_mono, ref_sr = load_mono(args.reference)
    ref_norm = normalize_to_target_lufs(ref_mono, ref_sr, args.target_lufs)
    ref_pesq = to_pesq_input(ref_norm, ref_sr, target_sr)

    print(f'参考: {args.reference}')
    print(f'  原始 LUFS-I → 归一到 {args.target_lufs} LUFS')
    print(f'  PESQ 模式: {args.mode.upper()} ({target_sr} Hz, mono)')
    print()

    # 2. 对每个 processed 文件算 PESQ
    labels = args.label if args.label else [f'p{i+1}' for i in range(len(args.processed))]
    if len(labels) < len(args.processed):
        labels += [f'p{i+1}' for i in range(len(labels), len(args.processed))]

    results = []
    for proc_path, label in zip(args.processed, labels):
        proc_mono, proc_sr = load_mono(proc_path)
        proc_pesq = to_pesq_input(proc_mono, proc_sr, target_sr)
        try:
            score = compute_pesq(ref_pesq, proc_pesq, target_sr, args.mode)
        except (NoUtterancesError, BufferTooShortError) as e:
            print(f'{label}: PESQ 失败 ({type(e).__name__})')
            results.append((label, float('nan')))
            continue
        except Exception as e:
            print(f'{label}: PESQ 异常 ({e})')
            results.append((label, float('nan')))
            continue

        desc = interpret_score(score, args.mode)
        print(f'{label:8s}  PESQ-{args.mode.upper()} = {score:.3f}    [{desc}]')
        results.append((label, score))

    # 3. 对比小结
    if len(results) >= 2:
        print()
        print('对比小结：')
        valid = [(lbl, s) for lbl, s in results if not math.isnan(s)]
        if len(valid) >= 2:
            valid.sort(key=lambda x: -x[1])  # 高分在前
            best_lbl, best_score = valid[0]
            print(f'  最佳: {best_lbl} ({best_score:.3f})')
            for lbl, s in valid[1:]:
                diff = best_score - s
                print(f'  {lbl}: {s:.3f}  (比 {best_lbl} 低 {diff:.3f})')
            print()
            print('  PESQ 解读：')
            print('    差距 < 0.05 → 听感无显著差异')
            print('    差距 0.05~0.20 → 轻微感知差异')
            print('    差距 > 0.20 → 主观可分辨（A/B 盲听能区分）')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
