"""读 ledger.jsonl，产出 FINAL_REPORT.md：V1-vs-V2 基线 + iter 轨迹 + 最优轮高亮。"""
import json
import os
import sys


def build_report(auto_tune_dir):
    ledger_path = os.path.join(auto_tune_dir, "ledger.jsonl")
    rows = []
    with open(ledger_path) as fh:
        for ln in fh:
            ln = ln.strip()
            if ln:
                rows.append(json.loads(ln))
    if not rows:
        raise SystemExit("ledger 为空，先跑 run_iteration.sh")

    base = rows[0]
    valid = [r for r in rows if r.get("guard_violations", 0) == 0]
    best = min(valid or rows, key=lambda r: r["score"])

    out = os.path.join(auto_tune_dir, "FINAL_REPORT.md")
    with open(out, "w") as fh:
        fh.write("# 端到端音量均衡自主调优 — 最终报告\n\n")
        fh.write(f"- 迭代总数：{len(rows)}（含基线 iter 0）\n")
        fh.write(f"- 基线 iter 0：macro_f1={base['macro_f1']}, "
                 f"agg_sigma={base['agg_sigma']}, pump_avg={base.get('pump_avg')}\n")
        fh.write(f"- **最优轮 iter {best['iter_id']}**：score={best['score']}, "
                 f"macro_f1={best['macro_f1']}, agg_sigma={best['agg_sigma']}, "
                 f"pump_avg={best.get('pump_avg')}\n")
        d_sig = base["agg_sigma"] - best["agg_sigma"]
        fh.write(f"- σ 改善：{base['agg_sigma']} → {best['agg_sigma']}（Δ={d_sig:+.4f}）\n")
        d_f1 = best["macro_f1"] - base["macro_f1"]
        fh.write(f"- macro-F1 变化：{base['macro_f1']} → {best['macro_f1']}（Δ={d_f1:+.4f}）\n\n")

        # per-class σ 基线 vs 最优（若有）
        if base.get("per_class_sigma") and best.get("per_class_sigma"):
            fh.write("## per-class LUFS-I σ（基线 → 最优）\n\n| 类别 | 基线 σ | 最优 σ | Δ |\n|---|---|---|---|\n")
            for cls in base["per_class_sigma"]:
                b = base["per_class_sigma"][cls]
                k = best.get("per_class_sigma", {}).get(cls, b)
                fh.write(f"| {cls} | {b} | {k} | {k - b:+.4f} |\n")
            fh.write("\n")

        fh.write("## 迭代轨迹\n\n")
        fh.write("| iter | macro_f1 | agg_sigma | pump_avg | score | guard | note |\n")
        fh.write("|---|---|---|---|---|---|---|\n")
        for r in rows:
            mark = " ⭐" if r["iter_id"] == best["iter_id"] else ""
            fh.write(f"| {r['iter_id']}{mark} | {r['macro_f1']} | {r['agg_sigma']} | "
                     f"{r.get('pump_avg', '')} | {r['score']} | "
                     f"{r.get('guard_violations', 0)} | {r.get('note', '')} |\n")
    print(f"报告已写: {out}")
    return out


if __name__ == "__main__":
    # 默认读写迭代中间产物目录 test_set/result/auto_tune（可用 argv[1] 覆盖）
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_dir = os.path.normpath(
        os.path.join(script_dir, "..", "..", "test_set", "result", "auto_tune"))
    d = sys.argv[1] if len(sys.argv) > 1 else default_dir
    build_report(d)
