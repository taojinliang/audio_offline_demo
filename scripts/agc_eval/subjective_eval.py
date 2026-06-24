#!/usr/bin/env python3
"""subjective_eval.py —— V1/V2 主观试听清单生成器。

给一个目录的原始 PCM s16 wav，批量调 build/audio_offline_demo 跑 V1/V2 并**保留**成品，
成品平铺写到 output_dir（post 目录），以原名加后缀命名：<stem>_V1.wav / <stem>_V2.wav。
再复用 evaluate.evaluate_file 算 original/V1/V2 三版客观指标，
最后产出一份 subjective_eval.xlsx 试听清单：每行一个素材，含三版本路径超链接 +
客观指标参考（LUFS-I / LUFS-S σ / Pump% / dBTP）+ 留空的主观打分列。
"""
import argparse
import glob
import os
import subprocess
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from evaluate import evaluate_file  # 复用逐文件客观指标计算

# 试听清单展示的客观指标（FileMetrics 字段名 → 列里用的友好名见 write_xlsx）
METRIC_FIELDS = ("lufs_i", "lufs_s_std", "pump_index", "true_peak_db")


def is_pcm_s16_wav(path: str) -> bool:
    """True 当且仅当 path 是 PCM 16-bit WAV（demo 唯一支持的输入格式）。"""
    try:
        with wave.open(path, "rb") as w:
            # wave 模块只认 PCM；非 PCM（float 等）会抛 Error。
            return w.getsampwidth() == 2
    except (wave.Error, EOFError, OSError):
        return False


def _pick_metrics(path: str) -> dict:
    """对单文件算 FileMetrics，抽出 METRIC_FIELDS 成 {字段: float}。"""
    m = evaluate_file(path)
    return {f: float(getattr(m, f)) for f in METRIC_FIELDS}


def eval_three(src: str, v1: str, v2: str) -> dict:
    """算 original/V1/V2 三版客观指标，返回 {version: {字段: float}}。"""
    return {
        "original": _pick_metrics(src),
        "v1": _pick_metrics(v1),
        "v2": _pick_metrics(v2),
    }


# 列布局：(指标字段, 友好前缀)；版本后缀用 orig/V1/V2
_METRIC_COLS = (
    ("lufs_i", "LUFS-I"),
    ("lufs_s_std", "LUFS-S σ"),
    ("pump_index", "Pump%"),
    ("true_peak_db", "dBTP"),
)
_VER_KEYS = (("original", "orig"), ("v1", "V1"), ("v2", "V2"))
_SUBJECTIVE_COLS = ("更优版本", "V1评分", "V2评分", "备注")


def _build_header() -> list:
    header = ["file", "original", "v1", "v2"]
    for field, label in _METRIC_COLS:
        for _vk, suffix in _VER_KEYS:
            header.append(f"{label}({suffix})")
    header.extend(_SUBJECTIVE_COLS)
    return header


