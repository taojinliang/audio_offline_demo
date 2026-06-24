"""端到端音量均衡自主调优 — 指标解析 + score + ledger 落盘。

解析分类器报告（classify_eval --mode train 产物 _eval_report.json）与
AGC 评测（run_eval.sh --by-v2-class --csv 产出的 result_<Class>.csv），
归一成一条 ledger 记录并追加到 ledger.jsonl + 重写 ledger.md。
"""
import csv
import json
import math
import os
import time


def _std_pop(xs):
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _mean(xs):
    return (sum(xs) / len(xs)) if xs else float("nan")


def _parse_float(row, key):
    """容错读浮点列：缺列或空/nan → None（旧 CSV 无 nf_depth 列时不报错）。"""
    v = row.get(key)
    if v in (None, "", "nan", "NaN"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def parse_agc_class_csv(path, cls):
    """解析单类 result_<Class>.csv → V2 跨样本 σ、support、pump、true-peak overs、底噪深度。"""
    v1_lufs, v2_lufs, v1_pump, v2_pump, v1_tp, v2_tp = [], [], [], [], [], []
    v1_nf, v2_nf = [], []
    with open(path) as fh:
        for row in csv.DictReader(fh):
            lab = row["label"]
            lufs = float(row["lufs_i"])
            pump = float(row["pump_index"])
            tp = float(row["true_peak_db"])
            nf = _parse_float(row, "nf_depth")  # 旧 CSV 无此列 → None，向后兼容
            if lab.startswith("V1("):
                v1_lufs.append(lufs); v1_pump.append(pump); v1_tp.append(tp)
                if nf is not None:
                    v1_nf.append(nf)
            elif lab.startswith("V2("):
                v2_lufs.append(lufs); v2_pump.append(pump); v2_tp.append(tp)
                if nf is not None:
                    v2_nf.append(nf)
    return {
        "cls": cls,
        "sigma": _std_pop(v2_lufs),
        "support": len(v2_lufs),
        "pump_v2": (sum(v2_pump) / len(v2_pump)) if v2_pump else 0.0,
        "pump_v1": (sum(v1_pump) / len(v1_pump)) if v1_pump else 0.0,
        "tp_overs_v2": sum(1 for x in v2_tp if x > -1.0),
        "tp_overs_v1": sum(1 for x in v1_tp if x > -1.0),
        # 底噪深度（dB，越大=安静段越干净）。无 nf_depth 列时为 nan。
        "nf_depth_v2": _mean(v2_nf),
        "nf_depth_v1": _mean(v1_nf),
        "nf_support": len(v2_nf),
    }


import glob

CLASS_FILES = ["Speech", "SpeechWithBgm", "Music", "Mixed"]

# 底噪深度护栏容差（dB）：允许 V2 的 NF-depth 比 V1 收窄至多这么多（整体抬响带来的轻微收窄可接受），
# 超过则记一次护栏违规（+PENALTY）。防止调优为压 σ 而过度抬升弱信号、把安静段底噪顶起来。
NF_DEPTH_TOL = 3.0


def aggregate_agc(result_dir):
    """聚合各类 result_<Class>.csv → support 加权 agg_sigma、pump_avg、底噪深度、护栏违规计数。"""
    per_class, tot_w, tot_sig, viol = [], 0, 0.0, 0
    pump_v2_all, pump_v1_all = [], []
    nf_w, nf_v2_sum, nf_v1_sum = 0, 0.0, 0.0
    for cls in CLASS_FILES:
        p = os.path.join(result_dir, f"result_{cls}.csv")
        if not os.path.exists(p):
            continue
        r = parse_agc_class_csv(p, cls)
        per_class.append(r)
        if r["support"] > 0:
            tot_w += r["support"]
            tot_sig += r["sigma"] * r["support"]
        pump_v2_all.append(r["pump_v2"])
        pump_v1_all.append(r["pump_v1"])
        if r["tp_overs_v2"] > r["tp_overs_v1"]:
            viol += 1
        if r["pump_v2"] > r["pump_v1"] + 1e-6:
            viol += 1
        # 底噪深度护栏（仅当该类有 nf_depth 数据时生效）
        nfd_v2, nfd_v1 = r["nf_depth_v2"], r["nf_depth_v1"]
        if r["nf_support"] > 0 and not math.isnan(nfd_v2) and not math.isnan(nfd_v1):
            nf_w += r["nf_support"]
            nf_v2_sum += nfd_v2 * r["nf_support"]
            nf_v1_sum += nfd_v1 * r["nf_support"]
            if nfd_v2 < nfd_v1 - NF_DEPTH_TOL:
                viol += 1  # V2 安静段底噪相对 V1 抬升过多
    return {
        "per_class": per_class,
        "agg_sigma": (tot_sig / tot_w) if tot_w else 0.0,
        "pump_avg": (sum(pump_v2_all) / len(pump_v2_all)) if pump_v2_all else 0.0,
        "nf_depth_v2": (nf_v2_sum / nf_w) if nf_w else float("nan"),
        "nf_depth_v1": (nf_v1_sum / nf_w) if nf_w else float("nan"),
        "guard_violations": viol,
    }


def append_ledger(out_dir, rec):
    os.makedirs(out_dir, exist_ok=True)
    rec = dict(rec)
    rec.setdefault("timestamp", time.strftime("%Y-%m-%dT%H:%M:%S"))
    with open(os.path.join(out_dir, "ledger.jsonl"), "a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    rows = []
    with open(os.path.join(out_dir, "ledger.jsonl")) as fh:
        for ln in fh:
            ln = ln.strip()
            if ln:
                rows.append(json.loads(ln))
    cols = ["iter_id", "macro_f1", "agg_sigma", "pump_avg", "nf_depth_v2", "nf_d_delta", "score", "note"]
    with open(os.path.join(out_dir, "ledger.md"), "w") as fh:
        fh.write("# Auto-Tune Ledger\n\n")
        fh.write("| " + " | ".join(cols) + " |\n")
        fh.write("|" + "|".join(["---"] * len(cols)) + "|\n")
        for r in rows:
            fh.write("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |\n")


def parse_classifier_report(path):
    with open(path) as fh:
        d = json.load(fh)
    ov = d["overall"]
    pcm = d["per_class_metrics"]
    return {
        "accuracy": ov["accuracy"],
        "macro_f1": ov["macro_f1"],
        "weighted_f1": ov["weighted_f1"],
        "per_class_f1": {k: v["f1"] for k, v in pcm.items()},
    }


PENALTY = 10.0


def compute_score(agg_sigma, pump_avg, macro_f1, base_f1,
                  guard_violations, w_pump=0.3, w_f1=2.0):
    """越小越好：σ 主导 + pump 次级加权 + F1 小额奖励 + 护栏大惩罚。"""
    return (agg_sigma
            + w_pump * (pump_avg / 100.0)
            - w_f1 * max(0.0, macro_f1 - base_f1)
            + PENALTY * guard_violations)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--classifier-report", required=True)
    ap.add_argument("--agc-result-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--iter-id", type=int, required=True)
    ap.add_argument("--base-f1", type=float, required=True)
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    clf = parse_classifier_report(a.classifier_report)
    agc = aggregate_agc(a.agc_result_dir)
    # F1 守门容差 1e-3：train 集 F1 确定性，但避免舍入/微噪声误判回退。
    f1_guard = 1 if clf["macro_f1"] < a.base_f1 - 1e-3 else 0
    total_viol = agc["guard_violations"] + f1_guard
    score = compute_score(agc["agg_sigma"], agc["pump_avg"], clf["macro_f1"],
                          a.base_f1, total_viol)
    nfd_v2, nfd_v1 = agc["nf_depth_v2"], agc["nf_depth_v1"]
    nfd_delta = (nfd_v2 - nfd_v1) if (not math.isnan(nfd_v2) and not math.isnan(nfd_v1)) else float("nan")

    def _r(x, n=2):
        return round(x, n) if not math.isnan(x) else None

    rec = {
        "iter_id": a.iter_id,
        "macro_f1": round(clf["macro_f1"], 4),
        "accuracy": round(clf["accuracy"], 4),
        "per_class_f1": {k: round(v, 4) for k, v in clf["per_class_f1"].items()},
        "agg_sigma": round(agc["agg_sigma"], 4),
        "pump_avg": round(agc["pump_avg"], 3),
        "per_class_sigma": {r["cls"]: round(r["sigma"], 4) for r in agc["per_class"]},
        # 底噪深度（dB）：v2 当前值、相对 V1 的变化（负=V2 安静段被抬高），及各类明细
        "nf_depth_v2": _r(nfd_v2),
        "nf_d_delta": _r(nfd_delta),
        "per_class_nf_depth_v2": {r["cls"]: _r(r["nf_depth_v2"]) for r in agc["per_class"]},
        "guard_violations": total_viol,
        "score": round(score, 4),
        "note": a.note,
    }
    append_ledger(a.out_dir, rec)
    print(json.dumps(rec, ensure_ascii=False, indent=2))
