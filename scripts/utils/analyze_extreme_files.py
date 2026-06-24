#!/usr/bin/env python3
"""
扫描一个数据集目录（默认布局 <base>/{train,test}/<class>/*.wav），找出：
  - 音量最大的 5 个文件（LUFS-I）
  - 音量最小的 5 个文件（LUFS-I，排除静音）
  - 异常声音 Top-N：
      削波 / 宽带高频噪声 / 单频嗡声 / DC偏置 / 动态范围极低 /
      冲激噪声（crackle）/ 音量泵动（pumping）/ 底噪抬升

用法：python3 analyze_extreme_files.py [data_dir]
      data_dir 默认 ./wav
"""
import math
import warnings
import wave
import numpy as np
from pathlib import Path
from scipy.ndimage import uniform_filter1d

warnings.filterwarnings("ignore")

try:
    import pyloudnorm as pyln
    HAS_PYLN = True
except ImportError:
    HAS_PYLN = False

import sys
BASE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path("./wav").resolve()

# ── 阈值 ────────────────────────────────────────────────────────────────────
CLIPPING_THR       = 0.98    # |sample| > 0.98 视为削波
CLIPPING_RATE_THR  = 0.003   # 削波样本占比 > 0.3%
SILENT_LUFS        = -70.0   # 比这更安静视为静音（排除最小音量候选）
HF_RATIO_THR       = 0.55    # >4kHz 能量占比（对 speech 适用）
HUM_THR            = 0.70    # 单频嗡声（50/60Hz 谐波集中度）
DC_THR             = 0.05    # DC 偏置（均值/峰值）
LOW_DR_THR         = 3.0     # 动态范围 dB（Peak−RMS）< 3 视为压缩过度
SHORT_DUR_THR      = 3.0     # 时长 < 3s 视为过短
CRACKLE_RATE_THR   = 0.03    # 10ms 帧中冲激帧占比 > 3%（滋啦啪啪）
CRACKLE_K          = 20.0    # 帧内最大 diff 超过全局中值多少倍算冲激
PUMP_THR           = 2.5     # 包络 0.5–8Hz 谱峰/均值 > 2.5（扑哧扑哧）
NOISE_FLOOR_THR    = -45.0   # P10 momentary RMS(dBFS) > -45 视为底噪抬升


# ── WAV 读取 ─────────────────────────────────────────────────────────────────
def read_wav(path):
    """返回 (float32_array, sr)，shape=(samples, channels)"""
    with wave.open(str(path), "rb") as f:
        nch = f.getnchannels()
        sw  = f.getsampwidth()
        sr  = f.getframerate()
        nf  = f.getnframes()
        raw = f.readframes(nf)
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).reshape(-1, nch).astype(np.float32) / 32768.0
    elif sw == 3:
        buf = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        arr = (buf[:, 2].astype(np.int32) << 16 |
               buf[:, 1].astype(np.int32) << 8  |
               buf[:, 0].astype(np.int32))
        arr[arr >= 2**23] -= 2**24
        data = arr.reshape(-1, nch).astype(np.float32) / float(2**23)
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).reshape(-1, nch).astype(np.float32) / 2147483648.0
    else:
        data = np.frombuffer(raw, dtype=np.uint8).reshape(-1, nch).astype(np.float32) / 128.0
    return data, sr


def _mono(data):
    return data.mean(axis=1) if data.ndim > 1 and data.shape[1] > 1 else data.ravel()


# ── 响度 ─────────────────────────────────────────────────────────────────────
def measure_lufs(data, sr):
    m = _mono(data)
    if not HAS_PYLN or len(m) < sr * 0.4:
        return 20 * math.log10(float(np.sqrt(np.mean(m**2))) + 1e-12)
    try:
        return pyln.Meter(sr).integrated_loudness(m)
    except Exception:
        return 20 * math.log10(float(np.sqrt(np.mean(m**2))) + 1e-12)


# ── 各异常检测器 ──────────────────────────────────────────────────────────────
def clipping_rate(data):
    return float(np.mean(np.abs(data) > CLIPPING_THR))


