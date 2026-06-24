#!/usr/bin/env python3
"""classify_eval.py — 媒体内容分类器评测脚本

吃 test_set/result/train_labels.csv / test_labels.csv + 每个 wav 跑 demo 得到的 classifier CSV，输出：
  - 每文件统计（决策直方图、主导类、flips、平均概率）
  - 文件级混淆矩阵
  - 每类 Precision / Recall / F1
  - 整体 accuracy / macro F1 / weighted F1
  - JSON 报告（可用 diff_reports.py 做 PR 对比）

用法：
  python3 scripts/classify_eval.py                        # 默认 <project>/test_set, 自动跑 demo
  python3 scripts/classify_eval.py --no-rerun             # 复用已有 CSV
  python3 scripts/classify_eval.py --verbose              # 每文件详情
  python3 scripts/classify_eval.py --test-set path/to/set ...
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

# 标签字符串 (lowercase) → demo CSV decision_name (CamelCase) 对照
LABEL_TO_DECISION = {
    "speech": "Speech",
    "speech_with_bgm": "SpeechWithBgm",  # P13
    "music": "Music",
    "mixed": "Mixed",
    "unknown": "Unknown",
}
DECISION_NAMES = ["Unknown", "Speech", "Music", "Mixed", "SpeechWithBgm"]
# 训练集 / 测试集统一 4 类
LABEL_NAMES_TRAIN = ["speech", "speech_with_bgm", "music", "mixed"]
LABEL_NAMES_TEST = ["speech", "speech_with_bgm", "music", "mixed"]
# 是否同时单独报告 unknown-labeled 文件的预测分布（仅 train 模式）
REPORT_UNKNOWN_DIST = True
RESULT_DIRNAME = "result"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# 模式相关常量（全局变量，main 里根据 --mode 设定）
LABEL_NAMES = LABEL_NAMES_TRAIN  # 默认 train


def load_labels(labels_csv: Path) -> list[dict]:
    rows = []
    with labels_csv.open() as f:
        for row in csv.DictReader(f):
            rows.append(row)
    return rows


def load_test_set_subdirs(test_dir: Path) -> list[dict]:
    """测试集模式：walk test_data/test/{speech,speech_with_bgm,music,mixed}/，按子目录名取 label。
    返回与 train_labels.csv / test_labels.csv 兼容的 row dict 列表。
    """
    rows = []
    if not test_dir.is_dir():
        return rows
    import os as _os
    for cls in LABEL_NAMES_TEST:
        sub = test_dir / cls
        if not sub.is_dir(): continue
        # os.walk followlinks=True 才能进 MIR/ 这种 symlink dir
        wavs = []
        for root, _, files in _os.walk(sub, followlinks=True):
            for f in files:
                if f.endswith('.wav'):
                    wavs.append(Path(root) / f)
        for wav in sorted(wavs):
            # 路径相对 test_set/（与 labels.csv 字段约定一致，但这里 test 不写 csv）
            rows.append({
                "file": str(wav.relative_to(test_dir.parent.parent)),  # 相对 test_set/
                "label": cls,
                "duration_s": 30.0,  # 占位，eval 不强依赖
                "source": "dataset",
                "notes": f"test set {cls}",
            })
    return rows


def run_demo_dump(demo: Path, wav: Path, csv_out: Path,
                  second_level_window_ms: int = 200) -> bool:
    """跑一遍 demo 把分类器输出 dump 到 csv_out。/tmp 下放弃的 v1/v2 wav。
    返回 True 表示成功；遇到 timeout / 错误返回 False 并跳过（坏 wav header 等 corner case）。
    """
    csv_out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(demo), str(wav),
        "/tmp/_classify_eval_v1.wav", "/tmp/_classify_eval_v2.wav",
        "--dump-classifier-csv", str(csv_out),
        "--second-level-window-ms", str(second_level_window_ms),
    ]
    env_quiet = {"AUDIO_DEMO_QUIET": "1"}
    import os as _os
    env = {**_os.environ, **env_quiet}
    try:
        # 30s timeout：30s wav 在 200x RT 下 ~150ms 完成；
        # 30s 足够吸收 OS 调度抖动，又能快速跳过坏 header 死循环。
        result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
    except subprocess.TimeoutExpired:
        print(f"  ⚠ timeout (>30s), skip: {wav}", file=sys.stderr)
        if csv_out.exists():
            csv_out.unlink()
        return False
    if result.returncode != 0:
        print(f"  ⚠ demo error (exit={result.returncode}), skip: {wav}\n    {result.stderr[:200]}",
              file=sys.stderr)
        if csv_out.exists():
            csv_out.unlink()
        return False
    return True


def parse_dump_csv(path: Path) -> list[dict]:
    """逐行解析 demo 输出的分类器 CSV。"""
    rows = []
    with path.open() as f:
        for row in csv.DictReader(f):
            rows.append({
                "frame_index": int(row["frame_index"]),
                "time_ms": float(row["time_ms"]),
                "decision": int(row["decision"]),
                "decision_name": row["decision_name"],
                # 聚合级决策（second_level_window_ms 窗口内多数投票）
                "second_decision_name": row.get("second_decision_name", row["decision_name"]),
                "second_confidence": float(row.get("second_confidence", 0.0)),
                "speech_prob": float(row["speech_prob"]),
                "music_prob": float(row["music_prob"]),
                # mixed_prob / unknown_prob 在 P4 加入；老 dump 没有，缺省 0
                "mixed_prob": float(row.get("mixed_prob", 0)),
                "unknown_prob": float(row.get("unknown_prob", 0)),
                # speech_with_bgm_prob 在 P13 加入；老 dump 没有，缺省 0
                "speech_with_bgm_prob": float(row.get("speech_with_bgm_prob", 0)),
                "energy": float(row["energy"]),
            })
    return rows


def compute_file_metrics(rows: list[dict], duration_s: float,
                         use_second_decision: bool = False) -> dict:
    """从 dump 帧序列算 per-file 指标。
    use_second_decision=True 时使用聚合级决策列（second_decision_name）评测，
    对应压缩器实际消费的输入；False 使用帧级 decision_name（默认，向后兼容）。
    """
    dec_col = "second_decision_name" if use_second_decision else "decision_name"

    if not rows:
        return {
            "frames": 0,
            "decision_counts": {n: 0 for n in DECISION_NAMES},
            "decision_pct": {n: 0.0 for n in DECISION_NAMES},
            "dominant": "Unknown",
            "dominant_non_unknown": None,
            "flips": 0,
            "flips_per_sec": 0.0,
            "mean_speech_prob": 0.0,
            "mean_music_prob": 0.0,
            "mean_mixed_prob": 0.0,
            "mean_unknown_prob": 0.0,
            "mean_speech_with_bgm_prob": 0.0,
            "dominant_pct": 0.0,
        }

    counts = Counter(r[dec_col] for r in rows)
    decision_counts = {n: counts.get(n, 0) for n in DECISION_NAMES}
    total = sum(decision_counts.values())
    decision_pct = {n: 100.0 * c / total for n, c in decision_counts.items()}

    # 改1: 平均概率提前计算，供主导类判定使用
    mean_speech          = sum(r["speech_prob"]          for r in rows) / total
    mean_music           = sum(r["music_prob"]           for r in rows) / total
    mean_mixed           = sum(r["mixed_prob"]           for r in rows) / total
    mean_unknown         = sum(r["unknown_prob"]         for r in rows) / total
    mean_speech_with_bgm = sum(r["speech_with_bgm_prob"] for r in rows) / total

    # 主导类判定（P3b 改进版）：
    #   段1: Unknown 帧占比 ≥ 60% → Unknown
    #        改3: music 保护——低能量纯音乐会产生大量 Unknown 帧，但若 mean_music_prob >
    #             mean_unknown_prob 说明 LR 仍判倾向于 Music，不应归 Unknown
    #   段2: 改1: 用平均概率 argmax 替代帧级投票（去掉原 35% 门限，概率始终有赢家）
    #        P9/P13: Speech 帧占优但 BGM 类合计 ≥ 15% 时保守降级
    #
    # 历史：P5 曾尝试 mp/up 门控，被实测数据否定（真 Mixed 与假 Mixed 的概率范围严重重叠）
    non_unk_probs = {
        "Speech":        mean_speech,
        "SpeechWithBgm": mean_speech_with_bgm,
        "Music":         mean_music,
        "Mixed":         mean_mixed,
    }
    dominant_non_unknown = max(non_unk_probs, key=non_unk_probs.get)
    pct_unknown = decision_pct["Unknown"]

    if pct_unknown >= 60.0:
        # 改3: 低能量纯音乐 Unknown% 可能超 60%，但 LR 概率仍倾向于 Music
        if dominant_non_unknown == "Music" and mean_music > mean_unknown:
            dominant = "Music"
        else:
            dominant = "Unknown"
    else:
        # 段2: 概率 argmax 直接给出主导类
        if dominant_non_unknown == "Speech":
            # P9/P13: Speech 帧占优但有明显 BGM 痕迹时保守降级
            # 阈值 25%：数据扫描显示 25% 是局部最优，高于此开始误放真实 speech_with_bgm
            bgm_total = decision_pct.get("Mixed", 0) + decision_pct.get("SpeechWithBgm", 0)
            if bgm_total >= 25.0:
                dominant = "SpeechWithBgm" if mean_speech_with_bgm >= mean_mixed else "Mixed"
            else:
                dominant = "Speech"
        else:
            dominant = dominant_non_unknown

    # 决策翻转：相邻帧决策列不同的次数（衡量稳定性，窗口越大翻转应越少）
    flips = sum(1 for a, b in zip(rows, rows[1:]) if a[dec_col] != b[dec_col])
    flips_per_sec = flips / duration_s if duration_s > 0 else 0.0

    return {
        "frames": total,
        "decision_counts": decision_counts,
        "decision_pct": decision_pct,
        "dominant": dominant,
        "dominant_non_unknown": dominant_non_unknown,
        "dominant_pct": decision_pct.get(dominant, 0.0),
        "flips": flips,
        "flips_per_sec": flips_per_sec,
        "mean_speech_prob": mean_speech,
        "mean_music_prob": mean_music,
        "mean_mixed_prob": mean_mixed,
        "mean_unknown_prob": mean_unknown,
        "mean_speech_with_bgm_prob": mean_speech_with_bgm,
    }


def build_confusion(per_file: list[dict]) -> dict:
    """文件级混淆矩阵：以 label 为行、dominant 为列。"""
    confusion = {lbl: {n: 0 for n in DECISION_NAMES} for lbl in LABEL_NAMES}
    for rec in per_file:
        lbl = rec["label"]
        if lbl not in confusion:
            continue
        confusion[lbl][rec["metrics"]["dominant"]] += 1
    return confusion


def compute_class_metrics(confusion: dict) -> dict:
    """每类 P / R / F1 / support（按 label↔decision 一对一映射）。"""
    out = {}
    for lbl in LABEL_NAMES:
        expected = LABEL_TO_DECISION[lbl]
        tp = confusion[lbl][expected]
        # FN: 本类样本被判到其它类
        fn = sum(c for d, c in confusion[lbl].items() if d != expected)
        # FP: 其它类样本被判到本类
        fp = sum(confusion[other][expected] for other in LABEL_NAMES if other != lbl)
        support = tp + fn
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        out[lbl] = {
            "precision": precision, "recall": recall, "f1": f1,
            "tp": tp, "fp": fp, "fn": fn, "support": support,
        }
    return out


def compute_overall(per_file: list[dict], class_metrics: dict) -> dict:
    n = len(per_file)
    correct = sum(1 for r in per_file
                  if LABEL_TO_DECISION.get(r["label"]) == r["metrics"]["dominant"])
    accuracy = correct / n if n > 0 else 0.0
    # macro F1：所有类等权（无视样本数）
    macro_f1 = sum(m["f1"] for m in class_metrics.values()) / len(class_metrics)
    # weighted F1：按 support 加权
    total_support = sum(m["support"] for m in class_metrics.values())
    weighted_f1 = (sum(m["f1"] * m["support"] for m in class_metrics.values()) / total_support
                   if total_support > 0 else 0.0)
    return {
        "n_files": n,
        "n_correct": correct,
        "accuracy": accuracy,
        "macro_f1": macro_f1,
        "weighted_f1": weighted_f1,
    }


def compute_confidence_stratified(main_files: list[dict]) -> dict:
    """置信度分层准确率：按 dominant_pct 分三档，各档准确率。"""
    tiers = [
        ("low_35_50",  35.0,  50.0, "35-50%"),
        ("mid_50_70",  50.0,  70.0, "50-70%"),
        ("high_ge_70", 70.0, 100.1, ">=70% "),
    ]
    result = {}
    for key, lo, hi, label in tiers:
        bucket = [r for r in main_files
                  if lo <= r["metrics"].get("dominant_pct", 0.0) < hi]
        if not bucket:
            result[key] = {"label": label, "n": 0, "accuracy": None}
            continue
        correct = sum(1 for r in bucket
                      if LABEL_TO_DECISION.get(r["label"]) == r["metrics"]["dominant"])
        result[key] = {"label": label, "n": len(bucket), "accuracy": correct / len(bucket)}
    return result


def compute_binary_subtask(main_files: list[dict]) -> dict:
    """二元子任务指标：语音检测 F1、BGM 检测 F1。"""
    SPEECH_LABELS    = {"speech", "speech_with_bgm"}
    SPEECH_DECISIONS = {"Speech", "SpeechWithBgm"}
    BGM_LABELS       = {"speech_with_bgm", "mixed"}
    BGM_DECISIONS    = {"SpeechWithBgm", "Mixed"}

    def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
        p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f = 2 * p * r / (p + r) if (p + r) > 0 else 0.0
        return p, r, f

    sp_tp = sum(1 for r in main_files
                if r["label"] in SPEECH_LABELS and r["metrics"]["dominant"] in SPEECH_DECISIONS)
    sp_fp = sum(1 for r in main_files
                if r["label"] not in SPEECH_LABELS and r["metrics"]["dominant"] in SPEECH_DECISIONS)
    sp_fn = sum(1 for r in main_files
                if r["label"] in SPEECH_LABELS and r["metrics"]["dominant"] not in SPEECH_DECISIONS)
    sp_p, sp_r, sp_f1 = prf(sp_tp, sp_fp, sp_fn)

    bgm_tp = sum(1 for r in main_files
                 if r["label"] in BGM_LABELS and r["metrics"]["dominant"] in BGM_DECISIONS)
    bgm_fp = sum(1 for r in main_files
                 if r["label"] not in BGM_LABELS and r["metrics"]["dominant"] in BGM_DECISIONS)
    bgm_fn = sum(1 for r in main_files
                 if r["label"] in BGM_LABELS and r["metrics"]["dominant"] not in BGM_DECISIONS)
    bgm_p, bgm_r, bgm_f1 = prf(bgm_tp, bgm_fp, bgm_fn)

    return {
        "speech_detection": {"precision": sp_p, "recall": sp_r, "f1": sp_f1,
                              "tp": sp_tp, "fp": sp_fp, "fn": sp_fn},
        "bgm_detection":    {"precision": bgm_p, "recall": bgm_r, "f1": bgm_f1,
                              "tp": bgm_tp, "fp": bgm_fp, "fn": bgm_fn},
    }


def compute_auc_per_class(main_files: list[dict]) -> dict | None:
    """Per-class OvR AUC；需要 scikit-learn，缺失时返回 None。"""
    try:
        from sklearn.metrics import roc_auc_score
    except ImportError:
        return None
    LABEL_TO_PROB_KEY = {
        "speech":          "mean_speech_prob",
        "speech_with_bgm": "mean_speech_with_bgm_prob",
        "music":           "mean_music_prob",
        "mixed":           "mean_mixed_prob",
    }
    result = {}
    for lbl in LABEL_NAMES:
        prob_key = LABEL_TO_PROB_KEY.get(lbl)
        y_true  = [1 if r["label"] == lbl else 0 for r in main_files]
        y_score = [r["metrics"].get(prob_key, 0.0) for r in main_files]
        if sum(y_true) in (0, len(y_true)):
            result[lbl] = None
            continue
        try:
            result[lbl] = float(roc_auc_score(y_true, y_score))
        except Exception:
            result[lbl] = None
    return result


def print_terminal_report(report: dict, verbose: bool) -> None:
    print()
    print("==== per-class metrics ====")
    print(f"{'class':>10} {'P':>6} {'R':>6} {'F1':>6} {'TP':>3} {'FP':>3} {'FN':>3} {'sup':>4}")
    for lbl in LABEL_NAMES:
        m = report["per_class_metrics"][lbl]
        print(f"{lbl:>10} {m['precision']:6.2f} {m['recall']:6.2f} {m['f1']:6.2f}"
              f" {m['tp']:>3} {m['fp']:>3} {m['fn']:>3} {m['support']:>4}")

    print()
    print("==== confusion matrix (rows=label, cols=predicted) ====")
    head = f"{'label\\pred':>12}"
    for n in DECISION_NAMES:
        head += f" {n:>8}"
    print(head)
    for lbl in LABEL_NAMES:
        line = f"{lbl:>12}"
        for n in DECISION_NAMES:
            line += f" {report['confusion_matrix'][lbl][n]:>8}"
        print(line)

    print()
    print("==== overall ====")
    o = report["overall"]
    print(f"  accuracy:    {o['accuracy']:.3f}  ({o['n_correct']}/{o['n_files']})")
    print(f"  macro F1:    {o['macro_f1']:.3f}")
    print(f"  weighted F1: {o['weighted_f1']:.3f}")

    # P6: 报告 unknown-labeled 文件的预测分布
    if "unknown_label_distribution" in o:
        u = o["unknown_label_distribution"]
        print()
        print(f"==== Unknown-labeled 文件分布观测 ({u['total']} 个，不算 F1) ====")
        for pred, n in sorted(u["predicted"].items(), key=lambda x: -x[1]):
            print(f"  → {pred:<8} {n:>4} ({n/u['total']*100:.1f}%)")

    print()
    print("==== confidence-stratified accuracy ====")
    cs = report.get("confidence_stratified", {})
    for key in ["low_35_50", "mid_50_70", "high_ge_70"]:
        tier = cs.get(key, {})
        lbl = tier.get("label", key)
        n = tier.get("n", 0)
        acc = tier.get("accuracy")
        acc_str = f"{acc:.3f}" if acc is not None else "N/A "
        bar = ""
        if acc is not None:
            filled = round(acc * 20)
            bar = " [" + "█" * filled + "░" * (20 - filled) + "]"
        print(f"  {lbl}  n={n:>4}  acc={acc_str}{bar}")

    print()
    print("==== binary sub-task metrics ====")
    bt = report.get("binary_subtask", {})
    if bt:
        sd = bt["speech_detection"]
        bg = bt["bgm_detection"]
        print(f"  {'task':<20} {'P':>6} {'R':>6} {'F1':>6}  tp  fp  fn")
        print(f"  {'speech detection':<20} {sd['precision']:6.3f} {sd['recall']:6.3f} {sd['f1']:6.3f}"
              f"  {sd['tp']:>3} {sd['fp']:>3} {sd['fn']:>3}")
        print(f"  {'BGM detection':<20} {bg['precision']:6.3f} {bg['recall']:6.3f} {bg['f1']:6.3f}"
              f"  {bg['tp']:>3} {bg['fp']:>3} {bg['fn']:>3}")

    auc = report.get("auc_per_class")
    if auc:
        print()
        print("==== per-class AUC (OvR) ====")
        for lbl in LABEL_NAMES:
            v = auc.get(lbl)
            v_str = f"{v:.3f}" if v is not None else "N/A "
            print(f"  {lbl:<20}  AUC={v_str}")
    elif auc is None:
        print()
        print("  (per-class AUC skipped: scikit-learn not installed)")

    if verbose:
        print()
        print("==== per-file detail ====")
        print(f"{'file':<45} {'label':>8} {'dom':>9} {'OK':>3}"
              f" {'Unk%':>5} {'Sp%':>5} {'Mu%':>5} {'Mx%':>5}"
              f" {'flp/s':>6} {'sp̄':>5} {'mū':>5}")
        for r in report["per_file"]:
            m = r["metrics"]
            ok = "✓" if LABEL_TO_DECISION.get(r["label"]) == m["dominant"] else "✗"
            p = m["decision_pct"]
            print(f"{r['file'][:45]:<45} {r['label']:>8} {m['dominant']:>9} {ok:>3}"
                  f" {p['Unknown']:>5.0f} {p['Speech']:>5.0f} {p['Music']:>5.0f} {p['Mixed']:>5.0f}"
                  f" {m['flips_per_sec']:>6.2f} {m['mean_speech_prob']:>5.2f} {m['mean_music_prob']:>5.2f}")


def main() -> int:
    global LABEL_NAMES  # 模式相关
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-set", type=Path, default=PROJECT_ROOT / "test_set",
                    help="测试集目录（包含 test_data/ 与 result/）")
    ap.add_argument("--demo", type=Path, default=PROJECT_ROOT / "build" / "audio_offline_demo",
                    help="demo 可执行路径")
    ap.add_argument("--csv-dir", type=Path, default=None,
                    help=f"分类器 CSV 输出目录（默认 <test-set>/{RESULT_DIRNAME}/_classifier_dumps）")
    ap.add_argument("--report", type=Path, default=None,
                    help=f"JSON 报告输出路径（默认 <test-set>/{RESULT_DIRNAME}/_eval_report.json）")
    ap.add_argument("--no-rerun", action="store_true",
                    help="复用已存在的分类器 CSV，跳过 demo")
    ap.add_argument("--verbose", action="store_true", help="终端打印每文件详情")
    ap.add_argument("--mode", choices=["train", "test"], default="train",
                    help="train: 读 train_labels.csv 评测训练集；test: 读 test_labels.csv 评测测试集")
    ap.add_argument("--second-level-window-ms", type=int, default=200,
                    help="分类器聚合窗口（ms），传递给 demo 二进制，默认 1000")
    ap.add_argument("--use-frame-decision", action="store_true",
                    help="用帧级 decision_name 做评测（旧行为）；"
                         "默认使用聚合级 second_decision_name，对应压缩器实际消费的输入")
    args = ap.parse_args()

    test_set: Path = args.test_set.resolve()
    result_dir = test_set / RESULT_DIRNAME

    # 根据 mode 设置 LABEL_NAMES、数据源、dump 目录、报告路径
    if args.mode == "train":
        LABEL_NAMES = LABEL_NAMES_TRAIN
        labels_csv = result_dir / "train_labels.csv"
        if not labels_csv.is_file():
            print(f"error: train_labels.csv not found at {labels_csv}", file=sys.stderr)
            return 2
        labels = load_labels(labels_csv)
        default_csv_dir = result_dir / "_classifier_dumps"
        default_report = result_dir / "_eval_report.json"
    else:  # test
        LABEL_NAMES = LABEL_NAMES_TEST
        labels_csv = result_dir / "test_labels.csv"
        if not labels_csv.is_file():
            print(f"error: test_labels.csv not found at {labels_csv}", file=sys.stderr)
            return 2
        labels = load_labels(labels_csv)
        default_csv_dir = result_dir / "_test_dumps"
        default_report = result_dir / "_test_eval_report.json"

    csv_dir = (args.csv_dir or default_csv_dir).resolve()
    report_path = (args.report or default_report).resolve()

    demo = args.demo.resolve()
    need_demo = not args.no_rerun
    if need_demo and not demo.is_file():
        print(f"error: demo binary not found at {demo}", file=sys.stderr)
        return 2

    second_level_window_ms = args.second_level_window_ms
    use_second_decision = not args.use_frame_decision
    print(f"[eval] mode={args.mode}  labels={len(labels)}  dumps={csv_dir}"
          f"  window={second_level_window_ms}ms  dec={'second' if use_second_decision else 'frame'}",
          file=sys.stderr)

    per_file = []
    for row in labels:
        rel = row["file"]
        wav = test_set / rel
        if not wav.is_file():
            print(f"warn: missing wav {wav}", file=sys.stderr)
            continue
        csv_path = csv_dir / (rel.replace("/", "__") + ".csv")
        if need_demo and not csv_path.is_file():
            run_demo_dump(demo, wav, csv_path, second_level_window_ms)
        if not csv_path.is_file():
            print(f"warn: no dump csv for {rel}", file=sys.stderr)
            continue
        dump_rows = parse_dump_csv(csv_path)
        metrics = compute_file_metrics(dump_rows, float(row["duration_s"]), use_second_decision)
        per_file.append({
            "file": rel, "label": row["label"], "source": row["source"],
            "duration_s": float(row["duration_s"]),
            "metrics": metrics,
        })

    # train 模式：unknown-labeled 文件仅作分布观测（不参与主指标）
    # test 模式：4 类全员进主指标
    main_files = [r for r in per_file if r["label"] in LABEL_NAMES]
    unknown_files = ([r for r in per_file if r["label"] == "unknown"]
                     if args.mode == "train" else [])

    confusion = build_confusion(main_files)
    class_metrics = compute_class_metrics(confusion)
    overall = compute_overall(main_files, class_metrics)

    if REPORT_UNKNOWN_DIST and unknown_files:
        unk_pred = Counter(r["metrics"]["dominant"] for r in unknown_files)
        overall["unknown_label_distribution"] = {
            "total": len(unknown_files),
            "predicted": dict(unk_pred),
            "note": "Unknown-labeled files: P6 后 3 类系统中无 unknown 训练，自然分布到 speech/music/mixed",
        }

    confidence_stratified = compute_confidence_stratified(main_files)
    binary_subtask = compute_binary_subtask(main_files)
    auc_per_class = compute_auc_per_class(main_files)

    report = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "test_set": str(test_set),
        "demo": str(demo),
        "second_level_window_ms": second_level_window_ms,
        "use_second_decision": use_second_decision,
        "per_file": per_file,
        "confusion_matrix": confusion,
        "per_class_metrics": class_metrics,
        "overall": overall,
        "confidence_stratified": confidence_stratified,
        "binary_subtask": binary_subtask,
        "auc_per_class": auc_per_class,
    }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print_terminal_report(report, args.verbose)
    print()
    print(f"report json: {report_path}")
    print(f"csv dir:     {csv_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
