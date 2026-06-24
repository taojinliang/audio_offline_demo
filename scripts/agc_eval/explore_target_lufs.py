#!/usr/bin/env python3
"""探索每个内容类的 Target → 落点(LUFS-I) 映射，估算落到指定目标(默认 -16)所需的 Target。

纯 JSON 覆盖 + telemetry 读数，不改 C++、不 rebuild（依赖 ParsePreset 全字段可被
--gain-params 覆盖）。对每类抽样 N 个文件，对一组 Target 偏移 delta 各跑一遍 demo，
读 online_report.out_loudness_mean 作落点，线性拟合 落点≈a·Target+b，反解 Target(@目标)。

用法：
  python3 explore_target_lufs.py --input-dir test_set/_flat_train --n 40 \
      --deltas 0 -2 -4 -6 --goal -16
"""
import argparse, json, os, subprocess, tempfile, glob, random, statistics
from concurrent.futures import ThreadPoolExecutor

# 各类 preset 的 (Target, Mid, Small, NG) 起点。
# ⚠️ 以下为示例占位值，请替换为你自己算法的实际 preset 参数。
BASE = {
    "speech":          (-16, -24, -32, -56),
    "music":           (-16, -24, -32, -70),
    "mixed":           (-16, -24, -32, -60),
    "speech_with_bgm": (-16, -24, -32, -60),
}
# telemetry dominant_content_type 名 → 文件名前缀类名
PREFIX = {"speech": "speech", "music": "music", "mixed": "mixed",
          "speech_with_bgm": "speech_with_bgm"}


def make_gain_params(cls, delta):
    t, m, s, ng = BASE[cls]
    return json.dumps({"v2": {"presets": {cls: {
        "TargetLevelDbfs": t + delta,
        "TargetMiddleLevelDbfs": m + delta,
        "TargetSmallLevelDbfs": s + delta,
        "NoiseGateLevelDbfs": ng + delta,
    }}}})


def run_one(demo, wav, gain_params, workdir):
    stem = os.path.splitext(os.path.basename(wav))[0]
    tel = os.path.join(workdir, f"{stem}.json")
    v2 = os.path.join(workdir, f"{stem}.v2.wav")
    env = dict(os.environ, AUDIO_DEMO_QUIET="1")
    try:
        subprocess.run([demo, wav, os.path.join(workdir, "v1.wav"), v2,
                        "--telemetry-json", tel, "--gain-params", gain_params],
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120, check=True)
        with open(tel) as fh:
            o = json.load(fh)["online_report"]
        return (o.get("out_loudness_mean"), o.get("tpl_active_pct"), o.get("gain_db_mean"))
    except Exception:
        return (None, None, None)
    finally:
        for p in (tel, v2):
            try:
                os.remove(p)
            except OSError:
                pass


def sweep_class(demo, files, cls, deltas, jobs, workdir):
    rows = []
    for d in deltas:
        gp = make_gain_params(cls, d)
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            res = list(ex.map(lambda w: run_one(demo, w, gp, workdir), files))
        louds = [r[0] for r in res if r[0] is not None]
        tpls = [r[1] for r in res if r[1] is not None]
        if not louds:
            rows.append((d, None, None, None, 0))
            continue
        rows.append((d, statistics.mean(louds),
                     statistics.pstdev(louds) if len(louds) > 1 else 0.0,
                     statistics.mean(tpls) if tpls else None, len(louds)))
    return rows


def linfit_target_for_goal(base_target, rows, goal):
    """对 (Target=base+delta, 落点) 线性拟合，反解 落点=goal 时的 Target。"""
    pts = [(base_target + d, mean) for (d, mean, _s, _t, n) in rows if mean is not None]
    if len(pts) < 2:
        return None, None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    n = len(pts)
    mx, my = sum(xs) / n, sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return None, None
    a = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom  # 斜率 d落点/dTarget
    b = my - a * mx
    if a == 0:
        return None, a
    return (goal - b) / a, a


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--demo-bin", default=None)
    ap.add_argument("--classes", nargs="+", default=list(BASE.keys()))
    ap.add_argument("--deltas", nargs="+", type=int, default=[0, -2, -4, -6])
    ap.add_argument("--n", type=int, default=40, help="每类抽样文件数")
    ap.add_argument("--goal", type=float, default=-16.0, help="目标落点 LUFS-I")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    demo = args.demo_bin or os.path.join(here, "..", "..", "build", "audio_offline_demo")
    demo = os.path.abspath(demo)
    assert os.access(demo, os.X_OK), f"demo 不可执行: {demo}"

    random.seed(args.seed)
    print(f"# explore Target→LUFS  goal={args.goal}  n={args.n}/类  deltas={args.deltas}")
    print(f"# demo={demo}\n")

    summary = []
    with tempfile.TemporaryDirectory() as workdir:
        for cls in args.classes:
            allf = sorted(glob.glob(os.path.join(args.input_dir, f"{PREFIX[cls]}__*.wav")))
            if not allf:
                print(f"[{cls}] 无样本，跳过"); continue
            files = random.sample(allf, min(args.n, len(allf)))
            rows = sweep_class(demo, files, cls, args.deltas, args.jobs, workdir)
            base_t = BASE[cls][0]
            print(f"== {cls}  (base Target={base_t}, n={len(files)}) ==")
            print(f"{'delta':>6} {'Target':>7} {'落点mean':>9} {'σ':>6} {'tpl%':>6} {'n':>4}")
            for (d, mean, sd, tpl, n) in rows:
                if mean is None:
                    print(f"{d:>6} {base_t+d:>7} {'--':>9}"); continue
                print(f"{d:>6} {base_t+d:>7} {mean:>9.2f} {sd:>6.2f} "
                      f"{(tpl if tpl is not None else float('nan')):>6.1f} {n:>4}")
            rec_t, slope = linfit_target_for_goal(base_t, rows, args.goal)
            if rec_t is not None:
                print(f"  → 拟合 d落点/dTarget={slope:.2f}; 落点={args.goal} 需 Target≈{rec_t:.1f}"
                      f"（Mid/Small/NG 同步偏移 {rec_t-base_t:+.1f}）\n")
                summary.append((cls, base_t, round(rec_t), slope))
            else:
                print("  → 拟合失败\n")

    if summary:
        print("=== 建议 Iter-1 取整 Target（落点→{:.0f}）===".format(args.goal))
        for cls, base_t, rec, slope in summary:
            d = rec - base_t
            t, m, s, ng = BASE[cls]
            print(f"  {cls:16} Target {base_t}→{rec} (Δ{d:+d}) "
                  f"→ T/Mid/Small/NG = {t+d}/{m+d}/{s+d}/{ng+d}")


if __name__ == "__main__":
    main()