def hf_ratio(data, sr):
    """高频能量占比（>4kHz），针对 speech 类宽带噪声"""
    m = _mono(data)[:sr * 2]
    if len(m) < 512:
        return 0.0
    fft   = np.abs(np.fft.rfft(m, n=4096)) ** 2
    freqs = np.fft.rfftfreq(4096, 1.0 / sr)
    return float(fft[freqs > 4000].sum() / (fft.sum() + 1e-12))


def hum_score(data, sr):
    """50/60Hz 及谐波能量集中度"""
    m = _mono(data)[:sr * 2]
    if len(m) < 512:
        return 0.0
    fft   = np.abs(np.fft.rfft(m, n=65536)) ** 2
    freqs = np.fft.rfftfreq(65536, 1.0 / sr)
    tot   = fft.sum() + 1e-12
    best  = 0.0
    for fund in (50, 60, 100, 120):
        e = sum(fft[(freqs >= fund * k - 2) & (freqs <= fund * k + 2)].sum()
                for k in range(1, 6))
        best = max(best, e / tot)
    return float(best)


def dc_ratio(data):
    m    = _mono(data)
    peak = float(np.max(np.abs(m))) + 1e-12
    return float(abs(float(np.mean(m))) / peak)


def dynamic_range_db(data):
    m    = _mono(data)
    peak = float(np.max(np.abs(m))) + 1e-12
    rms  = float(np.sqrt(np.mean(m**2))) + 1e-12
    return 20 * math.log10(peak / rms)


