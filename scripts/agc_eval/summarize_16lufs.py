#!/usr/bin/env python3
"""汇总单个 run_eval 输出的逐类核心指标（离线 evaluate.py + 埋点 telemetry 两套口径）。

用法：summarize_16lufs.py <label> <run_eval.log> <telemetry_dir> [--target -16]
逐类输出：n / 离线落点 LUFS-I / gap(=落点-target) / 跨流σ / LUFS-S σ / LUFS-M Δ /
          dBTP avg / >-1dBTP% / 埋点落点 / 埋点跨流σ / 埋点流内σ / tpl% / gain_dB。
"""
import sys, re, json, glob, os, statistics, argparse

CLASSES = ["Speech", "Music", "Mixed", "SpeechWithBgm"]


def parse_log(logpath):
    """提取每个 V2(<class>) 段的离线指标。"""
    txt = open(logpath, encoding="utf-8", errors="replace").read()
    lines = txt.splitlines()
    out = {}
    cur = None
    grab = 0
    blk = {}
    for ln in lines:
        m = re.search(r"=== V2\(([^)]+)\)\s+\((\d+)", ln)
        if m:
            if cur and blk:
                out[cur] = blk
            cur = m.group(1); blk = {"n": int(m.group(2))}; grab = 1; continue
        if not cur or not grab:
            continue
        mi = re.search(r"\[set\] LUFS-I\s+(-?\d+\.\d+)\s+σ=(-?\d+\.\d+)", ln)
        if mi:
            blk["lufs_i"] = float(mi.group(1)); blk["sigma_i"] = float(mi.group(2)); continue
        ms = re.search(r"\[set\] LUFS-S σ avg\s+(-?\d+\.\d+)", ln)
        if ms:
            blk["lufs_s_sigma"] = float(ms.group(1)); continue
        mm = re.search(r"\[set\] LUFS-M Δ avg\s+(-?\d+\.\d+)", ln)
        if mm:
            blk["lufs_m_delta"] = float(mm.group(1)); continue
        md = re.search(r"\[set\] dBTP avg\s+(-?\d+\.\d+).*?>-1dBTP:\s*(\d+)%", ln)
        if md:
            blk["dbtp_avg"] = float(md.group(1)); blk["dbtp_over_pct"] = int(md.group(2))
            grab = 0; continue
    if cur and blk:
        out[cur] = blk
    return out


def parse_telemetry(teldir):
    """按 dominant 决策分组，聚合埋点指标。"""
    groups = {c: {"loud": [], "isig": [], "tpl": [], "gain": []} for c in CLASSES}
    for tf in glob.glob(os.path.join(teldir, "*.json")):
        try:
            j = json.load(open(tf))
        except Exception:
            continue
        d = j.get("decision_pct", {})
        if not d:
            continue
        dom = max(d, key=d.get)
        if dom not in groups:
            continue
        o = j.get("online_report", {})
        if o.get("out_loudness_mean") is None:
            continue
        g = groups[dom]
        g["loud"].append(o["out_loudness_mean"])
        g["isig"].append(o.get("out_loudness_sigma"))
        g["tpl"].append(o.get("tpl_active_pct"))
        g["gain"].append(o.get("gain_db_mean"))
    res = {}
    for c, g in groups.items():
        if not g["loud"]:
            continue
        res[c] = {
            "tel_loud": statistics.mean(g["loud"]),
            "tel_xsig": statistics.pstdev(g["loud"]) if len(g["loud"]) > 1 else 0.0,
            "tel_isig": statistics.mean([x for x in g["isig"] if x is not None]),
            "tpl": statistics.mean([x for x in g["tpl"] if x is not None]),
            "gain": statistics.mean([x for x in g["gain"] if x is not None]),
        }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label")
    ap.add_argument("log")
    ap.add_argument("teldir")
    ap.add_argument("--target", type=float, default=-16.0)
    a = ap.parse_args()
    off = parse_log(a.log)
    tel = parse_telemetry(a.teldir)
    T = a.target
    print(f"\n### {a.label}  (target={T:g} LUFS)")
    hdr = ("class", "n", "落点", "gap", "跨流σ", "LUFS-S σ", "LUFS-M Δ",
           "dBTP", ">-1%", "埋点落点", "埋点σ", "埋点流内σ", "tpl%", "gain")
    print("| " + " | ".join(hdr) + " |")
    print("|" + "|".join(["---"] * len(hdr)) + "|")
    for c in CLASSES:
        o = off.get(c, {}); t = tel.get(c, {})
        def f(d, k, fmt="{:.2f}"):
            return fmt.format(d[k]) if k in d and d[k] is not None else "-"
        gap = (o["lufs_i"] - T) if "lufs_i" in o else None
        row = [
            c, str(o.get("n", "-")),
            f(o, "lufs_i"),
            ("{:+.2f}".format(gap) if gap is not None else "-"),
            f(o, "sigma_i"),
            f(o, "lufs_s_sigma"),
            f(o, "lufs_m_delta"),
            f(o, "dbtp_avg"),
            (str(o["dbtp_over_pct"]) if "dbtp_over_pct" in o else "-"),
            f(t, "tel_loud"),
            f(t, "tel_xsig"),
            f(t, "tel_isig"),
            f(t, "tpl", "{:.1f}"),
            f(t, "gain"),
        ]
        print("| " + " | ".join(row) + " |")


if __name__ == "__main__":
    main()
