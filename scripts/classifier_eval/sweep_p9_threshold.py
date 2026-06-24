#!/usr/bin/env python3
"""sweep_p9_threshold.py — 扫描 C++ MakeAggregatedDecision P9 阈值对分类指标的影响

不需要重新编译 C++：复用已有帧级 CSV（decision_name 列），在 Python 里
重放 C++ 滑动窗口 + P9 回退逻辑，扫不同 bgm_pct 阈值，输出各阈值的
speech recall / F1 等核心指标，辅助决策应将 C++ 阈值调到多少。

用法：
  python3 scripts/classifier_eval/sweep_p9_threshold.py
  python3 scripts/classifier_eval/sweep_p9_threshold.py --thresholds 5,10,12,15,20,25,30,35
  python3 scripts/classifier_eval/sweep_p9_threshold.py --window-ms 400 --mode test
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DECISION_NAMES  = ["Unknown", "Speech", "Music", "Mixed", "SpeechWithBgm"]
LABEL_NAMES     = ["speech", "speech_with_bgm", "music", "mixed"]
LABEL_TO_DECISION = {
    "speech":          "Speech",
    "speech_with_bgm": "SpeechWithBgm",
    "music":           "Music",
    "mixed":           "Mixed",
}

# ── C++ MakeAggregatedDecision 的 Python 重放 ──────────────────────────────

def simulate_aggregated_decisions(
    frame_decisions: list[str],
    window_frames: int,
    speech_dom_pct: float = 0.30,   # C++ 里的 dom_pct >= 0.30f
    bgm_pct: float = 0.12,          # 待扫描的 P9 阈值
) -> list[str]:
    """逐帧模拟 C++ MakeAggregatedDecision，返回与 second_decision_name 等价的序列。

    - 冷启动（窗口未满）：沿用上次输出（初始为 Unknown）
    - 主导类（帧数最多）占比 < speech_dom_pct 时：保留上次输出
    - P9：Speech 主导且 BGM 合计 >= bgm_pct 时回退到 SpeechWithBgm / Mixed
    """
    last: str = "Unknown"
    result: list[str] = []

    for i, _ in enumerate(frame_decisions):
        window = frame_decisions[max(0, i - window_frames + 1): i + 1]

        # 冷启动
        if len(window) < window_frames:
            result.append(last)
            continue

        counts: dict[str, int] = Counter(window)
        total = len(window)

        # 找帧数最多的类
        best = max(DECISION_NAMES, key=lambda n: counts.get(n, 0))
        dom_pct = counts.get(best, 0) / total

        # P9 回退
        bgm_total = (counts.get("Mixed", 0) + counts.get("SpeechWithBgm", 0)) / total
        if dom_pct >= speech_dom_pct and best == "Speech" and bgm_total >= bgm_pct:
            fallback = ("SpeechWithBgm"
                        if counts.get("SpeechWithBgm", 0) >= counts.get("Mixed", 0)
                        else "Mixed")
            last = fallback
            result.append(last)
            continue

        # 主导占比达标才更新
        if dom_pct >= speech_dom_pct:
            last = best
        result.append(last)

    return result


# ── 文件级主导类（P3b，沿用 classify_eval.py 的规则）─────────────────────

def dominant_from_second_decisions(second_decisions: list[str]) -> str:
    counts = Counter(second_decisions)
    total  = len(second_decisions) or 1
    pct    = {n: 100.0 * counts.get(n, 0) / total for n in DECISION_NAMES}

    non_unk = {n: counts.get(n, 0) for n in DECISION_NAMES if n != "Unknown"}
    dom_nu  = max(non_unk, key=non_unk.get) if any(non_unk.values()) else None
    pct_unk = pct["Unknown"]
    pct_dnu = pct.get(dom_nu, 0.0) if dom_nu else 0.0

    if pct_unk >= 60.0:
        return "Unknown"
    if pct_dnu >= 35.0 and dom_nu:
        if dom_nu == "Speech":
            bgm = pct.get("Mixed", 0) + pct.get("SpeechWithBgm", 0)
            if bgm >= 25.0:
                return "SpeechWithBgm" if pct.get("SpeechWithBgm", 0) >= pct.get("Mixed", 0) else "Mixed"
        return dom_nu
    return "Unknown"


# ── CSV 加载 ──────────────────────────────────────────────────────────────

def load_labels(labels_csv: Path) -> list[dict]:
    with labels_csv.open() as f:
        return list(csv.DictReader(f))


def load_frame_decisions(dump_csv: Path) -> tuple[list[str], float]:
    """返回 (frame_decisions, frame_interval_ms)。"""
    rows: list[dict] = []
    with dump_csv.open() as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return [], 10.0
    decisions = [r["decision_name"] for r in rows]
    # 从相邻帧推断帧间隔
    if len(rows) >= 2:
        interval = float(rows[1]["time_ms"]) - float(rows[0]["time_ms"])
    else:
        interval = 10.0
    return decisions, interval


def load_test_set_subdirs(test_dir: Path) -> list[dict]:
    import os
    rows = []
    for cls in LABEL_NAMES:
        sub = test_dir / cls
        if not sub.is_dir():
            continue
        for root, _, files in os.walk(sub, followlinks=True):
            for f in sorted(files):
                if f.endswith(".wav"):
                    wav = Path(root) / f
                    rows.append({
                        "file": str(wav.relative_to(test_dir.parent.parent)),
                        "label": cls,
                        "duration_s": 30.0,
                        "source": "test",
                    })
    return rows


# ── 指标计算 ──────────────────────────────────────────────────────────────

def compute_metrics(per_file: list[dict]) -> dict:
    confusion = {lbl: {n: 0 for n in DECISION_NAMES} for lbl in LABEL_NAMES}
    for rec in per_file:
        lbl = rec["label"]
        if lbl in confusion:
            confusion[lbl][rec["dominant"]] += 1

    class_metrics: dict[str, dict] = {}
    for lbl in LABEL_NAMES:
        expected = LABEL_TO_DECISION[lbl]
        tp = confusion[lbl][expected]
        fn = sum(c for d, c in confusion[lbl].items() if d != expected)
        fp = sum(confusion[o][expected] for o in LABEL_NAMES if o != lbl)
        p  = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        r  = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * p * r / (p + r) if (p + r) > 0 else 0.0
        class_metrics[lbl] = {"precision": p, "recall": r, "f1": f1,
                               "tp": tp, "fp": fp, "fn": fn,
                               "support": tp + fn}

    n       = len(per_file)
    correct = sum(1 for r in per_file
                  if LABEL_TO_DECISION.get(r["label"]) == r["dominant"])
    total_s = sum(m["support"] for m in class_metrics.values())
    return {
        "accuracy":    correct / n if n > 0 else 0.0,
        "macro_f1":    sum(m["f1"] for m in class_metrics.values()) / len(class_metrics),
        "weighted_f1": (sum(m["f1"] * m["support"] for m in class_metrics.values()) / total_s
                        if total_s > 0 else 0.0),
        "per_class":   class_metrics,
    }


# ── 主流程 ────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-set", type=Path, default=PROJECT_ROOT / "test_set")
    ap.add_argument("--csv-dir",  type=Path, default=None,
                    help="帧级 CSV 目录（默认 <test-set>/result/_classifier_dumps）")
    ap.add_argument("--mode", choices=["train", "test"], default="train")
    ap.add_argument("--window-ms", type=int, default=200,
                    help="聚合窗口大小（ms），需与生成 CSV 时一致，默认 200")
    ap.add_argument("--thresholds", default="5,8,10,12,15,18,20,25,30,35,40",
                    help="逗号分隔的 bgm_pct 阈值列表，单位 pct，默认覆盖 5-40")
    ap.add_argument("--speech-dom-pct", type=float, default=30.0,
                    help="C++ Speech 主导占比门限 pct，默认 30")
    args = ap.parse_args()

    test_set   = args.test_set.resolve()
    result_dir = test_set / "result"
    csv_dir    = (args.csv_dir or result_dir / "_classifier_dumps").resolve()
    thresholds = [float(x) for x in args.thresholds.split(",")]

    # 加载样本列表
    if args.mode == "train":
        labels_csv = result_dir / "train_labels.csv"
        if not labels_csv.is_file():
            print(f"error: {labels_csv} not found", file=sys.stderr)
            return 2
        labels = load_labels(labels_csv)
    else:
        labels = load_test_set_subdirs(test_set / "test_data" / "test")
        if not labels:
            print("error: no test data found", file=sys.stderr)
            return 2

    # 加载所有帧级 CSV（只读一次）
    file_data: list[dict] = []
    skipped = 0
    for row in labels:
        if row["label"] not in LABEL_NAMES:
            continue
        rel      = row["file"]
        dump_csv = csv_dir / (rel.replace("/", "__") + ".csv")
        if not dump_csv.is_file():
            skipped += 1
            continue
        decisions, interval_ms = load_frame_decisions(dump_csv)
        if not decisions:
            skipped += 1
            continue
        file_data.append({
            "label":       row["label"],
            "decisions":   decisions,
            "interval_ms": interval_ms,
        })

    if not file_data:
        print(f"error: no dump CSVs found in {csv_dir}", file=sys.stderr)
        print("  请先运行 classify_eval.py 生成帧级 CSV（不加 --no-rerun）", file=sys.stderr)
        return 2

    print(f"[sweep] mode={args.mode}  files={len(file_data)}  skipped={skipped}"
          f"  window={args.window_ms}ms  speech_dom>={args.speech_dom_pct:.0f}%",
          file=sys.stderr)
    print(f"[sweep] csv_dir={csv_dir}", file=sys.stderr)
    print(file=sys.stderr)

    # 表头
    hdr = (f"{'bgm_th%':>8}  {'acc':>6}  {'macF1':>6}  {'wF1':>6}"
           f"  {'sp-P':>6} {'sp-R':>6} {'sp-F1':>6}"
           f"  {'swb-F1':>7}  {'mu-F1':>6}  {'mx-F1':>6}")
    print(hdr)
    print("─" * len(hdr))

    best_sp_f1 = -1.0
    best_thresh = -1.0

    for bgm_pct in thresholds:
        window_frames = max(1, round(args.window_ms / 10))  # 帧间隔约 10ms

        per_file: list[dict] = []
        for fd in file_data:
            # 用实际帧间隔计算窗口帧数（防御 demo 帧率不是 100Hz）
            wf = max(1, round(args.window_ms / fd["interval_ms"]))
            second = simulate_aggregated_decisions(
                fd["decisions"], wf,
                speech_dom_pct=args.speech_dom_pct / 100.0,
                bgm_pct=bgm_pct / 100.0,
            )
            dom = dominant_from_second_decisions(second)
            per_file.append({"label": fd["label"], "dominant": dom})

        m  = compute_metrics(per_file)
        cm = m["per_class"]
        sp = cm["speech"]

        row = (f"{bgm_pct:>7.0f}%  {m['accuracy']:6.3f}  {m['macro_f1']:6.3f}  {m['weighted_f1']:6.3f}"
               f"  {sp['precision']:6.3f} {sp['recall']:6.3f} {sp['f1']:6.3f}"
               f"  {cm['speech_with_bgm']['f1']:7.3f}  {cm['music']['f1']:6.3f}  {cm['mixed']['f1']:6.3f}")

        # 标注当前 C++ 默认值
        marker = "  ← C++ 当前" if abs(bgm_pct - 25.0) < 0.1 else ""
        print(row + marker)

        if sp["f1"] > best_sp_f1:
            best_sp_f1  = sp["f1"]
            best_thresh = bgm_pct

    print("─" * len(hdr))
    print(f"\n建议 C++ P9 阈值：{best_thresh:.0f}%  (speech F1 最优 = {best_sp_f1:.3f})")
    print("若选定阈值，在分类器源码中更新对应判定常量：")
    val = int(best_thresh)
    print(f"  (counts[kMixedIdx] + counts[kSpeechWithBgmIdx]) * 100 >= {val} * total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