# ── 滋啦啪啪：冲激噪声检测 ────────────────────────────────────────────────────
def crackle_rate(data, sr):
    """
    把差分信号切成 10ms 帧，帧内最大值若远超全局中值（×CRACKLE_K）
    则视为冲激帧。返回冲激帧占总帧数的比率。
    """
    m    = _mono(data)[:sr * 30].astype(np.float64)
    if len(m) < 1000:
        return 0.0
    diff = np.abs(np.diff(m))
    win  = max(1, sr // 100)          # 10ms 帧
    n    = len(diff) // win
    if n == 0:
        return 0.0
    mat        = diff[:n * win].reshape(n, win)
    frame_max  = mat.max(axis=1)
    global_med = float(np.median(diff[diff > 1e-9])) + 1e-12
    return float(np.mean(frame_max > CRACKLE_K * global_med))


# ── 扑哧扑哧：音量泵动检测 ────────────────────────────────────────────────────
def pumping_score(data, sr):
    """
    计算短时 RMS 包络（50ms 帧，25ms 步进），
    去趋势后对包络做 FFT，取 0.5–8Hz 频带峰值 / 全带均值。
    比值越高 = 周期性增益起伏越强。
    """
    m         = _mono(data)[:sr * 30].astype(np.float64)
    frame_sz  = max(1, int(sr * 0.05))   # 50ms
    hop       = max(1, frame_sz // 2)    # 25ms
    n_frames  = (len(m) - frame_sz) // hop
    if n_frames < 40:
        return 0.0

    # 短时 RMS
    idx       = np.arange(n_frames) * hop
    rms_env   = np.array([np.sqrt(np.mean(m[i:i + frame_sz] ** 2) + 1e-12)
                          for i in idx])
    rms_db    = 20 * np.log10(rms_env)

    # 去趋势：减去长窗平滑
    smooth_w  = max(3, n_frames // 5)
    trend     = uniform_filter1d(rms_db, size=smooth_w)
    residual  = rms_db - trend

    # FFT 包络
    fft_mag   = np.abs(np.fft.rfft(residual))
    fps       = sr / hop                          # 帧率
    freqs     = np.fft.rfftfreq(len(residual), 1.0 / fps)

    pump_mask = (freqs >= 0.5) & (freqs <= 8.0)
    if pump_mask.sum() == 0:
        return 0.0
    peak      = float(fft_mag[pump_mask].max())
    mean_all  = float(fft_mag[freqs > 0].mean()) + 1e-12
    return peak / mean_all


# ── 底噪抬升 ─────────────────────────────────────────────────────────────────
def noise_floor_p10_db(data, sr):
    """
    P10 percentile of 100ms-frame RMS (dBFS)。
    值越高 = 最安静的帧越响 = 底噪越严重。
    """
    m          = _mono(data)
    frame_sz   = max(1, sr // 10)     # 100ms
    n_frames   = len(m) // frame_sz
    if n_frames < 5:
        return -80.0
    mat        = m[:n_frames * frame_sz].reshape(n_frames, frame_sz)
    rms_db     = 20 * np.log10(np.sqrt(np.mean(mat**2, axis=1)) + 1e-12)
    return float(np.percentile(rms_db, 10))


# ── 综合异常评分 ──────────────────────────────────────────────────────────────
def detect_anomaly(data, sr, lufs, duration):
    """返回 (score, reason_list)，score 越高越异常"""
    reasons = []
    score   = 0.0

    # 1. 削波
    clip = clipping_rate(data)
    if clip > CLIPPING_RATE_THR:
        reasons.append(f"削波 {clip*100:.2f}%")
        score += clip * 5

    # 2. 宽带高频噪声（主要对 speech 有意义）
    hf = hf_ratio(data, sr)
    if hf > HF_RATIO_THR:
        reasons.append(f"宽带高频噪声 HF={hf:.2f}")
        score += hf * 2

    # 3. 单频嗡声（50/60Hz）
    hum = hum_score(data, sr)
    if hum > HUM_THR:
        reasons.append(f"单频嗡声 score={hum:.2f}")
        score += hum * 4

    # 4. DC 偏置
    dc = dc_ratio(data)
    if dc > DC_THR:
        reasons.append(f"DC偏置 {dc:.3f}")
        score += dc * 3

    # 5. 动态范围极低（压缩过度）
    dr = dynamic_range_db(data)
    if dr < LOW_DR_THR:
        reasons.append(f"动态范围极低 DR={dr:.1f}dB")
        score += (LOW_DR_THR - dr) * 0.5

    # 6. 时长过短
    if duration < SHORT_DUR_THR:
        reasons.append(f"时长过短 {duration:.1f}s")
        score += 0.5

    # 7. 滋啦啪啪：冲激噪声
    cr = crackle_rate(data, sr)
    if cr > CRACKLE_RATE_THR:
        reasons.append(f"滋啦/冲激噪声 {cr*100:.1f}%帧")
        score += cr * 8

    # 8. 扑哧扑哧：音量泵动
    pump = pumping_score(data, sr)
    if pump > PUMP_THR:
        reasons.append(f"音量泵动 pump={pump:.1f}")
        score += (pump - PUMP_THR) * 0.4

    # 9. 底噪抬升
    nf = noise_floor_p10_db(data, sr)
    if nf > NOISE_FLOOR_THR:
        reasons.append(f"底噪抬升 P10={nf:.1f}dBFS")
        score += (nf - NOISE_FLOOR_THR) * 0.15

    # 10. 超低电平（单独列出，不参与最小音量候选排除）
    if lufs < SILENT_LUFS:
        reasons.append(f"超低电平 {lufs:.1f}LUFS")
        score += 2.0

    return score, reasons


# ── 遍历文件 ──────────────────────────────────────────────────────────────────
def iter_wav_files():
    for split in ("train", "test"):
        split_dir = BASE / split
        if not split_dir.exists():
            continue
        for cls_dir in sorted(split_dir.iterdir()):
            for wav in sorted(cls_dir.glob("*.wav")):
                yield split, cls_dir.name, wav


# ── 主程序 ────────────────────────────────────────────────────────────────────
def main():
    all_files = list(iter_wav_files())
    print(f"扫描 {len(all_files)} 个 WAV 文件 ...", flush=True)

    records = []
    for i, (split, cls, path) in enumerate(all_files):
        if i % 50 == 0:
            print(f"  [{i}/{len(all_files)}] {path.name}", flush=True)
        try:
            data, sr = read_wav(path)
            dur      = len(data) / sr
            lufs     = measure_lufs(data, sr)
            a_score, reasons = detect_anomaly(data, sr, lufs, dur)
            records.append((lufs, a_score, reasons, split, cls, path, dur))
        except Exception as e:
            records.append((float("-inf"), 999.0, [f"读取失败: {e}"],
                            split, cls, path, 0.0))

    sep = "=" * 72

    # ── 最响 ──
    print(f"\n{sep}")
    print("【音量最大的 5 个文件 (LUFS-I)】")
    print(sep)
    valid_loud = [(r[0], r) for r in records
                  if r[0] > SILENT_LUFS and math.isfinite(r[0])]
    for rank, (_, r) in enumerate(
            sorted(valid_loud, key=lambda x: x[0], reverse=True)[:5], 1):
        lufs, _, _, split, cls, path, dur = r
        print(f"  #{rank}  {lufs:+.1f} LUFS  时长={dur:.0f}s  [{split}/{cls}]  {path.name}")

    # ── 最安静（排除真正静音） ──
    print(f"\n{sep}")
    print("【音量最小的 5 个文件 (LUFS-I)，排除 < -65 LUFS 的静音文件】")
    print(sep)
    valid_quiet = [(r[0], r) for r in records
                   if -65.0 < r[0] and math.isfinite(r[0])]
    for rank, (_, r) in enumerate(
            sorted(valid_quiet, key=lambda x: x[0])[:5], 1):
        lufs, _, _, split, cls, path, dur = r
        print(f"  #{rank}  {lufs:+.1f} LUFS  时长={dur:.0f}s  [{split}/{cls}]  {path.name}")

    # ── 异常 Top-10 ──
    print(f"\n{sep}")
    print("【异常声音 Top-10（按综合 score 降序）】")
    print(sep)
    anom = sorted([r for r in records if r[1] > 0],
                  key=lambda r: r[1], reverse=True)[:10]
    if not anom:
        print("  未发现明显异常文件")
    for rank, r in enumerate(anom, 1):
        lufs, a_score, reasons, split, cls, path, dur = r
        reason_str = "、".join(reasons) if reasons else "—"
        print(f"  #{rank}  score={a_score:.2f}  {lufs:+.1f}LUFS  "
              f"时长={dur:.0f}s  [{split}/{cls}]  {path.name}")
        print(f"       └ {reason_str}")

    print(f"\n{sep}")

    # ── 各类型最典型文件（每种异常 Top-3）──
    print("【各异常类型 Top-3（便于分类试听）】")
    print(sep)
    categories = {
        "削波":         lambda r: next((float(x.split()[1].rstrip('%'))/100
                                        for x in r[2] if x.startswith("削波")), 0),
        "宽带高频噪声": lambda r: next((float(x.split("HF=")[1])
                                        for x in r[2] if "宽带" in x), 0),
        "滋啦/冲激噪声":lambda r: next((float(x.split()[1].rstrip('%帧'))/100
                                        for x in r[2] if "滋啦" in x), 0),
        "音量泵动":     lambda r: next((float(x.split("pump=")[1])
                                        for x in r[2] if "泵动" in x), 0),
        "底噪抬升":     lambda r: next((float(x.split("P10=")[1].rstrip("dBFS"))
                                        for x in r[2] if "底噪" in x), -999),
        "单频嗡声":     lambda r: next((float(x.split("score=")[1])
                                        for x in r[2] if "嗡声" in x), 0),
    }
    for cat_name, key_fn in categories.items():
        # 所有类型均取"最严重"（score/比率/dBFS 越高越严重），统一 reverse=True
        hits = sorted(
            [r for r in records if any(cat_name.split("/")[0] in x for x in r[2])],
            key=key_fn, reverse=True
        )[:3]
        if not hits:
            continue
        print(f"\n  ▸ {cat_name}")
        for rank, r in enumerate(hits, 1):
            lufs, _, reasons, split, cls, path, dur = r
            vals = [x for x in reasons if cat_name.split("/")[0] in x]
            detail = vals[0] if vals else "—"
            print(f"    #{rank}  [{split}/{cls}]  {path.name}  ({detail})")

    print(f"\n{sep}")
    print("完成")


if __name__ == "__main__":
    main()
