#!/usr/bin/env python3
"""train_lr.py — 训练 4 类逻辑回归（per-window 特征，与部署完全对齐）

关键设计：训练样本从 per-frame dump 重建 600ms 滑窗 mean+std，与 C++ 部署一致。
解决 file-aggregate 训练 → per-window 部署的特征分布漂移问题。

每个文件 ~1400 帧，从第 30 帧开始（warmup 完成）按 stride 抽样 ~30 个窗口快照，
每个快照 = 一个 14 维训练样本 + 文件 label。

5-fold stratified CV on the per-window samples (group-aware by file)。
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import GroupKFold
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parent.parent.parent
TEST_SET = ROOT / "test_set"
RESULT_DIR = TEST_SET / "result"
DUMPS = RESULT_DIR / "_classifier_dumps"

RAW_FEATURES = [
    "energy_variation",
    "zero_crossing_rate",
    "spectral_centroid",
    "spectral_flatness",
    "spectral_flux",
    "low_band_ratio",
    "harmonic_strength",
    "bgm_energy_db",                       # P14：高频绝对能量(dB)，分辨 perceptually-inaudible BGM
    "mfcc1", "mfcc2", "mfcc3", "mfcc4",  # P4：MFCC c1~c4
]
# P19：BGM 存在率（窗内 bgm_energy_db > -80dBFS 帧占比），从 dump 中实时计算，不进 RAW_FEATURES
BGM_PRESENCE_THRESHOLD = -80.0
BGM_IDX = RAW_FEATURES.index("bgm_energy_db")
WINDOW_SIZE = 30   # 600ms / 20ms 帧长 = 30 帧，与 C++ 滑窗一致
SAMPLE_STRIDE = 50  # 默认每 50 帧（~1s）取一个训练样本
# music 文件平均 ~129 帧（≈2.6s），stride=50 每文件只产生 2 个样本；
# 缩小到 10 后每文件约 10 个样本，与 speech/mixed 的样本密度更对齐。
SAMPLE_STRIDE_BY_CLASS: dict[str, int] = {
    "music": 10,
}
WARMUP_FRAMES = 30  # 跳过前 30 帧的窗口未填满阶段
LABEL_ORDER = ["speech", "speech_with_bgm", "music", "mixed"]  # P13: 加 speech_with_bgm 类（SNR ≤ -12dB）


def fpath_to_dump(fpath: str) -> Path:
    return DUMPS / (fpath.replace("/", "__") + ".csv")


def extract_window_samples(dump_csv: Path, label: str = "") -> tuple[list[list[float]], int]:
    """读 per-frame dump，重建 600ms 滑窗 mean+std → 多组 24 维样本

    返回：(samples_list, n_samples)，每个 sample 是 24 个 float
    """
    rows = list(csv.DictReader(open(dump_csv)))
    if len(rows) < WINDOW_SIZE + WARMUP_FRAMES:
        return [], 0
    raw = np.array([[float(r[f]) for f in RAW_FEATURES] for r in rows])
    n_frames = raw.shape[0]
    stride = SAMPLE_STRIDE_BY_CLASS.get(label, SAMPLE_STRIDE)
    samples = []
    for i in range(WARMUP_FRAMES, n_frames, stride):
        start = max(0, i - WINDOW_SIZE + 1)
        window = raw[start:i + 1]
        means = window.mean(axis=0)
        stds = window.std(axis=0)
        bgm_presence = float((window[:, BGM_IDX] > BGM_PRESENCE_THRESHOLD).mean())
        samples.append(list(means) + list(stds) + [bgm_presence])
    return samples, len(samples)


def load_data():
    """读 train_labels.csv + 每个文件抽 ~30 个 per-window 样本"""
    X, y, groups = [], [], []  # groups = 文件 ID 用于 GroupKFold
    file_id = 0
    skipped = 0
    file_samples_count = Counter()
    for row in csv.DictReader(open(RESULT_DIR / "train_labels.csv")):
        lbl = row["label"]
        if lbl not in LABEL_ORDER:
            continue
        dump = fpath_to_dump(row["file"])
        if not dump.exists():
            skipped += 1
            continue
        samples, n = extract_window_samples(dump, label=lbl)
        if n == 0:
            skipped += 1
            continue
        X.extend(samples)
        y.extend([lbl] * n)
        groups.extend([file_id] * n)
        file_samples_count[lbl] += n
        file_id += 1
    if skipped:
        print(f"  skipped {skipped} files (missing dump or too short)", file=sys.stderr)
    return np.array(X), np.array(y), np.array(groups), file_samples_count


def cv_eval(X, y, groups, n_splits=5):
    """GroupKFold CV：保证同一文件不会跨 train/val 划分"""
    print(f"\n=== Model B_raw14 per-window: {X.shape[1]} features, n={X.shape[0]} samples ===")
    print(f"  Class dist (samples): {dict(Counter(y))}")

    pipe = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(C=1.0, max_iter=2000,
                                    class_weight="balanced", random_state=42)),
    ])
    cv = GroupKFold(n_splits=n_splits)
    from sklearn.model_selection import cross_val_predict
    y_pred = cross_val_predict(pipe, X, y, cv=cv, groups=groups)
    print(f"\n  Classification report ({n_splits}-fold Group CV):")
    print(classification_report(y, y_pred, labels=LABEL_ORDER, digits=3, zero_division=0))
    print(f"  Confusion matrix (rows=true, cols=pred, order={LABEL_ORDER}):")
    cm = confusion_matrix(y, y_pred, labels=LABEL_ORDER)
    for i, lbl in enumerate(LABEL_ORDER):
        print(f"    {lbl:<8} {cm[i].tolist()}")
    macro = f1_score(y, y_pred, labels=LABEL_ORDER, average="macro", zero_division=0)
    print(f"\n  Macro F1: {macro:.3f}")
    return macro


def train_final_and_save(X, y, out_json: Path):
    pipe = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(C=1.0, max_iter=2000,
                                    class_weight="balanced", random_state=42)),
    ])
    pipe.fit(X, y)
    scaler = pipe.named_steps["scaler"]
    clf = pipe.named_steps["clf"]
    feature_names = RAW_FEATURES + [f"{f}_std" for f in RAW_FEATURES] + ["bgm_presence_ratio"]
    out = {
        "name": "B_raw14_per_window",
        "feature_names": feature_names,
        "classes": clf.classes_.tolist(),
        "scaler_mean": scaler.mean_.tolist(),
        "scaler_std": scaler.scale_.tolist(),
        "coef": clf.coef_.tolist(),
        "intercept": clf.intercept_.tolist(),
    }
    out_json.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"\n  saved coefficients → {out_json}")


def main():
    print(f"[train_lr] per-window training, window={WINDOW_SIZE} frames, stride={SAMPLE_STRIDE}")
    X, y, groups, file_count = load_data()
    print(f"  total samples: {len(X)} from {len(set(groups))} files")
    print(f"  per-class sample count: {dict(file_count)}")

    macro = cv_eval(X, y, groups)
    if macro >= 0.70:
        print("\n  ✅ per-window CV macro F1 >= 0.70, 训练分布与部署对齐成功")
    elif macro < 0.55:
        print("\n  ❌ per-window 仍低，特征本身可能不足")
    else:
        print("\n  🟡 中间区间，对比 file-aggregate 看是否消除 gap")

    out_json = RESULT_DIR / "_lr_model_B_raw14.json"
    train_final_and_save(X, y, out_json)


if __name__ == "__main__":
    main()
