#!/usr/bin/env python3
"""algo_characteristics.py — V1/V2 音量均衡算法的固有特性测量（与评测语料无关）。

合成信号跑一次即可，结果只取决于算法参数（attack/release/limiter/compressor），
不随评测语料变化，因此从 run_eval.sh --full 的语料报告里独立出来，按需运行：
  - 阶跃响应：attack(-30→-10) 与 release(-10→-30) 的 T63/T95/T99/overshoot/steady
  - THD+N：1kHz / -12dBFS 纯音的失真

用法：
  python3 algo_characteristics.py --demo build/audio_offline_demo
  python3 algo_characteristics.py --demo <bin> --output /tmp/algo_eval
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import soundfile as sf

import step_response as sr_mod
import thd_n as thd_mod


def run_algorithm_characteristics(demo_bin, tmp_dir):
    """合成信号跑一次：阶跃 attack/release + 1kHz THD+N。返回结果 dict；
    任一子项失败则该项填 {'error': <msg>}，不抛出。"""
    os.makedirs(tmp_dir, exist_ok=True)
    result = {}

    # --- 阶跃响应：attack(-30→-10) 与 release(-10→-30) ---
    for tag, frm, to in [("attack", -30.0, -10.0), ("release", -10.0, -30.0)]:
        try:
            in_wav = os.path.join(tmp_dir, f"step_{tag}.wav")
            v1_wav = os.path.join(tmp_dir, f"step_v1_{tag}.wav")
            v2_wav = os.path.join(tmp_dir, f"step_v2_{tag}.wav")
            sig = sr_mod.synth_step_tone(frm, to, 3.0)
            sf.write(in_wav, sig, sr_mod.SR, subtype="PCM_16")
            rc = sr_mod.run_demo(demo_bin, in_wav, v1_wav, v2_wav)
            if rc != 0:
                result[f"step_{tag}"] = {"error": f"demo rc={rc}"}
                continue
            ia, _ = sf.read(in_wav, dtype="int16", always_2d=False)
            v1a, _ = sf.read(v1_wav, dtype="int16", always_2d=False)
            v2a, _ = sf.read(v2_wav, dtype="int16", always_2d=False)
            m1 = sr_mod.measure_step_response(ia, v1a, sr_mod.SR, 3.0)
            m2 = sr_mod.measure_step_response(ia, v2a, sr_mod.SR, 3.0)
            result[f"step_{tag}"] = {"V1": m1, "V2": m2}
        except Exception as e:  # noqa: BLE001
            result[f"step_{tag}"] = {"error": str(e)}

    # --- THD+N：1kHz / -12 dBFS 纯音 ---
    try:
        tone = os.path.join(tmp_dir, "thd_tone.wav")
        tv1 = os.path.join(tmp_dir, "thd_v1.wav")
        tv2 = os.path.join(tmp_dir, "thd_v2.wav")
        thd_mod.write_wav(tone, thd_mod.synth_tone(1000.0, -12.0, 3.0))
        rc = sr_mod.run_demo(demo_bin, tone, tv1, tv2)
        if rc != 0:
            result["thd"] = {"error": f"demo rc={rc}"}
        else:
            thd = {}
            for label, path in [("original", tone), ("V1", tv1), ("V2", tv2)]:
                a, sr = sf.read(path, dtype="int16", always_2d=False)
                pct, db = thd_mod.measure_thd_n(a, sr, 1000.0)
                thd[label] = {"pct": pct, "db": db}
            result["thd"] = thd
    except Exception as e:  # noqa: BLE001
        result["thd"] = {"error": str(e)}

    return result


def _f(v, p=2):
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{p}f}"


def print_report(result):
    """把 run_algorithm_characteristics 的结果打印成表格。"""
    for tag, title in [("step_attack", "阶跃 attack (-30→-10)"),
                       ("step_release", "阶跃 release (-10→-30)")]:
        print(f"\n=== {title} ===")
        block = result.get(tag, {})
        if "error" in block:
            print(f"  测量失败：{block['error']}")
            continue
        print(f"  {'路径':<6}{'T63':>8}{'T95':>8}{'T99':>8}{'overshoot':>11}{'steady':>9}")
        for ph in ("V1", "V2"):
            m = block.get(ph)
            if m is None:
                continue
            print(f"  {ph:<6}{_f(m.t63_ms,0):>8}{_f(m.t95_ms,0):>8}{_f(m.t99_ms,0):>8}"
                  f"{_f(m.overshoot_db,2):>11}{_f(m.steady_db,1):>9}")

    print("\n=== THD+N (1kHz / -12dBFS) ===")
    thd = result.get("thd", {})
    if "error" in thd:
        print(f"  测量失败：{thd['error']}")
    else:
        for label in ("original", "V1", "V2"):
            d = thd[label]
            print(f"  {label:<10}{_f(d['pct'],4)}%  ({_f(d['db'],1)} dB)")


def main(argv):
    ap = argparse.ArgumentParser(description="V1/V2 算法固有特性（阶跃响应 + THD+N，与语料无关）")
    ap.add_argument("--demo", required=True, help="audio_offline_demo 二进制路径")
    ap.add_argument("--output", default="./algo_eval", help="中间信号输出目录（默认 ./algo_eval）")
    a = ap.parse_args(argv)

    if not os.path.isfile(a.demo) or not os.access(a.demo, os.X_OK):
        sys.stderr.write(f"demo 二进制不可执行: {a.demo}\n")
        return 1

    result = run_algorithm_characteristics(a.demo, a.output)
    print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
