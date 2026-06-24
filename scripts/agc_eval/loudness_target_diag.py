#!/usr/bin/env python3
"""loudness_target_diag.py — Target(目标 LUFS) ↔ 实测 LUFS-I 偏移诊断。

回答"目标值和实际值是否符合预期"：把 preset 的 Target 与 evaluate.py 实测 integrated
LUFS-I 对齐，残差即诊断信号。

机理（假设响度环路把瞬时响度伺服到 preset 的 TargetLevelDbfs，且评测口径与算法
内部口径同源）：
  => 期望 LUFS-I ≈ Target。
  残差 gap = 实测 − Target，主要来自：
    ① momentary↔integrated gap（动态/停顿内容，integrated 系统性低于 momentary 目标）；
    ② 长时增益上限 / 最小增益钳位（安静内容靠抬升够不到 Target）。
  `ltmax_binding` 列把 ① / ② 分开：True=钳位主导，False=积分差/门控主导。
"""
from __future__ import annotations

import csv
import os
import datetime
import json
import math as _math

# 各类 preset 的 (TargetLevelDbfs[目标 LUFS], LongTermMaxGainDb)。
# ⚠️ 以下为示例占位值，仅用于演示诊断流程；请替换为你自己算法的实际 preset 参数。
PRESETS: dict[str, tuple[float, float]] = {
    "Speech": (-16.0, 12.0),
    "Music": (-16.0, 6.0),
    "Mixed": (-16.0, 12.0),
    "SpeechWithBgm": (-16.0, 8.0),
}

VERDICT_LABEL = {
    "on_target": "✓ 符合预期",
    "under_reach": "⚠ 低于期望",
    "over": "⚠ 高于期望",
    "no_data": "—",
}

# 阈值：|gap| 在此内视为命中目标；超出视为抬升不足/过冲。
# 注：动态内容（Speech/SwB）因 momentary↔integrated gap 天然落于 Target 下方 ~3-4dB，
# 会被判 under_reach——此时看 `ltmax_binding`：False 即属积分差（非缺陷，属系统性偏移），
# True 才是 LTMax 钳位（安静内容抬不动，可调 LTMax/gate）。
GAP_TOLERANCE_DB = 1.5


def expected_lufs_i(target_lufs: float) -> float:
    """[校准后] 期望输出 LUFS-I = Target（绝对 LUFS）。

    声道求和校准（10log10(C) − 0.691）已在 C++ meter 内部完成，故期望与声道数无关。
    """
    return target_lufs


def classify_gap(gap_db: float) -> str:
    """gap = 实测 − 期望。far below=抬升不足；far above=过冲；其余=符合预期。"""
    if gap_db < -GAP_TOLERANCE_DB:
        return "under_reach"
    if gap_db > GAP_TOLERANCE_DB:
        return "over"
    return "on_target"


def load_class_rows(csv_path: str) -> list[dict]:
    """读 result_<Class>.csv，按 basename 配对 original/V2 行（忽略 V1）。

    返回 [{file, channels, orig_lufs_i, v2_lufs_i}, ...]，仅含同时有 original 与 V2 的文件。
    """
    orig: dict[str, dict] = {}
    v2: dict[str, dict] = {}
    with open(csv_path, newline="") as fp:
        for row in csv.DictReader(fp):
            label = row["label"]
            key = os.path.basename(row["file"])
            rec = {
                "file": row["file"],
                "channels": int(row["channels"]),
                "lufs_i": float(row["lufs_i"]),
            }
            if label.startswith("original("):
                orig[key] = rec
            elif label.startswith("V2("):
                v2[key] = rec

    out = []
    for key in orig:
        if key not in v2:
            continue
        out.append({
            "file": orig[key]["file"],
            "channels": v2[key]["channels"],
            "orig_lufs_i": orig[key]["lufs_i"],
            "v2_lufs_i": v2[key]["lufs_i"],
        })
    return out


def diagnose_class(target_lufs: float, ltmax_db: float, rows: list[dict]) -> dict:
    """按类聚合诊断。

    rows: [{channels, orig_lufs_i, v2_lufs_i}, ...]
    返回均值与判定：mean_orig/v2/boost/expected/gap、pct_under_reach、verdict、ltmax_binding。
    期望与声道数无关（校准后偏移已在 meter 内吸收）。
    """
    n = len(rows)
    if n == 0:
        return {"n": 0, "verdict": "no_data"}

    expected = expected_lufs_i(target_lufs)
    gaps = [r["v2_lufs_i"] - expected for r in rows]
    boosts = [r["v2_lufs_i"] - r["orig_lufs_i"] for r in rows]

    mean_gap = sum(gaps) / n
    pct_under = 100.0 * sum(1 for g in gaps if classify_gap(g) == "under_reach") / n
    mean_orig = sum(r["orig_lufs_i"] for r in rows) / n
    # LTMax 是否是限制因素：仅靠 LT 抬升（≤LTMax）够不到期望电平。
    # True → under_reach 主因是 LTMax 钳位；False → 噪声门/积分差等其它机制。
    ltmax_binding = (mean_orig + ltmax_db) < expected

    return {
        "n": n,
        "target_lufs": target_lufs,
        "ltmax_db": ltmax_db,
        "mean_orig": mean_orig,
        "mean_v2": sum(r["v2_lufs_i"] for r in rows) / n,
        "mean_boost": sum(boosts) / n,
        "mean_expected": expected,
        "mean_gap": mean_gap,
        "pct_under_reach": pct_under,
        "ltmax_binding": ltmax_binding,
        "verdict": classify_gap(mean_gap),
    }


