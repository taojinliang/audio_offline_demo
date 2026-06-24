"""抽取 v2_presets[5] 数值矩阵 + 源文件/LR 模型 hash → 可复现快照。"""
import hashlib
import json
import os
import re


def extract_presets(defines_path):
    """从算法的 preset 配置头文件抽 v2_presets[5] 的数值矩阵（5×17）。

    每行结构形如 `{ -16, -24, ..., -90.0f, -90.0f },`，行尾/上一行可能有 `//` 注释，
    正则按最外层 `{...}` 抓取数值，避开注释。
    """
    txt = open(defines_path).read()
    m = re.search(r"v2_presets\[5\]\s*=\s*\{(.*?)\n\s*\};", txt, re.S)
    if not m:
        raise ValueError("v2_presets[5] block not found")
    block = m.group(1)
    rows = []
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        inner = line[line.index("{") + 1: line.rindex("}")]
        nums = [float(x.replace("f", "")) for x in inner.split(",") if x.strip()]
        rows.append(nums)
    return rows


def file_hash(path):
    if not os.path.exists(path):
        return None
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def snapshot(defines_path, lr_model_path, out_path, extra=None):
    snap = {
        "presets": extract_presets(defines_path),
        "defines_hash": file_hash(defines_path),
        "lr_model_hash": file_hash(lr_model_path),
    }
    if extra:
        snap.update(extra)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    json.dump(snap, open(out_path, "w"), ensure_ascii=False, indent=2)
    return snap


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--defines", required=True)
    ap.add_argument("--lr-model", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print(json.dumps(snapshot(a.defines, a.lr_model, a.out), ensure_ascii=False, indent=2))
