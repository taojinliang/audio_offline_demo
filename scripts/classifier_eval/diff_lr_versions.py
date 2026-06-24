#!/usr/bin/env python3
"""diff_lr_versions.py — 对比两版 LR 的预测差异（灰度上线必备）

输入两份 eval_report.json（classify_eval.py 产物），输出：
  - 每文件的两版预测对比
  - disagreement 计数与比例
  - 按预测变化方向分类的样本表（旧→新）
  - 抽样人工 review 列表（前 N 个差异样本）

用法：
  python3 scripts/diff_lr_versions.py OLD_REPORT.json NEW_REPORT.json
  python3 scripts/diff_lr_versions.py OLD.json NEW.json --sample 20
  python3 scripts/diff_lr_versions.py OLD.json NEW.json --csv diff.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path


def load_report(p: Path) -> dict[str, dict]:
    """加载 eval_report.json，返回 {file_path: per_file_record}"""
    r = json.loads(p.read_text())
    return {x["file"]: x for x in r["per_file"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("old_report", type=Path, help="旧 LR eval report")
    ap.add_argument("new_report", type=Path, help="新 LR eval report")
    ap.add_argument("--sample", type=int, default=20, help="打印多少差异样本细节")
    ap.add_argument("--csv", type=Path, default=None, help="差异样本导出 CSV")
    ap.add_argument("--filter-label", default=None, help="只看某 ground-truth label")
    args = ap.parse_args()

    old = load_report(args.old_report)
    new = load_report(args.new_report)

    common = sorted(set(old.keys()) & set(new.keys()))
    print(f"文件: old={len(old)}, new={len(new)}, common={len(common)}")

    # 收集 diff
    diffs = []  # [(file, label, old_dom, new_dom, old_conf, new_conf, old_correct, new_correct)]
    n_total = 0
    n_agree = 0
    direction = Counter()  # (old_dom, new_dom) -> count
    LABEL_TO_DOM = {"speech":"Speech","speech_with_bgm":"SpeechWithBgm","music":"Music","mixed":"Mixed"}

    for f in common:
        lbl = old[f].get("label", "?")
        if args.filter_label and lbl != args.filter_label: continue
        old_dom = old[f]["metrics"]["dominant"]
        new_dom = new[f]["metrics"]["dominant"]
        n_total += 1
        if old_dom == new_dom:
            n_agree += 1
            continue
        direction[(old_dom, new_dom)] += 1
        # 哪版对了？（如果有真值）
        truth_dom = LABEL_TO_DOM.get(lbl)
        old_correct = (old_dom == truth_dom)
        new_correct = (new_dom == truth_dom)
        diffs.append({
            "file": f, "label": lbl,
            "old_dom": old_dom, "new_dom": new_dom,
            "old_correct": old_correct, "new_correct": new_correct,
            "old_dec_pct": old[f]["metrics"]["decision_pct"],
            "new_dec_pct": new[f]["metrics"]["decision_pct"],
        })

    n_disagree = n_total - n_agree
    print(f"\n比较 {n_total} 个文件（label 过滤: {args.filter_label or 'all'}）")
    if n_total == 0:
        print("  ⚠ 两份报告无共同 file 条目，无法对比。确认两份 report 来自同一数据集后重跑。")
        return 1
    print(f"  一致: {n_agree} ({100*n_agree/n_total:.1f}%)")
    print(f"  不一致: {n_disagree} ({100*n_disagree/n_total:.1f}%)")

    # 不一致方向分布
    print(f"\n==== 不一致方向 Top 10 ====")
    print(f"{'old → new':<35} {'count':>6} {'%':>6}")
    for (od, nd), cnt in direction.most_common(10):
        pct = 100*cnt/n_disagree if n_disagree else 0
        print(f"  {od:>15} → {nd:<15} {cnt:>6} {pct:>5.1f}%")

    # 谁更对？
    n_old_right = sum(1 for d in diffs if d["old_correct"])
    n_new_right = sum(1 for d in diffs if d["new_correct"])
    n_both_wrong = sum(1 for d in diffs if not d["old_correct"] and not d["new_correct"])
    if n_disagree > 0:
        print(f"\n==== 不一致样本谁对 ====")
        print(f"  旧版对: {n_old_right} ({100*n_old_right/n_disagree:.1f}%)")
        print(f"  新版对: {n_new_right} ({100*n_new_right/n_disagree:.1f}%)")
        print(f"  都错:   {n_both_wrong} ({100*n_both_wrong/n_disagree:.1f}%)")
        if n_new_right > n_old_right:
            print(f"  → 新版净收益: +{n_new_right - n_old_right} 个文件正确")
        elif n_new_right < n_old_right:
            print(f"  → 新版净回归: -{n_old_right - n_new_right} 个文件")

    # 按 label 分组看每类的净变化
    print(f"\n==== 按 ground-truth label 拆分 ====")
    by_label = {}
    for d in diffs:
        l = d["label"]
        by_label.setdefault(l, {"total":0,"old_right":0,"new_right":0})
        by_label[l]["total"] += 1
        if d["old_correct"]: by_label[l]["old_right"] += 1
        if d["new_correct"]: by_label[l]["new_right"] += 1
    print(f"  {'label':<18} {'diff_count':>10} {'old_right':>10} {'new_right':>10} {'net_Δ':>6}")
    for l in sorted(by_label):
        s = by_label[l]
        net = s["new_right"] - s["old_right"]
        sign = "+" if net > 0 else ""
        print(f"  {l:<18} {s['total']:>10} {s['old_right']:>10} {s['new_right']:>10} {sign}{net:>5}")

    # 抽样差异
    if args.sample > 0 and diffs:
        print(f"\n==== 前 {min(args.sample, len(diffs))} 个差异样本（人工 review 用）====")
        print(f"  {'file':<55} {'truth':>8} {'old':>15} {'new':>15} {'winner':>8}")
        for d in diffs[:args.sample]:
            winner = "new" if d["new_correct"] and not d["old_correct"] else (
                     "old" if d["old_correct"] and not d["new_correct"] else "draw")
            fname = Path(d["file"]).name[:55]
            print(f"  {fname:<55} {d['label'][:8]:>8} {d['old_dom']:>15} {d['new_dom']:>15} {winner:>8}")

    # CSV 导出
    if args.csv:
        with args.csv.open("w", newline="") as f:
            fields = ["file","label","old_dom","new_dom","old_correct","new_correct"]
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            for d in diffs:
                w.writerow({k: d[k] for k in fields})
        print(f"\n  exported {len(diffs)} diffs → {args.csv}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
