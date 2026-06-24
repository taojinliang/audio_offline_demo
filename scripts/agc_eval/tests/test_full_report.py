# scripts/agc_eval/tests/test_full_report.py
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import full_report as fr

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def test_summarize_eval_csv():
    s = fr.summarize_eval_csv(os.path.join(FIX, "result_TestCls.csv"))
    # 三组都在
    assert set(s.keys()) == {"original", "V1", "V2"}
    v2 = s["V2"]
    assert v2["n"] == 2
    # lufs_i = [-14,-16] → mean -15, std(population) 1.0
    assert abs(v2["lufs_i_mean"] + 15.0) < 1e-6
    assert abs(v2["lufs_i_std"] - 1.0) < 1e-6
    assert abs(v2["lufs_i_min"] + 16.0) < 1e-6
    assert abs(v2["lufs_i_max"] + 14.0) < 1e-6
    # dBTP: [-1.6,-2.0] → 均值 -1.8，max -1.6，>-1 违规 0%
    assert abs(v2["dbtp_mean"] + 1.8) < 1e-6
    assert abs(v2["dbtp_max"] + 1.6) < 1e-6
    assert v2["dbtp_violation_pct"] == 0.0
    # V1 dBTP: [-0.5,0.2] → 两条都 >-1 → 100%
    assert s["V1"]["dbtp_violation_pct"] == 100.0
    # 其余均值
    assert abs(v2["lufs_s_std_mean"] - 1.25) < 1e-6
    assert abs(v2["pump_mean"] - 37.5) < 1e-6
    assert abs(v2["plr_min"] - 12.4) < 1e-6


import numpy as np
import soundfile as sf


def test_pooled_gain_stats(tmp_path):
    sr = 48000
    t = np.arange(sr * 2) / sr
    base = 0.1 * np.sin(2 * np.pi * 440 * t)
    in_p = str(tmp_path / "in.wav");  sf.write(in_p, base.astype(np.float32), sr)
    # processed = 输入 ×2 → +6.02 dB 增益
    pr_p = str(tmp_path / "pr.wav");  sf.write(pr_p, (base * 2.0).astype(np.float32), sr)
    stats = fr.pooled_gain_stats([(in_p, pr_p)])
    assert abs(stats["mean"] - 6.02) < 0.3   # 反推 gain ≈ +6 dB
    assert stats["pct_boost"] > 90.0          # 几乎全程抬升


def test_build_full_report_contains_sections():
    eval_by_cls = {"Speech": {
        "original": {"n": 2, "lufs_i_mean": -19.6, "lufs_i_std": 5.15, "lufs_i_min": -45.6,
                     "lufs_i_max": -3.4, "lufs_s_std_mean": 1.51, "lufs_m_swing_mean": 41.3,
                     "lufs_m_swing_max": 62.4, "lra_mean": 3.8, "dbtp_mean": -5.1, "dbtp_max": 0.9,
                     "dbtp_violation_pct": 14.0, "plr_mean": 14.5, "plr_min": 4.2, "pump_mean": 40.8},
        "V2": {"n": 2, "lufs_i_mean": -13.06, "lufs_i_std": 0.97, "lufs_i_min": -17.5,
               "lufs_i_max": -9.5, "lufs_s_std_mean": 1.25, "lufs_m_swing_mean": 43.1,
               "lufs_m_swing_max": 65.2, "lra_mean": 3.0, "dbtp_mean": -1.6, "dbtp_max": 0.0,
               "dbtp_violation_pct": 5.0, "plr_mean": 11.5, "plr_min": 6.2, "pump_mean": 37.7}}}
    gain_by_cls = {"Speech": {"V1": {"mean": 13.2, "std": 1.8, "pct_boost": 100.0, "pct_cut": 0.0,
                                     "pct_neutral": 0.0, "min": 8.0, "max": 16.0, "_n": 2, "_skipped": 0},
                              "V2": {"mean": 14.5, "std": 1.2, "pct_boost": 100.0, "pct_cut": 0.0,
                                     "pct_neutral": 0.0, "min": 9.0, "max": 16.5, "_n": 2, "_skipped": 0}}}
    md = fr.build_full_report({"input_dir": "x", "n_total": 2}, eval_by_cls, gain_by_cls)
    assert "# 音量均衡完整评测报告" in md
    # 只剩 §1 稳态 / §2 gain / §3 汇总；不应再有算法特性 §4 或 step/thd
    assert "§1" in md and "§2" in md and "§3" in md
    assert "§4" not in md
    assert "算法特性" not in md and "THD" not in md and "阶跃" not in md
    assert "Speech" in md
    assert "0.97" in md          # V2 LUFS-I σ
    assert "14.5" in md          # V2 gain mean
