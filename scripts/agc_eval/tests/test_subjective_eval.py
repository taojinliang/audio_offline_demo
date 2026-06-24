"""subjective_eval.py 单元/集成测试。"""
import os
import sys

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import subjective_eval as se


def _write_wav(path, sr=48000, dur=1.0, subtype="PCM_16", freq=440.0):
    t = np.arange(int(sr * dur)) / sr
    x = 0.2 * np.sin(2 * np.pi * freq * t)
    sf.write(path, x.astype(np.float32), sr, subtype=subtype)
    return path


def test_is_pcm_s16_wav_true_for_s16(tmp_path):
    p = _write_wav(str(tmp_path / "s16.wav"), subtype="PCM_16")
    assert se.is_pcm_s16_wav(p) is True


def test_is_pcm_s16_wav_false_for_float(tmp_path):
    p = _write_wav(str(tmp_path / "f32.wav"), subtype="FLOAT")
    assert se.is_pcm_s16_wav(p) is False


def test_eval_three_returns_metrics_for_each_version(tmp_path):
    src = _write_wav(str(tmp_path / "src.wav"), freq=440.0)
    v1 = _write_wav(str(tmp_path / "v1.wav"), freq=440.0)
    v2 = _write_wav(str(tmp_path / "v2.wav"), freq=440.0)
    m = se.eval_three(src, v1, v2)
    assert set(m.keys()) == {"original", "v1", "v2"}
    for ver in ("original", "v1", "v2"):
        assert set(m[ver].keys()) == {"lufs_i", "lufs_s_std", "pump_index", "true_peak_db"}
        for k, v in m[ver].items():
            assert isinstance(v, float)


def _fake_row(stem):
    mk = lambda base: {"lufs_i": base, "lufs_s_std": 1.0, "pump_index": 30.0, "true_peak_db": -2.0}
    return {
        "file": stem,
        "original": f"/abs/{stem}.wav",
        "v1": f"/abs/post/{stem}_V1.wav",
        "v2": f"/abs/post/{stem}_V2.wav",
        "metrics": {"original": mk(-20.0), "v1": mk(-12.0), "v2": mk(-13.0)},
    }


def test_write_xlsx_header_paths_metrics_and_empty_subjective(tmp_path):
    import openpyxl
    out = str(tmp_path / "list.xlsx")
    se.write_xlsx(out, [_fake_row("a"), _fake_row("b")])

    wb = openpyxl.load_workbook(out)
    ws = wb.active
    header = [c.value for c in ws[1]]
    # 列序：标识 + 3 路径 + 4 指标×3 版本 + 4 主观列 = 20 列
    assert header[:4] == ["file", "original", "v1", "v2"]
    assert "LUFS-I(orig)" in header and "Pump%(V2)" in header and "dBTP(orig)" in header
    assert header[-4:] == ["更优版本", "V1评分", "V2评分", "备注"]
    assert len(header) == 20

    # 第 2 行（第一条数据）
    row2 = {h: c for h, c in zip(header, ws[2])}
    assert row2["file"].value == "a"
    assert row2["original"].value == "/abs/a.wav"
    assert row2["original"].hyperlink is not None      # 路径写成超链接
    assert row2["LUFS-I(orig)"].value == -20.0
    assert row2["LUFS-I(V1)"].value == -12.0
    # 主观列留空给人填
    assert row2["更优版本"].value is None
    assert row2["V1评分"].value is None


# ---- 集成：用真实 demo 二进制跑 ----
import pytest

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_DEMO_BIN = os.path.join(_PROJECT_ROOT, "build", "audio_offline_demo")


@pytest.mark.skipif(not os.access(_DEMO_BIN, os.X_OK), reason="demo 二进制未构建")
def test_build_rows_runs_demo_keeps_outputs_and_skips_non_s16(tmp_path):
    in_dir = tmp_path / "input"
    in_dir.mkdir()
    _write_wav(str(in_dir / "good.wav"), subtype="PCM_16")   # 合法输入
    _write_wav(str(in_dir / "bad.wav"), subtype="FLOAT")     # 应被跳过

    out_dir = tmp_path / "out"
    rows, skipped = se.build_rows(str(in_dir), str(out_dir), _DEMO_BIN)

    # 1 条成功、1 条跳过
    assert len(rows) == 1
    assert rows[0]["file"] == "good"
    assert len(skipped) == 1
    assert os.path.basename(skipped[0][0]) == "bad.wav"

    # V1/V2 成品平铺落盘保留，以原名加 _V1/_V2 后缀命名
    assert os.path.exists(os.path.join(str(out_dir), "good_V1.wav"))
    assert os.path.exists(os.path.join(str(out_dir), "good_V2.wav"))
    # 行里带三版指标
    assert set(rows[0]["metrics"].keys()) == {"original", "v1", "v2"}


@pytest.mark.skipif(not os.access(_DEMO_BIN, os.X_OK), reason="demo 二进制未构建")
def test_main_end_to_end_writes_xlsx(tmp_path):
    import openpyxl
    in_dir = tmp_path / "input"
    in_dir.mkdir()
    _write_wav(str(in_dir / "clip.wav"), subtype="PCM_16")
    out_dir = tmp_path / "out"

    rc = se.main([str(in_dir), "--output-dir", str(out_dir)])
    assert rc == 0

    xlsx = os.path.join(str(out_dir), "subjective_eval.xlsx")
    assert os.path.exists(xlsx)
    wb = openpyxl.load_workbook(xlsx)
    ws = wb.active
    assert ws.max_row == 2  # 表头 + 1 条数据
    assert ws.cell(row=2, column=1).value == "clip"
