"""Per-frame signal features. One FFT, statistics over the magnitude spectrum.
All low-cost and easy to port to C/C++. FeatureState carries cross-frame state
(previous magnitude spectrum, for spectral flux). Mono input.

逐帧信号特征。FFT 一次,在幅度谱上做统计。全部低成本,易移植 C/C++。
FeatureState 保存跨帧状态(上一帧幅度谱用于谱通量)。单声道输入。
"""
import numpy as np

_EPS = 1e-10


class FeatureState:
    def __init__(self):
        self.prev_mag = None


def extract_features(frame, sample_rate, state):
    x = np.asarray(frame, dtype=np.float64).reshape(-1)
    n = len(x)

    # Energy (dBFS, referenced to a full-scale sine RMS) / 能量
    rms = np.sqrt(np.mean(x**2) + _EPS)
    energy_db = 20.0 * np.log10(rms + _EPS)

    # Zero-crossing rate / 过零率
    zc = np.count_nonzero(np.diff(np.signbit(x)))
    zcr = zc / max(n - 1, 1)

    # FFT magnitude spectrum / FFT 幅度谱
    win = np.hanning(n)
    mag = np.abs(np.fft.rfft(x * win))
    freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
    mag_sum = np.sum(mag) + _EPS

    # Spectral centroid / 谱质心
    centroid_hz = float(np.sum(freqs * mag) / mag_sum)

    # Spectral flatness = geometric mean / arithmetic mean / 谱平坦度
    gmean = np.exp(np.mean(np.log(mag + _EPS)))
    amean = np.mean(mag) + _EPS
    flatness = float(gmean / amean)

    # Low-frequency energy ratio (< 4kHz) / 低频能量比
    low_mask = freqs < 4000.0
    low_energy = np.sum(mag[low_mask] ** 2)
    total_energy = np.sum(mag ** 2) + _EPS
    low_ratio = float(low_energy / total_energy)

    # Spectral flux (positive change vs. previous frame) / 谱通量
    if state.prev_mag is not None and len(state.prev_mag) == len(mag):
        diff = mag - state.prev_mag
        flux = float(np.sum(np.clip(diff, 0, None)) / mag_sum)
    else:
        flux = 0.0
    state.prev_mag = mag

    # Voice-core-band (300-3400Hz) absolute energy (dB), for the foreground/
    # background energy-dominance estimator (absolute level, not a ratio).
    # 语音核心带(300~3400Hz)绝对能量(dB),用于前景/背景能量主导比。
    voice_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    voice_energy = np.sum(mag[voice_mask] ** 2)
    voice_band_db = 10.0 * np.log10(voice_energy + _EPS)

    # Syllabic energy-modulation proxy (no extra FFT): split the time-domain
    # frame into 4 equal sub-blocks, take std/mean of their RMS (coefficient of
    # variation). Steady -> 0; syllabic/fluctuating -> larger.
    # 音节级能量起伏代理:把时域帧切 4 个等长子块,取各子块 RMS 的变异系数。
    nsub = 4
    sub_len = n // nsub
    if sub_len > 0:
        subs = x[: sub_len * nsub].reshape(nsub, sub_len)
        sub_rms = np.sqrt(np.mean(subs ** 2, axis=1) + _EPS)
        voice_mod = float(np.std(sub_rms) / (np.mean(sub_rms) + _EPS))
    else:
        voice_mod = 0.0

    return {
        "energy_db": energy_db,
        "zcr": zcr,
        "centroid_hz": centroid_hz,
        "flatness": flatness,
        "low_ratio": low_ratio,
        "flux": flux,
        "voice_band_db": voice_band_db,
        "voice_mod": voice_mod,
    }