def write_xlsx(out_path: str, rows: list) -> None:
    """把每行素材写成 xlsx 试听清单。路径列写成超链接，主观列留空，表头冻结。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "subjective_eval"

    header = _build_header()
    ws.append(header)
    ws.freeze_panes = "A2"  # 冻结表头行

    for r in rows:
        ws.append([None] * len(header))
        row_idx = ws.max_row
        cell = {h: ws.cell(row=row_idx, column=i + 1) for i, h in enumerate(header)}

        cell["file"].value = r["file"]
        for col, key in (("original", "original"), ("v1", "v1"), ("v2", "v2")):
            c = cell[col]
            path = r[key]
            c.value = path
            c.hyperlink = path  # 点击在系统播放器打开

        metrics = r["metrics"]
        for field, label in _METRIC_COLS:
            for vk, suffix in _VER_KEYS:
                cell[f"{label}({suffix})"].value = metrics[vk][field]
        # 主观列保持空（None）

    wb.save(out_path)


def run_demo(demo_bin, src, v1_out, v2_out, target_v1=-12, target_v2=-12):
    """subprocess 调 demo 跑 V1/V2。返回 (ok, err_msg)。"""
    cmd = [demo_bin, src, v1_out, v2_out,
           "--target-v1", str(target_v1), "--target-v2", str(target_v2)]
    env = dict(os.environ, AUDIO_DEMO_QUIET="1")
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-3:]
        return False, "demo 返回 %d: %s" % (proc.returncode, " / ".join(tail))
    if not (os.path.exists(v1_out) and os.path.exists(v2_out)):
        return False, "demo 未产出 v1/v2"
    return True, ""


def build_rows(input_dir, output_dir, demo_bin, target_v1=-12, target_v2=-12):
    """遍历 input_dir/*.wav，逐文件跑 demo + 算三版指标。

    V1/V2 成品平铺写到 output_dir（post 目录），以原名加后缀命名：
      <stem>_V1.wav / <stem>_V2.wav

    返回 (rows, skipped)：
      rows[i]   = {file, original, v1, v2, metrics}
      skipped[i] = (path, 原因)
    """
    os.makedirs(output_dir, exist_ok=True)

    rows, skipped = [], []
    for src in sorted(glob.glob(os.path.join(input_dir, "*.wav"))):
        name = os.path.basename(src)
        stem = name[:-4]
        if not is_pcm_s16_wav(src):
            skipped.append((src, "非 PCM s16 wav，已跳过（请先用 prepare_test_set.sh 转）"))
            continue
        v1_out = os.path.join(output_dir, "%s_V1.wav" % stem)
        v2_out = os.path.join(output_dir, "%s_V2.wav" % stem)
        ok, err = run_demo(demo_bin, src, v1_out, v2_out, target_v1, target_v2)
        if not ok:
            skipped.append((src, err))
            continue
        rows.append({
            "file": stem,
            "original": os.path.abspath(src),
            "v1": os.path.abspath(v1_out),
            "v2": os.path.abspath(v2_out),
            "metrics": eval_three(src, v1_out, v2_out),
        })
    return rows, skipped


def _default_demo_bin() -> str:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return os.path.join(root, "build", "audio_offline_demo")


def _default_output_dir() -> str:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return os.path.join(root, "test_set", "result", "subjective_eval")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="批量跑 V1/V2 并生成主观试听清单 xlsx（含客观指标参考）")
    ap.add_argument("input_dir", help="原始 wav 目录（PCM s16）")
    ap.add_argument("--output-dir", default=None, help="产物目录（默认 test_set/result/subjective_eval）")
    ap.add_argument("--demo", default=None, help="demo 二进制路径（默认 build/audio_offline_demo）")
    ap.add_argument("--target-v1", type=int, default=-12, help="透传 demo --target-v1（默认 -12）")
    ap.add_argument("--target-v2", type=int, default=-12, help="透传 demo --target-v2（默认 -12）")
    args = ap.parse_args(argv)

    demo_bin = args.demo or _default_demo_bin()
    output_dir = args.output_dir or _default_output_dir()

    if not os.access(demo_bin, os.X_OK):
        print("demo 二进制不存在或不可执行: %s" % demo_bin, file=sys.stderr)
        print("请先：cd %s && mkdir -p build && cd build && cmake .. && make -j"
              % os.path.dirname(os.path.dirname(demo_bin)), file=sys.stderr)
        return 1
    if not os.path.isdir(args.input_dir):
        print("输入目录不存在: %s" % args.input_dir, file=sys.stderr)
        return 1

    os.makedirs(output_dir, exist_ok=True)
    print("[subjective_eval] 输入目录: %s" % args.input_dir)
    print("[subjective_eval] 输出目录: %s" % output_dir)

    rows, skipped = build_rows(args.input_dir, output_dir, demo_bin,
                               args.target_v1, args.target_v2)
    if not rows:
        print("未产出任何可评测文件（输入目录无合法 PCM s16 wav？）", file=sys.stderr)

    xlsx_path = os.path.join(output_dir, "subjective_eval.xlsx")
    write_xlsx(xlsx_path, rows)

    print("\n[subjective_eval] 完成：成功 %d 个，跳过 %d 个" % (len(rows), len(skipped)))
    for path, reason in skipped:
        print("  跳过 %s —— %s" % (os.path.basename(path), reason))
    print("[subjective_eval] 试听清单: %s" % xlsx_path)
    print("[subjective_eval] V1/V2 成品: %s/<原名>_V1.wav · <原名>_V2.wav" % output_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
