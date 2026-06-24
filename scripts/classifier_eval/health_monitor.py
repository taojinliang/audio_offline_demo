#!/usr/bin/env python3
"""health_monitor.py — 分类器线上健康监控

输入：
  - 一个或多个 telemetry.json（demo 用 --telemetry-json 生成），或
  - per-frame dump CSV 目录（classify_eval.py 产物，从中重算 telemetry）

输出：
  - 每文件 per-file 健康指标
  - 阈值告警（unknown% 过高 / flips_per_sec 过高 / 类别分布异常 / ...）
  - 跨文件聚合趋势

用法：
  # 离线评测目录批量检查
  python3 scripts/classifier_eval/health_monitor.py --dumps test_set/result/_classifier_dumps/

  # 单个 telemetry json
  python3 scripts/classifier_eval/health_monitor.py --telemetry /tmp/test_tel.json

  # 严格模式（任何告警退出码非零，可挂 CI）
  python3 scripts/classifier_eval/health_monitor.py --dumps DIR --strict
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

# ============ 阈值 ============
# 调整这些数值反映你的产品要求。超阈值即告警。
THRESHOLDS = {
    "unknown_pct_max": 30.0,         # Unknown 占比超过即可疑（冷启动未完成或持续静音）
    "flips_per_sec_max": 5.0,        # 帧级翻转率（产品上 > 2 已偏抖）
    "max_unknown_streak_max": 250,   # 连续 unknown 帧（>5s @ 20ms 帧长）
    "single_class_dominance_min": 50.0,  # 主导类占比下限（< 50% 说明分类摇摆）
    "bgm_energy_db_unrealistic_min": -200,  # 异常低值
    "bgm_energy_db_unrealistic_max": 10,    # 异常高值（接近 0 dBFS）
}

DECISION_NAMES = ["Unknown", "Speech", "Music", "Mixed", "SpeechWithBgm"]


def compute_telemetry_from_dump(csv_path: Path) -> dict:
    """从 per-frame CSV 重算 telemetry（与 C++ ClassifierStats 字段对齐）"""
    rows = list(csv.DictReader(csv_path.open()))
    if not rows:
        return {}

    n = len(rows)
    # 决策计数
    dec_counts = Counter(r["decision_name"] for r in rows)
    dec_counts_dict = {k: dec_counts.get(k, 0) for k in DECISION_NAMES}
    dec_pct = {k: 100.0 * v / n for k, v in dec_counts_dict.items()}

    # 翻转
    flips = sum(1 for a, b in zip(rows, rows[1:]) if a["decision_name"] != b["decision_name"])
    duration_ms = float(rows[-1]["time_ms"]) - float(rows[0]["time_ms"]) if n > 1 else 0
    flips_per_sec = flips * 1000.0 / duration_ms if duration_ms > 0 else 0.0

    # 概率均值
    mean_probs = {
        "speech": statistics.mean(float(r["speech_prob"]) for r in rows),
        "music":  statistics.mean(float(r["music_prob"]) for r in rows),
        "mixed":  statistics.mean(float(r.get("mixed_prob", 0)) for r in rows),
        "swb":    statistics.mean(float(r.get("speech_with_bgm_prob", 0)) for r in rows),
    }

    # bgm_energy_db（P14 新增列，旧 dump 可能没有）
    bgm_vals = [float(r["bgm_energy_db"]) for r in rows if "bgm_energy_db" in r]
    bgm_stats = {}
    if bgm_vals:
        bgm_stats = {
            "mean": statistics.mean(bgm_vals),
            "min":  min(bgm_vals),
            "max":  max(bgm_vals),
        }

    # Unknown streak
    max_unk = cur_unk = 0
    for r in rows:
        if r["decision_name"] == "Unknown":
            cur_unk += 1
            max_unk = max(max_unk, cur_unk)
        else:
            cur_unk = 0

    return {
        "input": str(csv_path),
        "total_frames": n,
        "total_duration_ms": duration_ms,
        "decision_counts": dec_counts_dict,
        "decision_pct": dec_pct,
        "flip_count": flips,
        "flips_per_sec": flips_per_sec,
        "max_unknown_streak": max_unk,
        "mean_probs": mean_probs,
        "bgm_energy_db": bgm_stats,
    }


def check_health(tel: dict) -> list[tuple[str, str]]:
    """对一份 telemetry 做阈值检查，返回 [(level, msg)] 列表。
    level ∈ {WARN, FAIL}
    """
    alerts = []
    dp = tel.get("decision_pct", {})

    # Unknown 占比
    unk = dp.get("Unknown", 0)
    if unk > THRESHOLDS["unknown_pct_max"]:
        alerts.append(("WARN", f"Unknown={unk:.1f}% > {THRESHOLDS['unknown_pct_max']}% (冷启动未完成或持续静音)"))

    # 翻转率
    fps = tel.get("flips_per_sec", 0)
    if fps > THRESHOLDS["flips_per_sec_max"]:
        alerts.append(("WARN", f"flips_per_sec={fps:.2f} > {THRESHOLDS['flips_per_sec_max']} (帧级抖动)"))

    # Unknown streak
    streak = tel.get("max_unknown_streak", 0)
    if streak > THRESHOLDS["max_unknown_streak_max"]:
        alerts.append(("WARN", f"max_unknown_streak={streak} frames > {THRESHOLDS['max_unknown_streak_max']} (持续 Unknown)"))

    # 主导类占比
    non_unk = {k: v for k, v in dp.items() if k != "Unknown"}
    if non_unk:
        top_pct = max(non_unk.values())
        if top_pct < THRESHOLDS["single_class_dominance_min"]:
            top_name = max(non_unk.items(), key=lambda kv: kv[1])[0]
            alerts.append(("WARN", f"主导类 {top_name}={top_pct:.1f}% < {THRESHOLDS['single_class_dominance_min']}% (类别摇摆)"))

    # bgm_energy_db 极值
    bgm = tel.get("bgm_energy_db", {})
    if bgm:
        bmin, bmax = bgm.get("min", 0), bgm.get("max", 0)
        if bmin < THRESHOLDS["bgm_energy_db_unrealistic_min"]:
            alerts.append(("WARN", f"bgm_energy_db_min={bmin:.1f} < {THRESHOLDS['bgm_energy_db_unrealistic_min']} (异常低)"))
        if bmax > THRESHOLDS["bgm_energy_db_unrealistic_max"]:
            alerts.append(("FAIL", f"bgm_energy_db_max={bmax:.1f} > {THRESHOLDS['bgm_energy_db_unrealistic_max']} (异常高，可能溢出)"))

    return alerts


def print_per_file(tel: dict, alerts: list, verbose: bool = False) -> None:
    name = Path(tel["input"]).name
    dp = tel["decision_pct"]
    status = "OK"
    if any(lv == "FAIL" for lv, _ in alerts): status = "FAIL"
    elif alerts: status = "WARN"
    line = (f"  [{status:>4}] {name[:50]:<50} "
            f"Unk={dp.get('Unknown',0):>4.0f}% "
            f"Sp={dp.get('Speech',0):>4.0f}% "
            f"Mu={dp.get('Music',0):>4.0f}% "
            f"Mx={dp.get('Mixed',0):>4.0f}% "
            f"SwB={dp.get('SpeechWithBgm',0):>4.0f}% "
            f"flp/s={tel['flips_per_sec']:>5.2f}")
    print(line)
    if verbose or alerts:
        for lv, msg in alerts:
            print(f"         [{lv}] {msg}")


def aggregate_summary(all_tel: list[dict]) -> None:
    """跨文件聚合：分布、p50/p99 等"""
    if not all_tel: return
    n = len(all_tel)
    print(f"\n==== 聚合统计 ({n} 个文件) ====")

    # 各指标分布
    metrics = {
        "unknown_pct":        [t["decision_pct"].get("Unknown", 0) for t in all_tel],
        "flips_per_sec":      [t["flips_per_sec"] for t in all_tel],
        "max_unknown_streak": [t["max_unknown_streak"] for t in all_tel],
    }
    print(f"{'metric':<22} {'min':>8} {'p50':>8} {'p90':>8} {'p99':>8} {'max':>8} {'mean':>8}")
    for k, vals in metrics.items():
        sv = sorted(vals)
        p50 = sv[n//2]; p90 = sv[min(n-1, n*9//10)]; p99 = sv[min(n-1, n*99//100)]
        print(f"{k:<22} {min(vals):>8.2f} {p50:>8.2f} {p90:>8.2f} {p99:>8.2f} {max(vals):>8.2f} {statistics.mean(vals):>8.2f}")

    # 主导类分布
    print(f"\n  主导类分布（哪类被识别为主导次数最多）:")
    dom = Counter()
    for t in all_tel:
        dp = t["decision_pct"]
        non_unk = {k: v for k, v in dp.items() if k != "Unknown"}
        if not non_unk: continue
        top = max(non_unk.items(), key=lambda kv: kv[1])[0]
        dom[top] += 1
    for k, v in dom.most_common():
        print(f'    {k:>15}: {v:>4} ({100*v/n:.1f}%)')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dumps", type=Path, help="per-frame CSV 目录")
    ap.add_argument("--telemetry", type=Path, action="append", default=[],
                    help="单个 telemetry.json (可重复)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--strict", action="store_true", help="有任何 FAIL 即退出码非零")
    ap.add_argument("--filter", default=None, help="文件名过滤（substring）")
    args = ap.parse_args()

    all_tel = []
    if args.dumps:
        for csv_path in sorted(args.dumps.glob("*.csv")):
            if args.filter and args.filter not in csv_path.name: continue
            tel = compute_telemetry_from_dump(csv_path)
            if tel: all_tel.append(tel)
    for tj in args.telemetry:
        all_tel.append(json.loads(tj.read_text()))

    if not all_tel:
        print("no input. use --dumps DIR or --telemetry FILE", file=sys.stderr)
        return 2

    print(f"==== per-file 健康检查 ({len(all_tel)} 个) ====")
    n_warn = n_fail = 0
    for tel in all_tel:
        alerts = check_health(tel)
        if any(a[0] == "FAIL" for a in alerts): n_fail += 1
        elif alerts: n_warn += 1
        if args.verbose or alerts:
            print_per_file(tel, alerts, args.verbose)

    print(f"\n  总计: {len(all_tel)} 文件 → OK={len(all_tel)-n_warn-n_fail}, WARN={n_warn}, FAIL={n_fail}")

    aggregate_summary(all_tel)

    return 1 if (args.strict and n_fail > 0) else 0


if __name__ == "__main__":
    sys.exit(main())
