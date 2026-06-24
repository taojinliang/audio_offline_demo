import os, sys, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import metrics_ledger as ml

FIX = os.path.join(os.path.dirname(__file__), "..", "fixtures")


def test_parse_agc_csv_sigma_and_overs():
    res = ml.parse_agc_class_csv(os.path.join(FIX, "result_Mixed.csv"), "Mixed")
    # V2 lufs_i = [-14, -16] → std (population) = 1.0
    assert abs(res["sigma"] - 1.0) < 1e-6
    assert res["support"] == 2
    # V2 true_peak_db = [-0.8, -2.0]，>-1 的有 1 条（-0.8）
    assert res["tp_overs_v2"] == 1
    assert res["tp_overs_v1"] == 0
    # pump 均值 V2 = (20+30)/2 = 25；V1 = 40
    assert abs(res["pump_v2"] - 25.0) < 1e-6
    assert abs(res["pump_v1"] - 40.0) < 1e-6


def test_parse_agc_csv_nf_depth():
    res = ml.parse_agc_class_csv(os.path.join(FIX, "result_Mixed.csv"), "Mixed")
    # V1 nf_depth = [40.0] → 40.0；V2 = [39.0, 39.0] → 39.0
    assert abs(res["nf_depth_v1"] - 40.0) < 1e-6
    assert abs(res["nf_depth_v2"] - 39.0) < 1e-6
    assert res["nf_support"] == 2


def test_parse_agc_csv_missing_nf_column_backward_compat(tmp_path):
    """旧 CSV 无 nf_depth 列：nf_depth 退化为 nan、nf_support=0，不影响其他指标。"""
    import math
    p = tmp_path / "result_Old.csv"
    p.write_text(
        "label,file,lufs_i,pump_index,true_peak_db\n"
        "V1(Old),/a.wav,-20.0,40.0,-1.5\n"
        "V2(Old),/a.wav,-14.0,20.0,-0.8\n"
    )
    res = ml.parse_agc_class_csv(str(p), "Old")
    assert res["nf_support"] == 0
    assert math.isnan(res["nf_depth_v2"])
    assert abs(res["pump_v2"] - 20.0) < 1e-6  # 其他指标不受影响


def test_nf_depth_guardrail_fires(tmp_path):
    """V2 底噪深度比 V1 收窄超过 NF_DEPTH_TOL → 记一次护栏违规。"""
    p = tmp_path / "result_Music.csv"
    # V1 depth=40，V2 depth=35（收窄 5 > tol 3）→ 触发 nf 护栏；tp/pump 设为不违规
    p.write_text(
        "label,file,lufs_i,pump_index,true_peak_db,nf_depth\n"
        "V1(Music),/a.wav,-16.0,30.0,-2.0,40.0\n"
        "V2(Music),/a.wav,-16.0,20.0,-2.0,35.0\n"
        "V2(Music),/b.wav,-16.0,20.0,-2.0,35.0\n"
    )
    agg = ml.aggregate_agc(str(tmp_path))
    assert agg["guard_violations"] >= 1
    assert abs(agg["nf_depth_v2"] - 35.0) < 1e-6
    assert abs(agg["nf_depth_v1"] - 40.0) < 1e-6


def test_nf_depth_within_tol_no_violation(tmp_path):
    """V2 底噪深度收窄在容差内 → 不触发 nf 护栏。"""
    p = tmp_path / "result_Music.csv"
    p.write_text(
        "label,file,lufs_i,pump_index,true_peak_db,nf_depth\n"
        "V1(Music),/a.wav,-16.0,30.0,-2.0,40.0\n"
        "V2(Music),/a.wav,-16.0,20.0,-2.0,38.0\n"  # 收窄 2 < tol 3
    )
    agg = ml.aggregate_agc(str(tmp_path))
    assert agg["guard_violations"] == 0


def test_parse_classifier_report():
    rep = ml.parse_classifier_report(os.path.join(FIX, "eval_report.json"))
    assert abs(rep["macro_f1"] - 0.92) < 1e-9
    assert abs(rep["accuracy"] - 0.9) < 1e-9
    assert abs(rep["per_class_f1"]["mixed"] - 0.94) < 1e-9


def test_compute_score_sigma_dominates_with_pump_and_f1():
    # agg_sigma=2.0, pump_avg=20(%)→0.2归一, macro_f1=0.96, base_f1=0.95
    # score = 2.0 + 0.3*0.2 - 2.0*(0.96-0.95) = 2.0 + 0.06 - 0.02 = 2.04
    s = ml.compute_score(agg_sigma=2.0, pump_avg=20.0, macro_f1=0.96,
                         base_f1=0.95, guard_violations=0, w_pump=0.3, w_f1=2.0)
    assert abs(s - 2.04) < 1e-9


def test_compute_score_guard_penalty():
    s = ml.compute_score(agg_sigma=2.0, pump_avg=0.0, macro_f1=0.96,
                         base_f1=0.95, guard_violations=1, w_pump=0.3, w_f1=2.0)
    # 2.0 + 0(pump) - 2.0*0.01(f1奖励) + 10(penalty) = 11.98；远高于任何无违规轮(~2)
    assert abs(s - 11.98) < 1e-9
    assert s > 11.0


def test_aggregate_and_guards(tmp_path):
    import shutil
    shutil.copy(os.path.join(FIX, "result_Mixed.csv"), tmp_path / "result_Music.csv")
    shutil.copy(os.path.join(FIX, "result_Mixed.csv"), tmp_path / "result_Mixed.csv")
    agg = ml.aggregate_agc(str(tmp_path))
    # support 加权均值 σ = (1.0*2 + 1.0*2)/4 = 1.0
    assert abs(agg["agg_sigma"] - 1.0) < 1e-6
    # guard: V2 tp_overs(1) > V1(0) → 违规计数≥1
    assert agg["guard_violations"] >= 1


def test_append_ledger_writes_jsonl_and_md(tmp_path):
    rec = {"iter_id": 0, "macro_f1": 0.9586, "agg_sigma": 2.0, "score": 2.0, "note": "baseline"}
    ml.append_ledger(str(tmp_path), rec)
    assert (tmp_path / "ledger.jsonl").exists()
    assert (tmp_path / "ledger.md").exists()
    lines = (tmp_path / "ledger.jsonl").read_text().strip().splitlines()
    assert json.loads(lines[-1])["iter_id"] == 0
