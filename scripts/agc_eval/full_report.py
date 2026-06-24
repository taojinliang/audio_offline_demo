#!/usr/bin/env python3
"""full_report.py — 整合 agc_eval 语料级输出，生成 FULL_REPORT.md。

由 run_eval.sh --full 调用：读 result_<Class>.csv（§1 稳态）+ 算 gain（§2）
→ 写 FULL_REPORT.md（§3 汇总）。算法固有特性（阶跃/THD+N，与语料无关）
不在此报告内，改用独立的 algo_characteristics.py 按需测量。
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import re
import sys

import numpy as np
import soundfile as sf

import gain_histogram as gh


CLASS_ORDER = ["Speech", "Music", "Mixed", "SpeechWithBgm", "Unknown"]
PHASES = ["original", "V1", "V2"]


def _col(rows, key):
    out = []
    for r in rows:
        try:
            v = float(r[key])
        except (KeyError, ValueError):
            continue
        if not math.isnan(v):
            out.append(v)
    return out


def _mean(vals):
    return float(np.mean(vals)) if vals else float("nan")


def _max(vals):
    return float(np.max(vals)) if vals else float("nan")


def summarize_eval_csv(csv_path):
    """读单类 result_<Class>.csv → {phase: set级指标 dict}。phase ∈ original/V1/V2。"""
    by_phase = {p: [] for p in PHASES}
    with open(csv_path) as fh:
        for row in csv.DictReader(fh):
            m = re.match(r"(original|V1|V2)\(", row["label"])
            if m:
                by_phase[m.group(1)].append(row)
    out = {}
    for phase, rows in by_phase.items():
        if not rows:
            continue
        li = np.array(_col(rows, "lufs_i"))
        tp = np.array(_col(rows, "true_peak_db"))
        plr = np.array(_col(rows, "plr"))
        out[phase] = {
            "n": len(rows),
            "lufs_i_mean": float(li.mean()) if li.size else float("nan"),
            "lufs_i_std": float(li.std()) if li.size else float("nan"),
            "lufs_i_min": float(li.min()) if li.size else float("nan"),
            "lufs_i_max": float(li.max()) if li.size else float("nan"),
            "lufs_s_std_mean": _mean(_col(rows, "lufs_s_std")),
            "lufs_m_swing_mean": _mean(_col(rows, "lufs_m_swing")),
            "lufs_m_swing_max": _max(_col(rows, "lufs_m_swing")),
            "lra_mean": _mean(_col(rows, "lra")),
            "dbtp_mean": float(tp.mean()) if tp.size else float("nan"),
            "dbtp_max": float(tp.max()) if tp.size else float("nan"),
            "dbtp_violation_pct": float(100.0 * np.mean(tp > -1.0)) if tp.size else float("nan"),
            "plr_mean": float(plr.mean()) if plr.size else float("nan"),
            "plr_min": float(plr.min()) if plr.size else float("nan"),
            "pump_mean": _mean(_col(rows, "pump_index")),
        }
    return out


def pooled_gain_stats(pairs):
    """pairs = [(input_wav, processed_wav), ...] → 池化所有有效 gain 后的 gain_stats。
    返回 gain_histogram.gain_stats 的字段；附 _n / _skipped。"""
    pooled = []
    n = skipped = 0
    for in_p, proc_p in pairs:
        try:
            ia, sr = sf.read(in_p, always_2d=False)
            pa, _ = sf.read(proc_p, always_2d=False)
            g = gh.compute_gain(np.asarray(ia, dtype=np.float64),
                                np.asarray(pa, dtype=np.float64), sr)
            valid = g[~np.isnan(g)]
            if valid.size:
                pooled.append(valid)
                n += 1
            else:
                skipped += 1
        except Exception:
            skipped += 1
    if not pooled:
        return {"_n": 0, "_skipped": skipped}
    stats = gh.gain_stats(np.concatenate(pooled))
    stats["_n"] = n
    stats["_skipped"] = skipped
    return stats


def _class_file_paths(csv_path):
    """从 result_<Class>.csv 取 {original:[...], V1:[...], V2:[...]} 的 file 路径（按行序）。"""
    paths = {p: [] for p in PHASES}
    with open(csv_path) as fh:
        for row in csv.DictReader(fh):
            m = re.match(r"(original|V1|V2)\(", row["label"])
            if m:
                paths[m.group(1)].append(row["file"])
    return paths


def aggregate_gain_by_class(output_dir):
    """遍历 output_dir 下 result_<Class>.csv → {cls: {'V1':stats,'V2':stats}}。
    gain = compute_gain(original, V1/V2)，按文件顺序配对。"""
    out = {}
    for fn in sorted(os.listdir(output_dir)):
        m = re.match(r"result_(\w+)\.csv$", fn)
        if not m:
            continue
        cls = m.group(1)
        paths = _class_file_paths(os.path.join(output_dir, fn))
        orig = paths["original"]
        if not orig:
            continue
        v1_pairs = list(zip(orig, paths["V1"]))
        v2_pairs = list(zip(orig, paths["V2"]))
        out[cls] = {
            "V1": pooled_gain_stats(v1_pairs),
            "V2": pooled_gain_stats(v2_pairs),
        }
    return out


def _f(v, p=2):
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{p}f}"


def build_full_report(meta, eval_by_cls, gain_by_cls):
    L = []
    L.append("# 音量均衡完整评测报告\n")
    L.append(f"- 输入语料：{meta.get('input_dir','?')}  文件数：{meta.get('n_total','?')}\n")

    # §1 语料稳态指标
    L.append("\n## §1 语料稳态指标（original / V1 / V2，按 V2 分类）\n")
    for cls in [c for c in CLASS_ORDER if c in eval_by_cls]:
        L.append(f"\n### {cls}\n")
        L.append("| phase | LUFS-I | σ | min~max | LUFS-S σ | LUFS-M Δ(max) | LRA | dBTP(max/>-1%) | PLR(min) | Pump% |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for ph in PHASES:
            s = eval_by_cls[cls].get(ph)
            if not s:
                continue
            L.append(f"| {ph} | {_f(s['lufs_i_mean'])} | {_f(s['lufs_i_std'])} | "
                     f"{_f(s['lufs_i_min'],1)}~{_f(s['lufs_i_max'],1)} | {_f(s['lufs_s_std_mean'])} | "
                     f"{_f(s['lufs_m_swing_mean'],1)}({_f(s['lufs_m_swing_max'],1)}) | {_f(s['lra_mean'],1)} | "
                     f"{_f(s['dbtp_mean'],1)}({_f(s['dbtp_max'],1)}/{_f(s['dbtp_violation_pct'],0)}%) | "
                     f"{_f(s['plr_mean'],1)}({_f(s['plr_min'],1)}) | {_f(s['pump_mean'],1)} |")

    # §2 Gain 分布
    L.append("\n## §2 Gain 分布（按 V2 分类）\n")
    L.append("| 类 | V1 mean/std | V2 mean/std | V2 range | 抬升% | 下压% | 中性% | (n/skip) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for cls in [c for c in CLASS_ORDER if c in gain_by_cls]:
        v1 = gain_by_cls[cls]["V1"]; v2 = gain_by_cls[cls]["V2"]
        if v2.get("_n", 0) == 0:
            L.append(f"| {cls} | n/a | n/a | n/a | | | | (0/{v2.get('_skipped',0)}) |")
            continue
        L.append(f"| {cls} | {_f(v1.get('mean'),1)}/{_f(v1.get('std'),1)} | "
                 f"{_f(v2['mean'],1)}/{_f(v2['std'],1)} | {_f(v2['min'],1)}~{_f(v2['max'],1)} | "
                 f"{_f(v2['pct_boost'],0)} | {_f(v2['pct_cut'],0)} | {_f(v2['pct_neutral'],0)} | "
                 f"({v2['_n']}/{v2['_skipped']}) |")

    # §3 汇总总览（仅类相关指标）
    L.append("\n## §3 汇总总览表（V2，仅类相关指标）\n")
    L.append("| 类 | LUFS-I σ | dBTP违规% | Pump% | gain mean |")
    L.append("|---|---|---|---|---|")
    for cls in [c for c in CLASS_ORDER if c in eval_by_cls]:
        v2 = eval_by_cls[cls].get("V2", {})
        g2 = gain_by_cls.get(cls, {}).get("V2", {})
        L.append(f"| {cls} | {_f(v2.get('lufs_i_std'))} | {_f(v2.get('dbtp_violation_pct'),0)} | "
                 f"{_f(v2.get('pump_mean'),1)} | {_f(g2.get('mean'),1)} |")

    return "\n".join(L) + "\n"


def write_report(path, md):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(md)
    return path


def main(argv):
    ap = argparse.ArgumentParser(description="生成 FULL_REPORT.md（由 run_eval.sh --full 调用）")
    ap.add_argument("--output-dir", required=True, help="run_eval 输出目录（含 result_<Class>.csv + v1/ + v2/）")
    ap.add_argument("--input-dir", required=True, help="评测输入语料目录")
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args(argv)

    # §1 稳态：逐类 CSV
    eval_by_cls = {}
    for fn in sorted(os.listdir(a.output_dir)):
        m = re.match(r"result_(\w+)\.csv$", fn)
        if m:
            eval_by_cls[m.group(1)] = summarize_eval_csv(os.path.join(a.output_dir, fn))

    # §2 gain（需 v1/v2 wav 仍在）
    gain_by_cls = aggregate_gain_by_class(a.output_dir)

    n_total = sum(s.get("V2", {}).get("n", 0) for s in eval_by_cls.values())
    md = build_full_report({"input_dir": a.input_dir, "n_total": n_total},
                           eval_by_cls, gain_by_cls)
    out = write_report(os.path.join(a.output_dir, "FULL_REPORT.md"), md)
    print(f"[full_report] 已写: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
