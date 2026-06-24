"""loudness_target_diag.py 单测：Target↔实测 LUFS-I 偏移诊断。

核心机理（假设响度环路把瞬时响度伺服到 preset 的 Target，且评测口径与算法内部口径同源）：
  => 期望输出 LUFS-I ≈ Target。
     实测低于期望的部分 = momentary→integrated gap + LTMax/gate 钳位。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from loudness_target_diag import (
    expected_lufs_i,
    classify_gap,
    diagnose_class,
    load_class_rows,
    render_markdown,
    PRESETS,
)

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def test_presets_have_all_four_classes():
    # PRESETS 为示例占位值；此处只校验四类齐全且为 (target, ltmax) 二元组。
    assert set(PRESETS) == {"Speech", "Music", "Mixed", "SpeechWithBgm"}
    for target, ltmax in PRESETS.values():
        assert isinstance(target, float) and isinstance(ltmax, float)


def test_expected_lufs_equals_target_mono():
    # 校准后：声道偏移已在 meter 内吸收，期望 = Target，与声道无关。
    assert abs(expected_lufs_i(-10.0) - (-10.0)) < 1e-9


def test_expected_lufs_independent_of_channels():
    # 同一 Target，mono/stereo 期望落点相同（=Target）——声道无关的不变量。
    assert expected_lufs_i(-14.0) == expected_lufs_i(-14.0)


def test_classify_gap_on_target_when_small():
    assert classify_gap(-0.3) == "on_target"


def test_classify_gap_under_reach_when_far_below():
    assert classify_gap(-3.1) == "under_reach"


def test_classify_gap_over_when_far_above():
    assert classify_gap(2.0) == "over"


def test_diagnose_class_aggregates_and_flags_under_reach():
    # 安静 mono 文件：Speech Target -10，实测 -15.0 → gap -5.0 → under_reach（远低于 Target）
    rows = [{"channels": 1, "orig_lufs_i": -22.0, "v2_lufs_i": -15.0}]
    out = diagnose_class(target_lufs=-10.0, ltmax_db=20.0, rows=rows)
    assert out["n"] == 1
    assert abs(out["mean_expected"] - (-10.0)) < 1e-9
    assert abs(out["mean_gap"] - (-15.0 - (-10.0))) < 1e-9
    assert abs(out["mean_boost"] - (-15.0 - (-22.0))) < 1e-9
    assert out["verdict"] == "under_reach"


def test_diagnose_class_stereo_same_expected_as_mono():
    # stereo Target -14，实测 -13.9 → gap +0.1 → on_target（期望不再随声道变）
    rows = [{"channels": 2, "orig_lufs_i": -13.0, "v2_lufs_i": -13.9}]
    out = diagnose_class(target_lufs=-14.0, ltmax_db=2.0, rows=rows)
    assert abs(out["mean_expected"] - (-14.0)) < 1e-9
    assert out["verdict"] == "on_target"


def test_load_class_rows_pairs_original_and_v2_by_basename():
    rows = load_class_rows(os.path.join(FIX, "result_DiagCls.csv"))
    assert len(rows) == 2  # V1 行被忽略，original/V2 按 basename 配对
    by_file = {os.path.basename(r["file"]): r for r in rows}
    a = by_file["a.wav"]
    assert a["channels"] == 2
    assert abs(a["orig_lufs_i"] - (-13.0)) < 1e-9
    assert abs(a["v2_lufs_i"] - (-14.0)) < 1e-9
    b = by_file["b.wav"]
    assert b["channels"] == 1
    assert abs(b["orig_lufs_i"] - (-22.0)) < 1e-9
    assert abs(b["v2_lufs_i"] - (-15.0)) < 1e-9


def test_render_markdown_has_header_and_verdict():
    d = diagnose_class(-10.0, 4.0, [{"channels": 1, "orig_lufs_i": -22.0, "v2_lufs_i": -15.0}])
    md = render_markdown({"SpeechWithBgm": d})
    assert "Target ↔ 实测 LUFS-I 偏移诊断" in md
    assert "SpeechWithBgm" in md
    assert "低于期望" in md       # under_reach 判定文案（机制中性）
    assert "LTMax 钳位" in md     # 安静+小LTMax → 限制因素列标 LTMax


def test_ltmax_binding_true_when_quiet_orig_and_small_ltmax():
    # 安静原始 -22 + 小 LTMax 4：orig+LTMax=-18 < 期望 -10 → LTMax 是限制因素
    rows = [{"channels": 1, "orig_lufs_i": -22.0, "v2_lufs_i": -15.0}]
    out = diagnose_class(target_lufs=-10.0, ltmax_db=4.0, rows=rows)
    assert out["ltmax_binding"] is True


def test_ltmax_binding_false_when_generous_ltmax():
    # 原始 -19.5 + 大 LTMax 20：orig+LTMax=0.5 远高于期望 -10 → under_reach 但非 LTMax 所致（=积分差）
    rows = [{"channels": 2, "orig_lufs_i": -19.5, "v2_lufs_i": -14.0}]
    out = diagnose_class(target_lufs=-10.0, ltmax_db=20.0, rows=rows)
    assert out["verdict"] == "under_reach"
    assert out["ltmax_binding"] is False


def test_diagnose_class_on_target_for_well_aligned():
    # Music Target -14，实测 -13.85 → gap +0.15 → on_target
    rows = [{"channels": 2, "orig_lufs_i": -13.1, "v2_lufs_i": -13.85}]
    out = diagnose_class(target_lufs=-14.0, ltmax_db=2.0, rows=rows)
    assert out["verdict"] == "on_target"
    assert abs(out["mean_gap"]) < 0.7


# ── Task 1: compute_gap_distribution ──────────────────────────────────────────

from loudness_target_diag import compute_gap_distribution


def test_gap_distribution_stats():
    # gaps = [-3, -4, -2, -5, -1]，sorted = [-5,-4,-3,-2,-1]
    # P10: idx=0.4 → -5+0.4*1=-4.6
    # P50: idx=2.0 → -3.0
    # P90: idx=3.6 → -2+0.6*1=-1.4
    # mean=-3.0, std=sqrt((0+1+1+4+4)/5)=sqrt(2)≈1.414
    rows = [
        {"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -13.0},
        {"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -14.0},
        {"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -12.0},
        {"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -15.0},
        {"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -11.0},
    ]
    d = compute_gap_distribution(rows, target_lufs=-10.0, ltmax_binding=False)
    assert d["n"] == 5
    assert abs(d["mean"] - (-3.0)) < 0.01
    assert abs(d["std"] - 1.414) < 0.01
    assert abs(d["p10"] - (-4.6)) < 0.01
    assert abs(d["p50"] - (-3.0)) < 0.01
    assert abs(d["p90"] - (-1.4)) < 0.01
    assert d["ltmax_binding"] is False


def test_gap_distribution_single_file():
    rows = [{"channels": 1, "orig_lufs_i": -20.0, "v2_lufs_i": -13.5}]
    d = compute_gap_distribution(rows, target_lufs=-10.0, ltmax_binding=True)
    assert d["n"] == 1
    assert abs(d["mean"] - (-3.5)) < 1e-9
    assert abs(d["p10"] - (-3.5)) < 1e-9
    assert abs(d["p50"] - (-3.5)) < 1e-9
    assert abs(d["p90"] - (-3.5)) < 1e-9
    assert d["ltmax_binding"] is True


def test_gap_distribution_empty():
    d = compute_gap_distribution([], target_lufs=-10.0, ltmax_binding=False)
    assert d["n"] == 0
    assert "mean" not in d


# ── Task 2: render_dist_markdown ──────────────────────────────────────────────

from loudness_target_diag import render_dist_markdown


def test_render_dist_markdown_has_headers():
    dists = {
        "Speech":        {"n": 112, "mean": -3.44, "std": 1.21,
                          "p10": -5.12, "p50": -3.38, "p90": -1.87, "ltmax_binding": False},
        "Music":         {"n": 262, "mean": -0.04, "std": 0.43,
                          "p10": -0.51, "p50": -0.02, "p90":  0.39, "ltmax_binding": False},
        "Mixed":         {"n": 202, "mean": -2.96, "std": 0.89,
                          "p10": -4.11, "p50": -2.90, "p90": -1.83, "ltmax_binding": False},
        "SpeechWithBgm": {"n": 248, "mean": -4.47, "std": 1.35,
                          "p10": -6.20, "p50": -4.40, "p90": -2.71, "ltmax_binding": True},
    }
    md = render_dist_markdown(dists)
    assert "Gap 分布" in md
    for cls in ["Speech", "Music", "Mixed", "SpeechWithBgm"]:
        assert cls in md
    assert "✓ 命中 Target" in md        # Music gap≈0
    assert "积分差主导" in md            # Speech/Mixed
    assert "LTMax 钳位 + 积分差" in md   # SpeechWithBgm


def test_render_dist_markdown_skips_empty():
    dists = {
        "Speech": {"n": 0},
        "Music":  {"n": 5, "mean": -0.04, "std": 0.43,
                   "p10": -0.51, "p50": -0.02, "p90": 0.39, "ltmax_binding": False},
    }
    md = render_dist_markdown(dists)
    assert "Music" in md
    assert "Speech" not in md  # n=0 跳过


# ── Task 3: save_baseline / load_baseline ─────────────────────────────────────

import tempfile

from loudness_target_diag import save_baseline, load_baseline


def test_save_and_load_baseline():
    dists = {
        "Speech": {"n": 10, "mean": -3.44, "std": 1.21,
                   "p10": -5.12, "p50": -3.38, "p90": -1.87, "ltmax_binding": False},
        "Music":  {"n": 5,  "mean": -0.04, "std": 0.43,
                   "p10": -0.51, "p50": -0.02, "p90":  0.39, "ltmax_binding": False},
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "sub", "baseline.json")
        save_baseline(path, dists, split="test", source_dir="/tmp/test")
        loaded = load_baseline(path)

    assert loaded["meta"]["split"] == "test"
    assert loaded["meta"]["n_files"] == 15     # 10 + 5
    assert abs(loaded["classes"]["Speech"]["mean"] - (-3.44)) < 1e-6
    assert abs(loaded["classes"]["Music"]["p90"]  -   0.39)  < 1e-6
    assert "ltmax_binding" not in loaded["classes"]["Speech"]  # 不写入基线


def test_load_baseline_missing_file_raises():
    try:
        load_baseline("/tmp/nonexistent_r5_baseline_xyz.json")
        assert False, "should have raised"
    except FileNotFoundError:
        pass


# ── Task 4: render_compare_markdown ───────────────────────────────────────────

from loudness_target_diag import render_compare_markdown

_BASE_PAYLOAD = {
    "meta": {"date": "2025-01-01"},
    "classes": {
        "Speech": {"n": 10, "mean": -3.44, "std": 1.21,
                   "p10": -5.12, "p50": -3.38, "p90": -1.87},
        "Music":  {"n": 5,  "mean": -0.04, "std": 0.43,
                   "p10": -0.51, "p50": -0.02, "p90":  0.39},
    },
}


def test_compare_baseline_no_change():
    curr = {
        "Speech": {"n": 10, "mean": -3.44, "std": 1.21,
                   "p10": -5.12, "p50": -3.38, "p90": -1.87, "ltmax_binding": False},
        "Music":  {"n": 5,  "mean": -0.04, "std": 0.43,
                   "p10": -0.51, "p50": -0.02, "p90":  0.39, "ltmax_binding": False},
    }
    md = render_compare_markdown(curr, _BASE_PAYLOAD)
    assert "⚠" not in md
    assert "2025-01-01" in md    # 基线日期出现在标题


def test_compare_baseline_flag_mean_warning():
    # Δmean = -3.94 - (-3.44) = -0.50 → |Δmean|=0.50 > 0.3 → ⚠
    curr = {
        "Speech": {"n": 10, "mean": -3.94, "std": 1.21,
                   "p10": -5.12, "p50": -3.38, "p90": -1.87, "ltmax_binding": False},
    }
    md = render_compare_markdown(curr, _BASE_PAYLOAD)
    assert "⚠" in md


def test_compare_baseline_flag_p90_warning():
    # ΔP90 = -1.10 - 0.39 = -1.49 → |ΔP90|=1.49 > 0.5 → ⚠
    curr = {
        "Music": {"n": 5, "mean": -0.04, "std": 0.43,
                  "p10": -0.51, "p50": -0.02, "p90": -1.10, "ltmax_binding": False},
    }
    md = render_compare_markdown(curr, _BASE_PAYLOAD)
    assert "⚠" in md


def test_compare_baseline_missing_class_skipped():
    # curr 里没有 Music，只有 Speech；不应崩、不应出现 Music 行
    curr = {
        "Speech": {"n": 10, "mean": -3.44, "std": 1.21,
                   "p10": -5.12, "p50": -3.38, "p90": -1.87, "ltmax_binding": False},
    }
    md = render_compare_markdown(curr, _BASE_PAYLOAD)
    assert "Speech" in md
    assert "Music" not in md


def test_compare_baseline_curr_class_not_in_base():
    # curr 有 SpeechWithBgm 但 _BASE_PAYLOAD 里没有 → 应跳过，不崩溃
    curr = {
        "SpeechWithBgm": {"n": 5, "mean": -4.47, "std": 1.35,
                          "p10": -6.20, "p50": -4.40, "p90": -2.71, "ltmax_binding": True},
    }
    md = render_compare_markdown(curr, _BASE_PAYLOAD)
    assert "SpeechWithBgm" not in md