def _percentile(sorted_vals: list[float], p: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    idx = p / 100.0 * (n - 1)
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (idx - lo) * (sorted_vals[hi] - sorted_vals[lo])


def compute_gap_distribution(rows: list[dict], target_lufs: float,
                              ltmax_binding: bool) -> dict:
    """每文件 gap = v2_lufs_i − target_lufs；返回分布统计。零额外依赖。"""
    n = len(rows)
    if n == 0:
        return {"n": 0}
    gaps = [r["v2_lufs_i"] - target_lufs for r in rows]
    mean = sum(gaps) / n
    std = (_math.sqrt(sum((g - mean) ** 2 for g in gaps) / n)
           if n > 1 else 0.0)
    s = sorted(gaps)
    return {
        "n": n,
        "mean": mean,
        "std": std,
        "p10": _percentile(s, 10),
        "p50": _percentile(s, 50),
        "p90": _percentile(s, 90),
        "ltmax_binding": ltmax_binding,
    }


def _dist_label(d: dict) -> str:
    if d.get("n", 0) == 0:
        return "—"
    mean = d["mean"]
    if abs(mean) <= 1.5:
        return "✓ 命中 Target"
    if mean > 1.5:
        return "⚠ 过冲"
    return "LTMax 钳位 + 积分差" if d["ltmax_binding"] else "积分差主导"


def render_dist_markdown(dists: dict[str, dict]) -> str:
    """gap 分布表 → markdown。"""
    lines = [
        "## Gap 分布（实测 LUFS-I − Target，per file）",
        "",
        "gap = 实测 integrated LUFS-I − preset Target；P10/P50/P90 = 第10/50/90百分位。",
        "gap 越负 = 实测越低于 Target；|gap| ≤ 1.5 视为命中。",
        "",
        "| 类            |   n | mean  |  std  |  P10  |  P50  |  P90  | 解读             |",
        "|---------------|-----|-------|-------|-------|-------|-------|------------------|",
    ]
    for cls, d in dists.items():
        if d.get("n", 0) == 0:
            continue
        lines.append(
            f"| {cls:<13} | {d['n']:>3} | {d['mean']:>+5.2f} | {d['std']:>5.2f} | "
            f"{d['p10']:>+5.2f} | {d['p50']:>+5.2f} | {d['p90']:>+5.2f} | "
            f"{_dist_label(d)} |"
        )
    return "\n".join(lines) + "\n"


def save_baseline(path: str, dists: dict[str, dict],
                  split: str = "unknown", source_dir: str = "") -> None:
    """把当次 gap 分布写成 JSON 基线文件。ltmax_binding 为运行时标志，不写入。"""
    n_total = sum(d.get("n", 0) for d in dists.values())
    payload = {
        "meta": {
            "date": datetime.date.today().isoformat(),
            "n_files": n_total,
            "split": split,
            "source_dir": source_dir,
        },
        "classes": {
            cls: {k: v for k, v in d.items() if k != "ltmax_binding"}
            for cls, d in dists.items()
            if d.get("n", 0) > 0
        },
    }
    dirpath = os.path.dirname(os.path.abspath(path))
    if dirpath:
        os.makedirs(dirpath, exist_ok=True)
    with open(path, "w") as fp:
        json.dump(payload, fp, indent=2)


def load_baseline(path: str) -> dict:
    """读基线 JSON；文件不存在时抛 FileNotFoundError（不静默忽略）。"""
    with open(path) as fp:
        return json.load(fp)


_WARN_MEAN_DB = 0.3   # |Δmean| 超此值标 ⚠
_WARN_P90_DB  = 0.5   # |ΔP90|  超此值标 ⚠


def render_compare_markdown(curr: dict[str, dict], base_payload: dict) -> str:
    """当次 gap 分布 vs 基线 Δ 对比表。"""
    base = base_payload.get("classes", {})
    base_date = base_payload.get("meta", {}).get("date", "?")
    lines = [
        f"## Gap 分布 vs 基线（{base_date}）",
        "",
        "Δ = 当次 − 基线；超阈（|Δmean| > 0.3dB 或 |ΔP90| > 0.5dB）时行末有警告标记。",
        "",
        "| 类            | mean  | Δmean  |  P10  |  ΔP10  |  P50  |  ΔP50  |  P90  |  ΔP90  |",
        "|---------------|-------|--------|-------|--------|-------|--------|-------|--------|",
    ]
    for cls, d in curr.items():
        if d.get("n", 0) == 0 or cls not in base:
            continue
        b = base[cls]
        dm   = d["mean"] - b["mean"]
        dp10 = d["p10"]  - b["p10"]
        dp50 = d["p50"]  - b["p50"]
        dp90 = d["p90"]  - b["p90"]
        warn = " ⚠" if abs(dm) > _WARN_MEAN_DB or abs(dp90) > _WARN_P90_DB else ""
        lines.append(
            f"| {cls:<13} | {d['mean']:>+5.2f} | {dm:>+5.2f} | "
            f"{d['p10']:>+5.2f} | {dp10:>+5.2f} | "
            f"{d['p50']:>+5.2f} | {dp50:>+5.2f} | "
            f"{d['p90']:>+5.2f} | {dp90:>+5.2f} |{warn}"
        )
    return "\n".join(lines) + "\n"


def render_markdown(diags: dict[str, dict]) -> str:
    """diags: {class_name: diagnose_class(...)} → markdown 诊断段。"""
    lines = [
        "## Target ↔ 实测 LUFS-I 偏移诊断",
        "",
        "期望 LUFS-I = Target；gap = 实测 − Target。",
        "|gap| ≤ 1.5 视为符合预期；远低于 = 抬升受限。限制因素：LTMax 钳位 vs 积分差/门控。",
        "",
        "| 类 | Target(LUFS) | LTMax | 期望 LUFS-I | 实测 LUFS-I | gap | 抬升% | under% | 判定 | 限制因素 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cls, d in diags.items():
        if d.get("n", 0) == 0:
            continue
        if d["verdict"] == "under_reach":
            cause = "LTMax 钳位" if d["ltmax_binding"] else "积分差/门控"
        else:
            cause = "—"
        lines.append(
            f"| {cls} | {d['target_lufs']:.0f} | {d['ltmax_db']:.0f} | "
            f"{d['mean_expected']:.2f} | {d['mean_v2']:.2f} | "
            f"{d['mean_gap']:+.2f} | {d['mean_boost']:+.1f} | {d['pct_under_reach']:.0f} | "
            f"{VERDICT_LABEL[d['verdict']]} | {cause} |"
        )
    return "\n".join(lines) + "\n"


def _main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Target↔实测 LUFS-I 偏移诊断（绝对 LUFS）")
    ap.add_argument("--output-dir", required=True,
                    help="run_eval --by-v2-class 的输出目录（含 result_<Class>.csv）")
    ap.add_argument("--md", default=None,
                    help="把均值诊断段写到此文件（默认仅打印）")
    ap.add_argument("--distribution", action="store_true",
                    help="额外输出每类 gap 分布（P10/P50/P90）；需要 --csv 产出的 CSV")
    ap.add_argument("--save-baseline", default=None, metavar="PATH",
                    help="把当次 gap 分布写成 JSON 基线文件")
    ap.add_argument("--compare-baseline", default=None, metavar="PATH",
                    help="加载此基线并输出 Δ 对比表")
    ap.add_argument("--split", default="unknown",
                    help="语料 split 标签（test/train），写入基线 meta（默认 unknown）")
    ap.add_argument("--source-dir", default="",
                    help="原始输出目录，写入基线 meta（可选，供溯源；默认取 --output-dir）")
    args = ap.parse_args(argv)

    if (args.save_baseline or args.compare_baseline) and not args.distribution:
        ap.error("--save-baseline / --compare-baseline 需同时传 --distribution")

    # 加载每类 rows（缓存，distribution 和 diagnose 共用）
    rows_cache: dict[str, list[dict]] = {}
    diags: dict[str, dict] = {}
    for cls, (target, ltmax) in PRESETS.items():
        csv_path = os.path.join(args.output_dir, f"result_{cls}.csv")
        if not os.path.isfile(csv_path):
            print(f"warn: 缺 {csv_path}，跳过 {cls}")
            continue
        rows = load_class_rows(csv_path)
        rows_cache[cls] = rows
        diags[cls] = diagnose_class(target, ltmax, rows)

    # 均值诊断（原有路径，不变）
    md = render_markdown(diags)
    print(md)
    if args.md:
        with open(args.md, "w") as fp:
            fp.write(md)
        print(f"诊断段已写入：{args.md}")

    # gap 分布支路（--distribution 触发）
    if args.distribution:
        if not rows_cache:
            print("warn: --distribution 无可用数据（所有 CSV 均缺失）")
        dists: dict[str, dict] = {}
        for cls, rows in rows_cache.items():
            target = PRESETS[cls][0]
            ltmax_binding = diags[cls].get("ltmax_binding", False)
            dists[cls] = compute_gap_distribution(rows, target, ltmax_binding)

        print(render_dist_markdown(dists))

        if args.compare_baseline:
            base_payload = load_baseline(args.compare_baseline)
            print(render_compare_markdown(dists, base_payload))

        if args.save_baseline:
            src = args.source_dir or args.output_dir
            save_baseline(args.save_baseline, dists,
                          split=args.split, source_dir=src)
            print(f"基线已写入：{args.save_baseline}")

    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_main(sys.argv[1:]))
