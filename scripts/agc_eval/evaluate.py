#!/usr/bin/env python3
"""
音量均衡算法离线客观评测脚本。

对一组 WAV/音频文件（或单个文件）计算以下客观指标：

按文件：
  - LUFS-I     Integrated Loudness (BS.1770-4)
  - LUFS-S σ   3s short-term loudness 的标准差（单素材内稳定性）
  - LUFS-M Δ   400ms momentary loudness 的 max−min（瞬时跳变最大值）
  - LRA        Loudness Range（动态范围，10%-95% 分位差）
  - dBTP       True Peak（4x 过采估算）
  - PLR        Peak-to-Loudness Ratio = dBTP − LUFS-I
  - Pump       Pumping Index：包络幅度谱在 2~8Hz 频段的能量比，反映 gain 振荡造成的"呼吸感"
  - DNSMOS     微软 DNS MOS P.835 无参考感知质量（--mos 开关激活）：OVRL / SIG / BAK
  - PESQ-WB    ITU-T P.862 有参考感知质量（--pesq-ref-label 激活，1.04~4.64）

跨文件（≥2 个）：
  - LUFS-I σ   跨样本 integrated loudness 的标准差（核心：均衡器是否把不同源的响度拉一致）

使用：
  python3 evaluate.py file1.wav file2.wav ...
  python3 evaluate.py --label V1 v1_dir/*.wav --label V2 v2_dir/*.wav     # 多组对比
  python3 evaluate.py --csv out.csv file1.wav ...                         # 同时写 CSV
  python3 evaluate.py --mos file1.wav ...                                  # 追加 DNSMOS 评分
  python3 evaluate.py --label original orig/*.wav --label V2 post/*.wav \\
      --pesq-ref-label original                                            # V2 vs 原始 PESQ 对比

依赖：pip install -r requirements.txt
DNSMOS 额外依赖：pip install dnsmos onnxruntime
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
from dataclasses import dataclass, asdict
from typing import List, Optional, Sequence

import numpy as np
import soundfile as sf
import pyloudnorm as pyln
from scipy.signal import resample_poly, lfilter

# ---- DNSMOS（可选，--mos 开关激活）----
# 安装：pip install onnxruntime
# 模型文件首次运行时自动下载到 ~/.cache/dnsmos_p835/
_HAVE_DNSMOS = False
_dnsmos_sig_sess = None   # ONNX session: SIG 分支
_dnsmos_bak_sess = None   # ONNX session: BAK/OVRL 分支

# ---- PESQ（requirements.txt 中已有）----
try:
    from pesq import pesq as _pesq_fn, NoUtterancesError, BufferTooShortError
    _HAVE_PESQ = True
except ImportError:
    _HAVE_PESQ = False


# ---------- 加载 ----------

def load_audio(path: str) -> tuple[np.ndarray, int]:
    """读取音频，返回 (float32 数组, sample_rate)。多声道保留为 (n, ch) 形状。"""
    data, sr = sf.read(path, always_2d=True)
    return data.astype(np.float32, copy=False), sr


# ---------- 指标 ----------

@dataclass
class FileMetrics:
    path: str
    sample_rate: int
    channels: int            # 声道数（信息列；LUFS 校准后声道偏移已在 C++ meter 内吸收）
    duration_s: float
    lufs_i: float            # Integrated LUFS
    lufs_s_std: float        # 3s short-term σ（dB）
    lufs_m_swing: float      # 400ms momentary max−min（dB）
    lra: float               # Loudness Range（LU）
    true_peak_db: float      # True peak（dBTP）
    plr: float               # PLR = true_peak − LUFS-I
    pump_index: float        # 2~8Hz 包络能量占总能量比（×100, 越高越泵浦）
    nf_depth: float = float('nan')   # 安静段底噪深度 = LUFS-I − P10(momentary)，越大=安静段越干净
    dnsmos_ovrl: float = float('nan')  # DNSMOS P.835 总体感知质量 MOS（1~5）
    dnsmos_sig: float = float('nan')   # DNSMOS 语音信号质量
    dnsmos_bak: float = float('nan')   # DNSMOS 背景噪声质量
    pesq_wb: float = float('nan')      # PESQ-WB 有参考感知质量（1.04~4.64）


def compute_lufs_integrated(audio: np.ndarray, sr: int) -> float:
    meter = pyln.Meter(sr)
    try:
        return float(meter.integrated_loudness(audio))
    except ValueError:
        # 太短无法 gating，回退到 momentary 均值
        return float('nan')


def _k_weighting_coefs(sr: int) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """返回 BS.1770 K 加权两段 biquad 的 (b, a) 系数，与 C++ 实现一致。"""
    # 高架（pre-filter）：f0=1681.97Hz, Q=0.7071752, gain=+4dB
    f0_hs, Q_hs, g_db = 1681.974450955533, 0.7071752369554196, 3.999843853973347
    K = math.tan(math.pi * f0_hs / sr)
    Vh = 10 ** (g_db / 20.0)
    Vb = Vh ** 0.499666774155007
    a0 = 1.0 + K / Q_hs + K * K
    b_hs = np.array([
        (Vh + Vb * K / Q_hs + K * K) / a0,
        2.0 * (K * K - Vh) / a0,
        (Vh - Vb * K / Q_hs + K * K) / a0,
    ])
    a_hs = np.array([
        1.0,
        2.0 * (K * K - 1.0) / a0,
        (1.0 - K / Q_hs + K * K) / a0,
    ])
    # RLB 高通：f0=38.13Hz, Q=0.5003
    f0_hp, Q_hp = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0_hp / sr)
    a0 = 1.0 + K / Q_hp + K * K
    b_hp = np.array([1.0 / a0, -2.0 / a0, 1.0 / a0])
    a_hp = np.array([
        1.0,
        2.0 * (K * K - 1.0) / a0,
        (1.0 - K / Q_hp + K * K) / a0,
    ])
    return (b_hs, a_hs), (b_hp, a_hp)


def _k_weight(audio: np.ndarray, sr: int) -> np.ndarray:
    """对每个声道应用 K 加权两段滤波。"""
    (b_hs, a_hs), (b_hp, a_hp) = _k_weighting_coefs(sr)
    if audio.ndim == 2:
        out = np.empty_like(audio)
        for ch in range(audio.shape[1]):
            x = lfilter(b_hs, a_hs, audio[:, ch])
            out[:, ch] = lfilter(b_hp, a_hp, x)
        return out
    else:
        x = lfilter(b_hs, a_hs, audio)
        return lfilter(b_hp, a_hp, x)


def block_loudness(audio: np.ndarray, sr: int, block_ms: int, hop_ms: int) -> np.ndarray:
    """滑动块响度（K 加权 + 块均方，含 -0.691 校准），返回 dB 序列。
    block_ms: 3000=LUFS-S, 400=LUFS-M；hop_ms: 步进。"""
    block_n = int(sr * block_ms / 1000)
    hop_n = max(1, int(sr * hop_ms / 1000))
    if len(audio) < block_n:
        return np.array([])

    k = _k_weight(audio, sr)
    # 多声道：BS.1770 通道加权（前/中权重 1.0，后环绕 1.41）。
    # 这里没有声道布局信息，按等权重求和近似（前后 LR 都是 1.0）。
    if k.ndim == 2:
        ch_sum_sq = np.sum(k ** 2, axis=1)
    else:
        ch_sum_sq = k ** 2

    n_blocks = max(0, (len(ch_sum_sq) - block_n) // hop_n + 1)
    if n_blocks == 0:
        return np.array([])
    out = np.empty(n_blocks, dtype=np.float64)
    for i in range(n_blocks):
        start = i * hop_n
        mean_sq = float(np.mean(ch_sum_sq[start:start + block_n]))
        if mean_sq <= 0:
            out[i] = -120.0
        else:
            out[i] = -0.691 + 10.0 * math.log10(mean_sq)
    return out


def compute_lra(short_term_db: np.ndarray) -> float:
    """BS.1770-3 Loudness Range：先做绝对/相对门限，再取 10%/95% 分位差。"""
    if short_term_db.size == 0:
        return float('nan')
    # 绝对门限 -70 LUFS
    gated = short_term_db[short_term_db > -70.0]
    if gated.size < 2:
        return float('nan')
    # 相对门限：减去 gated 平均的 -20 LU
    rel_threshold = np.mean(gated) - 20.0
    gated2 = gated[gated > rel_threshold]
    if gated2.size < 2:
        return float('nan')
    p10 = np.percentile(gated2, 10)
    p95 = np.percentile(gated2, 95)
    return float(p95 - p10)


def compute_noise_floor_depth(m_series: np.ndarray, lufs_i: float) -> float:
    """安静段底噪深度（dB）= LUFS-I − P10(momentary 响度)。

    - 物理含义：节目电平比"安静段底噪"高出多少 dB。越大 = 安静段相对越深、越干净。
    - 为什么是诊断 AGC 抬升副作用的关键指标：弱信号段 makeup gain 把底噪/嘶声抬起来时，
      安静段（间隙）的 momentary 电平上移 → P10 上移 → depth 缩小。频谱图顶部 HF 雾变亮即对应 depth↓。
    - 用 400ms momentary 序列（比 3s short-term 对短间隙更敏感）；gate > -90 LUFS 只剔除数字静音
      padding（block_loudness 对全零块返回 -120），保留 V1 干净间隙(~-75)与 V2 被抬间隙(~-50)，保证可比。
    """
    if m_series.size == 0 or math.isnan(lufs_i):
        return float('nan')
    valid = m_series[m_series > -90.0]
    if valid.size < 8:
        return float('nan')
    floor = float(np.percentile(valid, 10))
    return lufs_i - floor


_TRUE_PEAK_WINDOW = ('kaiser', 5.0)  # ITU-R BS.1770-4 compliant; mirrors C++ FIR coefficients

def compute_true_peak_db(audio: np.ndarray, sr: int, oversample: int = 4) -> float:
    """4x 过采样后取 |max|，转 dBTP。
    window 固定为 ('kaiser', 5.0)，与 dump_true_peak_fir.py 导出的 C++ 系数严格对齐。
    """
    if audio.ndim == 2:
        peaks = []
        for ch in range(audio.shape[1]):
            up = resample_poly(audio[:, ch], oversample, 1, window=_TRUE_PEAK_WINDOW)
            peaks.append(float(np.max(np.abs(up))))
        peak = max(peaks)
    else:
        up = resample_poly(audio, oversample, 1, window=_TRUE_PEAK_WINDOW)
        peak = float(np.max(np.abs(up)))
    if peak <= 1e-9:
        return -120.0
    return 20.0 * math.log10(peak)


def compute_pumping_index(audio: np.ndarray, sr: int) -> float:
    """
    Pumping Index：
      1) 取包络 = |x| 经 50ms 滑动 RMS
      2) 包络做 FFT
      3) 计算 2~8Hz 能量 / 0.5~30Hz 总能量
    越高代表 gain 在 2~8Hz 频段振荡越强（人耳对此频段最敏感的"呼吸感"）。
    """
    if audio.ndim == 2:
        # 多声道折叠为单声道（取绝对值的最大值，保留瞬态）
        mono = np.max(np.abs(audio), axis=1)
    else:
        mono = np.abs(audio)

    # 50ms 滑动 RMS（用一阶 IIR 近似，alpha = 1 - exp(-1/(0.05*sr))）
    alpha = 1.0 - math.exp(-1.0 / (0.05 * sr))
    env_sq = np.empty_like(mono, dtype=np.float64)
    prev = 0.0
    for i, v in enumerate(mono):
        prev = (1.0 - alpha) * prev + alpha * (v * v)
        env_sq[i] = prev
    env = np.sqrt(env_sq + 1e-12)

    # 剔除 IIR 启动暂态（前 500ms），否则稳态信号的 std 被 ramp-up 拉大、守门失效
    skip = min(int(0.5 * sr), len(env) // 4)
    env_steady = env[skip:]
    if env_steady.size < 64:
        return float('nan')

    # 守门：稳态段内包络变化 < 1% 视为无泵浦
    env_mean = float(np.mean(env_steady))
    env_std = float(np.std(env_steady))
    if env_mean < 1e-6 or env_std / env_mean < 0.01:
        return 0.0

    # 去直流并降采样到 200Hz 足够覆盖 0-100Hz 分析
    target_sr = 200
    if sr > target_sr:
        env_ds = resample_poly(env_steady, target_sr, sr)
    else:
        env_ds = env_steady
        target_sr = sr
    env_ds = env_ds - np.mean(env_ds)

    if len(env_ds) < 64:
        return float('nan')

    # FFT
    n = 1 << (len(env_ds) - 1).bit_length()  # 下一个 2 的幂
    spec = np.abs(np.fft.rfft(env_ds, n=n))
    freqs = np.fft.rfftfreq(n, d=1.0 / target_sr)
    band_pump = (freqs >= 2.0) & (freqs <= 8.0)
    band_total = (freqs >= 0.5) & (freqs <= 30.0)
    e_pump = float(np.sum(spec[band_pump] ** 2))
    e_total = float(np.sum(spec[band_total] ** 2))
    if e_total <= 1e-12:
        return 0.0
    return 100.0 * e_pump / e_total  # 百分比


# ---------- DNSMOS ----------
# 基于微软 DNSMOS P.835 官方实现（https://github.com/microsoft/DNS-Challenge）
# 使用 onnxruntime 推理，模型文件首次运行时自动下载到 ~/.cache/dnsmos_p835/。
#
# 模型输入输出（实测确认）：
#   sig_bak_ovr.onnx : input (N, 144160) 原始 PCM → output (N, 3) = [SIG, BAK, OVRL]
#   model_v8.onnx    : input (N, 900, 120) log-Mel  → output (N, 1) = P808 MOS
# Mel 参数：hop=160, win=320, n_mels=120, center=False（(144160-320)//160+1 = 900 帧）

_DNSMOS_CACHE_DIR = os.path.join(os.path.expanduser('~'), '.cache', 'dnsmos_p835')
_DNSMOS_MODEL_URLS = {
    'sig': ('https://github.com/microsoft/DNS-Challenge/raw/master/DNSMOS/DNSMOS/sig_bak_ovr.onnx',
            'sig_bak_ovr.onnx'),
    'p808': ('https://github.com/microsoft/DNS-Challenge/raw/master/DNSMOS/DNSMOS/model_v8.onnx',
             'model_v8.onnx'),
}
_DNSMOS_SR = 16000
_DNSMOS_INPUT_LEN = int(9.01 * _DNSMOS_SR)  # 144160 个采样点（约 9 秒）
_DNSMOS_HOP  = 160
_DNSMOS_WIN  = 320
_DNSMOS_MELS = 120


def _download_model(url: str, dest: str) -> bool:
    try:
        import urllib.request
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        print(f'  [DNSMOS] 下载模型: {os.path.basename(dest)} ...', file=sys.stderr, flush=True)
        urllib.request.urlretrieve(url, dest)
        return True
    except Exception as e:
        print(f'  [DNSMOS] 下载失败: {e}', file=sys.stderr)
        return False


def _dnsmos_logmel(clip: np.ndarray) -> np.ndarray:
    """计算 DNSMOS P.835 的 log-Mel 频谱图。
    参数与 model_v8.onnx 的期望输入严格对齐：hop=160, win=320, n_mels=120, center=False。
    返回 (900, 120) float32 数组。
    """
    import numpy.fft as F
    from scipy.signal.windows import hann

    window = hann(_DNSMOS_WIN, sym=False).astype(np.float32)
    n_frames = (len(clip) - _DNSMOS_WIN) // _DNSMOS_HOP + 1
    frames = np.lib.stride_tricks.as_strided(
        clip,
        shape=(n_frames, _DNSMOS_WIN),
        strides=(clip.strides[0] * _DNSMOS_HOP, clip.strides[0]),
    ).copy()
    spec = F.rfft(frames * window[np.newaxis, :], n=_DNSMOS_WIN * 2, axis=1)
    mag = np.abs(spec).astype(np.float32)          # (900, n_fft//2+1)

    # Mel 滤波器组（Hz 线性均匀 → Mel 均匀三角）
    n_bins = _DNSMOS_WIN + 1                       # rfft bins of n_fft = win*2
    def _hz2mel(f): return 2595.0 * math.log10(1.0 + f / 700.0)
    def _mel2hz(m): return 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    mel_pts = np.linspace(_hz2mel(0.0), _hz2mel(_DNSMOS_SR / 2.0), _DNSMOS_MELS + 2)
    hz_pts  = np.array([_mel2hz(m) for m in mel_pts])
    bin_pts = np.floor((_DNSMOS_WIN * 2 + 1) * hz_pts / _DNSMOS_SR).astype(int)
    fb = np.zeros((_DNSMOS_MELS, n_bins), dtype=np.float32)
    for m in range(1, _DNSMOS_MELS + 1):
        lo, ctr, hi = bin_pts[m - 1], bin_pts[m], bin_pts[m + 1]
        for k in range(lo, ctr):
            fb[m - 1, k] = (k - lo) / max(ctr - lo, 1)
        for k in range(ctr, hi):
            fb[m - 1, k] = (hi - k) / max(hi - ctr, 1)

    log_mel = np.log(np.dot(mag, fb.T) + 1e-8)    # (900, 120)
    return log_mel.astype(np.float32)


def _init_dnsmos() -> bool:
    """首次调用时下载并加载 DNSMOS P.835 模型，返回是否成功。"""
    global _HAVE_DNSMOS, _dnsmos_sig_sess, _dnsmos_bak_sess
    if _HAVE_DNSMOS:
        return True
    try:
        import onnxruntime as ort
    except ImportError:
        print('[警告] onnxruntime 未安装，--mos 不可用。请：pip install onnxruntime', file=sys.stderr)
        return False
    try:
        sig_path  = os.path.join(_DNSMOS_CACHE_DIR, _DNSMOS_MODEL_URLS['sig'][1])
        p808_path = os.path.join(_DNSMOS_CACHE_DIR, _DNSMOS_MODEL_URLS['p808'][1])
        for key, path in [('sig', sig_path), ('p808', p808_path)]:
            if not os.path.isfile(path):
                if not _download_model(_DNSMOS_MODEL_URLS[key][0], path):
                    return False
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        _dnsmos_sig_sess = ort.InferenceSession(sig_path,  sess_options=opts)
        _dnsmos_bak_sess = ort.InferenceSession(p808_path, sess_options=opts)
        _HAVE_DNSMOS = True
        return True
    except Exception as e:
        print(f'[警告] DNSMOS 初始化失败: {e}', file=sys.stderr)
        return False


def compute_dnsmos(audio: np.ndarray, sr: int) -> tuple[float, float, float]:
    """返回 (OVRL, SIG, BAK) MOS 分（1~5 范围），失败返回三个 nan。
    按 9.01s 窗口滑动（步长同窗长），各窗结果平均。
    """
    if not _HAVE_DNSMOS or _dnsmos_sig_sess is None:
        return float('nan'), float('nan'), float('nan')
    try:
        mono = audio.mean(axis=1) if audio.ndim == 2 else audio
        if sr != _DNSMOS_SR:
            mono = resample_poly(mono.astype(np.float32), _DNSMOS_SR, sr)
        mono = np.clip(mono, -1.0, 1.0).astype(np.float32)
        # 短于 9s 时 wrap 补齐
        if len(mono) < _DNSMOS_INPUT_LEN:
            mono = np.pad(mono, (0, _DNSMOS_INPUT_LEN - len(mono)), mode='wrap')

        sig_scores, bak_scores, ovrl_scores = [], [], []
        start = 0
        sig_name  = _dnsmos_sig_sess.get_inputs()[0].name
        p808_name = _dnsmos_bak_sess.get_inputs()[0].name
        while start + _DNSMOS_INPUT_LEN <= len(mono):
            clip = mono[start:start + _DNSMOS_INPUT_LEN]

            # sig_bak_ovr：输入 (1, 144160) PCM，输出 (1, 3) = [SIG, BAK, OVRL]
            out_sbo = _dnsmos_sig_sess.run(None, {sig_name: clip[np.newaxis, :]})[0]
            sig_scores.append(float(out_sbo[0, 0]))
            bak_scores.append(float(out_sbo[0, 1]))
            ovrl_scores.append(float(out_sbo[0, 2]))

            start += _DNSMOS_INPUT_LEN

        if not sig_scores:
            return float('nan'), float('nan'), float('nan')
        return (float(np.mean(ovrl_scores)),
                float(np.mean(sig_scores)),
                float(np.mean(bak_scores)))
    except Exception:
        return float('nan'), float('nan'), float('nan')


# ---------- PESQ ----------

def _normalize_to_lufs(audio: np.ndarray, sr: int, target_lufs: float) -> np.ndarray:
    """对参考信号施加纯线性增益归一到 target_lufs，消除响度差异让 PESQ 只评感知失真。"""
    meter = pyln.Meter(sr)
    try:
        integrated = meter.integrated_loudness(audio)
    except Exception:
        return audio
    if not math.isfinite(integrated) or integrated <= -70:
        return audio
    gain = 10 ** ((target_lufs - integrated) / 20.0)
    return (audio * gain).astype(np.float32)


def compute_pesq_wb(ref_audio: np.ndarray, ref_sr: int,
                    deg_audio: np.ndarray, deg_sr: int,
                    target_lufs: float = -16.0) -> float:
    """计算 PESQ-WB 分（1.04~4.64）。
    ref_audio 先归一到 target_lufs 再对比，这样 PESQ 只反映感知失真而不受音量差影响。
    """
    if not _HAVE_PESQ:
        return float('nan')
    try:
        ref_mono = ref_audio.mean(axis=1) if ref_audio.ndim == 2 else ref_audio
        deg_mono = deg_audio.mean(axis=1) if deg_audio.ndim == 2 else deg_audio
        ref_norm = _normalize_to_lufs(ref_mono.astype(np.float32), ref_sr, target_lufs)

        def _to16k(a: np.ndarray, in_sr: int) -> np.ndarray:
            if in_sr != 16000:
                a = resample_poly(a.astype(np.float32), 16000, in_sr)
            return np.clip(a, -1.0, 1.0).astype(np.float32)

        ref16 = _to16k(ref_norm, ref_sr)
        deg16 = _to16k(deg_mono, deg_sr)
        n = min(len(ref16), len(deg16))
        if n < 16000 * 2:  # PESQ 至少需要约 2s
            return float('nan')
        return float(_pesq_fn(16000, ref16[:n], deg16[:n], 'wb'))
    except Exception:
        return float('nan')


def evaluate_file(path: str, do_mos: bool = False) -> FileMetrics:
    audio, sr = load_audio(path)
    n_samples, n_ch = audio.shape
    duration = n_samples / sr

    lufs_i = compute_lufs_integrated(audio, sr)
    s_series = block_loudness(audio, sr, block_ms=3000, hop_ms=100)
    m_series = block_loudness(audio, sr, block_ms=400, hop_ms=100)

    lufs_s_std = float(np.std(s_series)) if s_series.size > 1 else float('nan')
    if m_series.size > 1:
        # 只统计 >-70 LUFS 的有效段
        valid = m_series[m_series > -70.0]
        lufs_m_swing = float(valid.max() - valid.min()) if valid.size > 1 else float('nan')
    else:
        lufs_m_swing = float('nan')

    lra = compute_lra(s_series)
    tp = compute_true_peak_db(audio, sr)
    plr = tp - lufs_i if not math.isnan(lufs_i) else float('nan')
    pump = compute_pumping_index(audio, sr)
    nf_depth = compute_noise_floor_depth(m_series, lufs_i)

    dnsmos_ovrl = dnsmos_sig = dnsmos_bak = float('nan')
    if do_mos:
        dnsmos_ovrl, dnsmos_sig, dnsmos_bak = compute_dnsmos(audio, sr)

    return FileMetrics(
        path=path,
        sample_rate=sr,
        channels=n_ch,
        duration_s=duration,
        lufs_i=lufs_i,
        lufs_s_std=lufs_s_std,
        lufs_m_swing=lufs_m_swing,
        lra=lra,
        true_peak_db=tp,
        plr=plr,
        pump_index=pump,
        nf_depth=nf_depth,
        dnsmos_ovrl=dnsmos_ovrl,
        dnsmos_sig=dnsmos_sig,
        dnsmos_bak=dnsmos_bak,
    )


# ---------- 输出 ----------

def fmt(v: float, prec: int = 2) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ' n/a'
    return f'{v:>+{prec + 5}.{prec}f}' if v < 0 else f'{v:>{prec + 5}.{prec}f}'


def print_table(label: str, metrics: List[FileMetrics],
                show_mos: bool = False, show_pesq: bool = False) -> None:
    if not metrics:
        return
    has_mos  = show_mos  and any(not math.isnan(m.dnsmos_ovrl) for m in metrics)
    has_pesq = show_pesq and any(not math.isnan(m.pesq_wb)     for m in metrics)

    print(f'\n=== {label}  ({len(metrics)} 个文件) ===')
    header = (f'{"file":<40}  {"dur(s)":>7}  {"LUFS-I":>8}  {"LUFS-S σ":>9}  '
              f'{"LUFS-M Δ":>9}  {"LRA":>6}  {"dBTP":>7}  {"PLR":>6}  {"Pump%":>6}  {"NF-dep":>6}')
    if has_mos:
        header += f'  {"DNSMOS":>6}  {"SIG":>5}  {"BAK":>5}'
    if has_pesq:
        header += f'  {"PESQ-WB":>7}'
    print(header)
    print('-' * len(header))
    for m in metrics:
        name = os.path.basename(m.path)
        if len(name) > 38:
            name = name[:35] + '...'
        row = (f'{name:<40}  {m.duration_s:>7.1f}  {fmt(m.lufs_i)}  {fmt(m.lufs_s_std)}  '
               f'{fmt(m.lufs_m_swing)}  {fmt(m.lra, 1)}  {fmt(m.true_peak_db, 1)}  '
               f'{fmt(m.plr, 1)}  {fmt(m.pump_index, 1)}  {fmt(m.nf_depth, 1)}')
        if has_mos:
            row += f'  {fmt(m.dnsmos_ovrl, 2)}  {fmt(m.dnsmos_sig, 2)}  {fmt(m.dnsmos_bak, 2)}'
        if has_pesq:
            row += f'  {fmt(m.pesq_wb, 3)}'
        print(row)

    if len(metrics) >= 2:
        lufs_is = [m.lufs_i for m in metrics if not math.isnan(m.lufs_i)]
        if len(lufs_is) >= 2:
            arr = np.array(lufs_is)
            print('-' * len(header))
            print(f'{"[set] LUFS-I":<40}  {"":>7}  {fmt(float(arr.mean()))}  '
                  f'σ={float(arr.std()):.2f}  '
                  f'range=[{float(arr.min()):.1f}, {float(arr.max()):.1f}]')

        s_stds = [m.lufs_s_std for m in metrics if not math.isnan(m.lufs_s_std)]
        if s_stds:
            print(f'{"[set] LUFS-S σ avg":<40}  {"":>7}  {"":<8}  {fmt(float(np.mean(s_stds)))}')

        m_swings = [m.lufs_m_swing for m in metrics if not math.isnan(m.lufs_m_swing)]
        if m_swings:
            print(f'{"[set] LUFS-M Δ avg":<40}  {"":>7}  {"":<8}  {"":<9}  '
                  f'{fmt(float(np.mean(m_swings)))}  (max {float(np.max(m_swings)):.1f})')

        lras = [m.lra for m in metrics if not math.isnan(m.lra)]
        if lras:
            print(f'{"[set] LRA avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  '
                  f'{fmt(float(np.mean(lras)), 1)}')

        tps = [m.true_peak_db for m in metrics if not math.isnan(m.true_peak_db)]
        if tps:
            tp_arr = np.array(tps)
            viol = 100.0 * float(np.mean(tp_arr > -1.0))  # 超 -1 dBTP 违规率（README 硬门槛）
            print(f'{"[set] dBTP avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  '
                  f'{fmt(float(tp_arr.mean()), 1)}  (max {float(tp_arr.max()):.1f}, >-1dBTP: {viol:.0f}%)')

        plrs = [m.plr for m in metrics if not math.isnan(m.plr)]
        if plrs:
            plr_arr = np.array(plrs)
            print(f'{"[set] PLR avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  {"":<7}  '
                  f'{fmt(float(plr_arr.mean()), 1)}  (min {float(plr_arr.min()):.1f})')

        pumps = [m.pump_index for m in metrics if not math.isnan(m.pump_index)]
        if pumps:
            print(f'{"[set] Pump% avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  {"":<7}  {"":<6}  {float(np.mean(pumps)):>6.1f}')

        nfds = [m.nf_depth for m in metrics if not math.isnan(m.nf_depth)]
        if nfds:
            nfd_arr = np.array(nfds)
            print(f'{"[set] NF-dep avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  {"":<7}  {"":<6}  {"":<6}  '
                  f'{float(nfd_arr.mean()):>6.1f}  (min {float(nfd_arr.min()):.1f})')

        if has_mos:
            ovrls = [m.dnsmos_ovrl for m in metrics if not math.isnan(m.dnsmos_ovrl)]
            if ovrls:
                print(f'{"[set] DNSMOS avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  {"":<7}  {"":<6}  {"":<6}  {"":<6}  '
                      f'{float(np.mean(ovrls)):>6.2f}  (OVRL, min {float(np.min(ovrls)):.2f})')

        if has_pesq:
            pesqs = [m.pesq_wb for m in metrics if not math.isnan(m.pesq_wb)]
            if pesqs:
                pesq_arr = np.array(pesqs)
                print(f'{"[set] PESQ-WB avg":<40}  {"":>7}  {"":<8}  {"":<9}  {"":<9}  {"":<6}  {"":<7}  {"":<6}  {"":<6}  {"":<6}  '
                      f'{"":>8}  {float(pesq_arr.mean()):>7.3f}  (min {float(pesq_arr.min()):.3f})')


def _fcsv(v: float, prec: int = 2) -> str:
    return '' if (v is None or (isinstance(v, float) and math.isnan(v))) else f'{v:.{prec}f}'


def write_csv(out_path: str, labeled_metrics: list[tuple[str, List[FileMetrics]]]) -> None:
    with open(out_path, 'w', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(['label', 'file', 'sample_rate', 'channels', 'duration_s', 'lufs_i', 'lufs_s_std',
                    'lufs_m_swing', 'lra', 'true_peak_db', 'plr', 'pump_index', 'nf_depth',
                    'dnsmos_ovrl', 'dnsmos_sig', 'dnsmos_bak', 'pesq_wb'])
        for label, mets in labeled_metrics:
            for m in mets:
                w.writerow([label, m.path, m.sample_rate, m.channels, _fcsv(m.duration_s),
                            _fcsv(m.lufs_i), _fcsv(m.lufs_s_std), _fcsv(m.lufs_m_swing),
                            _fcsv(m.lra), _fcsv(m.true_peak_db), _fcsv(m.plr),
                            _fcsv(m.pump_index), _fcsv(m.nf_depth),
                            _fcsv(m.dnsmos_ovrl), _fcsv(m.dnsmos_sig), _fcsv(m.dnsmos_bak),
                            _fcsv(m.pesq_wb, 3)])


# ---------- CLI ----------

USAGE = """用法：
  python3 evaluate.py file1.wav file2.wav ...                               # 单组
  python3 evaluate.py --label V1 a.wav b.wav --label V2 c.wav d.wav        # 多组对比
  python3 evaluate.py --csv out.csv file1.wav ...                           # 同时写 CSV
  python3 evaluate.py --mos file1.wav ...                                   # 追加 DNSMOS 评分
  python3 evaluate.py --label original orig/*.wav --label V2 post/*.wav \\
      --pesq-ref-label original                                             # PESQ 对比
  python3 evaluate.py --mos --pesq-ref-label original \\
      --label original orig/*.wav --label V2 post/*.wav                     # 全量 MOS 评测
  python3 evaluate.py -h                                                    # 帮助
"""


def split_into_groups(argv: List[str]) -> tuple[
        list[tuple[str, List[str]]], Optional[str], int, bool, Optional[str], float]:
    """手动解析：--label 起新组，--csv/--jobs/--mos/--pesq-ref-label/--pesq-target-lufs 按需取值。"""
    groups: list[tuple[str, List[str]]] = []
    cur_label = 'default'
    cur_files: List[str] = []
    csv_path: Optional[str] = None
    jobs = 1
    do_mos = False
    pesq_ref_label: Optional[str] = None
    pesq_target_lufs: float = -16.0
    i = 0
    n = len(argv)
    while i < n:
        a = argv[i]
        if a in ('-h', '--help'):
            print(__doc__)
            print(USAGE)
            sys.exit(0)
        elif a == '--label':
            if cur_files:
                groups.append((cur_label, cur_files))
                cur_files = []
            if i + 1 >= n:
                print('错误：--label 后缺少标签名', file=sys.stderr)
                sys.exit(2)
            cur_label = argv[i + 1]
            i += 2
        elif a == '--csv':
            if i + 1 >= n:
                print('错误：--csv 后缺少路径', file=sys.stderr)
                sys.exit(2)
            csv_path = argv[i + 1]
            i += 2
        elif a == '--jobs':
            if i + 1 >= n:
                print('错误：--jobs 后缺少数值', file=sys.stderr)
                sys.exit(2)
            jobs = max(1, int(argv[i + 1]))
            i += 2
        elif a == '--mos':
            do_mos = True
            i += 1
        elif a == '--pesq-ref-label':
            if i + 1 >= n:
                print('错误：--pesq-ref-label 后缺少标签名', file=sys.stderr)
                sys.exit(2)
            pesq_ref_label = argv[i + 1]
            i += 2
        elif a == '--pesq-target-lufs':
            if i + 1 >= n:
                print('错误：--pesq-target-lufs 后缺少数值', file=sys.stderr)
                sys.exit(2)
            pesq_target_lufs = float(argv[i + 1])
            i += 2
        elif a.startswith('-'):
            print(f'错误：未知参数 {a}', file=sys.stderr)
            sys.exit(2)
        else:
            cur_files.append(a)
            i += 1
    if cur_files:
        groups.append((cur_label, cur_files))
    return groups, csv_path, jobs, do_mos, pesq_ref_label, pesq_target_lufs


def _safe_evaluate(args: tuple):
    """供进程池调用：args=(path, do_mos)，返回 (path, FileMetrics|None, err|None)。"""
    path, do_mos = args
    if not os.path.isfile(path):
        return (path, None, 'not_found')
    try:
        return (path, evaluate_file(path, do_mos=do_mos), None)
    except Exception as e:  # noqa: BLE001
        return (path, None, str(e))


def main(argv: Sequence[str]) -> int:
    groups, csv_path, jobs, do_mos, pesq_ref_label, pesq_target_lufs = split_into_groups(list(argv))
    if not groups:
        print('错误：未提供任何音频文件。\n' + USAGE, file=sys.stderr)
        return 2

    # DNSMOS 懒加载（--mos 才初始化，避免无关调用时引入慢依赖）
    if do_mos and not _init_dnsmos():
        do_mos = False

    if pesq_ref_label and not _HAVE_PESQ:
        print('[警告] pesq 未安装，--pesq-ref-label 将跳过。请：pip install pesq', file=sys.stderr)
        pesq_ref_label = None

    # 并行计算所有文件的指标（jobs>1 时用进程池），再按原组顺序回填。
    # 注意：DNSMOS 依赖 onnxruntime session，不能跨进程共享；jobs>1 时禁用 --mos。
    pool_do_mos = do_mos and jobs == 1
    if do_mos and jobs > 1:
        print('[警告] --mos 与 --jobs>1 不兼容（ONNX session 无法跨进程），已回退为串行计算 MOS。',
              file=sys.stderr)
        jobs = 1
        pool_do_mos = True

    all_args = [(p, pool_do_mos) for _, paths in groups for p in paths]
    results: dict = {}
    if jobs > 1 and len(all_args) > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            for path, m, err in ex.map(_safe_evaluate, all_args):
                results[path] = (m, err)
    else:
        for args in all_args:
            path, m, err = _safe_evaluate(args)
            results[path] = (m, err)

    labeled: list[tuple[str, List[FileMetrics]]] = []
    for label, paths in groups:
        metrics: List[FileMetrics] = []
        for path in paths:
            m, err = results.get(path, (None, 'missing'))
            if m is None:
                if err == 'not_found':
                    print(f'跳过：{path} 不存在', file=sys.stderr)
                else:
                    print(f'跳过：{path} 解析失败 ({err})', file=sys.stderr)
                continue
            metrics.append(m)
        labeled.append((label, metrics))

    # PESQ 后处理：找参考组 → 按文件名配对 → 填入 pesq_wb
    show_pesq = False
    if pesq_ref_label:
        ref_group_mets = next((mets for lbl, mets in labeled if lbl == pesq_ref_label), None)
        if ref_group_mets is None:
            print(f'[警告] --pesq-ref-label "{pesq_ref_label}" 未找到对应组，跳过 PESQ。',
                  file=sys.stderr)
        else:
            ref_by_name: dict[str, FileMetrics] = {
                os.path.basename(m.path): m for m in ref_group_mets
            }
            ref_audio_cache: dict[str, tuple[np.ndarray, int]] = {}
            for label, mets in labeled:
                if label == pesq_ref_label:
                    continue
                for m in mets:
                    name = os.path.basename(m.path)
                    ref_m = ref_by_name.get(name)
                    if ref_m is None:
                        continue
                    if name not in ref_audio_cache:
                        try:
                            ref_audio_cache[name] = load_audio(ref_m.path)
                        except Exception:
                            continue
                    ref_audio, ref_sr = ref_audio_cache[name]
                    try:
                        deg_audio, deg_sr = load_audio(m.path)
                    except Exception:
                        continue
                    m.pesq_wb = compute_pesq_wb(ref_audio, ref_sr, deg_audio, deg_sr,
                                                pesq_target_lufs)
            show_pesq = True

    for label, metrics in labeled:
        print_table(label, metrics, show_mos=do_mos, show_pesq=show_pesq)

    if csv_path:
        write_csv(csv_path, labeled)
        print(f'\nCSV 已写入：{csv_path}')

    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
