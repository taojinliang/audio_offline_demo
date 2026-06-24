"""evaluate.py CSV 输出：确保带 channels 列（信息列；LUFS 校准后声道偏移已在 C++ meter 内吸收，不再由脚本据此换算）。"""
import csv
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import evaluate as ev


def _mk(**kw):
    base = dict(
        path="a.wav", sample_rate=48000, channels=2, duration_s=1.0,
        lufs_i=-14.0, lufs_s_std=0.5, lufs_m_swing=1.0, lra=1.0,
        true_peak_db=-1.0, plr=13.0, pump_index=10.0,
    )
    base.update(kw)
    return ev.FileMetrics(**base)


def test_csv_header_and_row_include_channels(tmp_path):
    out = tmp_path / "r.csv"
    ev.write_csv(str(out), [("V2", [_mk(channels=2), _mk(channels=1)])])
    with open(out) as fp:
        rows = list(csv.DictReader(fp))
    assert "channels" in rows[0]
    assert rows[0]["channels"] == "2"
    assert rows[1]["channels"] == "1"


def test_csv_includes_nf_depth(tmp_path):
    """nf_depth 列要进 CSV，供 metrics_ledger 读取做底噪护栏。"""
    out = tmp_path / "r.csv"
    ev.write_csv(str(out), [("V2", [_mk(nf_depth=42.5)])])
    with open(out) as fp:
        rows = list(csv.DictReader(fp))
    assert "nf_depth" in rows[0]
    assert abs(float(rows[0]["nf_depth"]) - 42.5) < 1e-6


def test_noise_floor_depth_lifts_when_floor_rises():
    """底噪抬升 → P10 上移 → NF-depth 缩小（指标方向性自检）。"""
    import numpy as np
    # 干净间隙：大部分 -20，底噪段 -70 → P10≈-70，depth = -14-(-70)=56
    clean = np.array([-20.0] * 90 + [-70.0] * 10)
    # 被抬间隙：底噪段升到 -45 → P10 上移，depth 缩小
    lifted = np.array([-20.0] * 90 + [-45.0] * 10)
    d_clean = ev.compute_noise_floor_depth(clean, lufs_i=-14.0)
    d_lifted = ev.compute_noise_floor_depth(lifted, lufs_i=-14.0)
    assert d_clean > d_lifted
    assert d_lifted > 0
