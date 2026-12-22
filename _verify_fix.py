# -*- coding: utf-8 -*-
"""回归验证：修补后的 fillmissing 与原实现逐元素一致 + 整图端到端跑通。"""
import os
import sys
import threading
import time

import numpy as np
import torch

ROOT = "/root/autodl-tmp/render_code/I_render_stimuli_python"
sys.path.insert(0, ROOT)
for _m in ("data_io", "color_utils", "lut_gpu", "rgb2xyz_lut_xyz2rgb_gpu", "render_core"):
    sys.modules.pop(_m, None)

from lut_gpu import _fillmissing_nearest_1d  # noqa: E402

# ---------- 1) 与原实现（argmin 版）逐个比对 ----------
def old_impl(x):
    mask = np.isnan(x) | np.isinf(x)
    if not mask.any():
        return x
    x = x.copy()
    valid_idx = np.flatnonzero(~mask)
    if valid_idx.size == 0:
        return x
    miss_idx = np.flatnonzero(mask)
    nearest = valid_idx[np.argmin(np.abs(valid_idx[:, None] - miss_idx), axis=0)]
    x[miss_idx] = x[nearest]
    return x


rng = np.random.default_rng(0)
print("=== [1] 与原实现等价性 ===", flush=True)
for ratio in (0.0005, 0.005, 0.02):
    M = 300_000
    x = rng.uniform(0, 255, M)
    x[rng.choice(M, int(M * ratio), replace=False)] = np.nan
    a = old_impl(x)
    b = _fillmissing_nearest_1d(x)
    print(f"  NaN {ratio:6.2%}: 完全一致 = {np.array_equal(a, b, equal_nan=True)}", flush=True)

# 边界：全 NaN / 无 NaN / 只有一个有效值
cases = {
    "all_nan": np.full(10, np.nan),
    "no_nan": np.arange(10.0),
    "single_valid": np.array([np.nan, np.nan, 5.0, np.nan, np.nan]),
}
for name, arr in cases.items():
    print(f"  边界 {name}: OK -> {_fillmissing_nearest_1d(arr)}", flush=True)

# ---------- 2) 整图端到端 ----------
_PID = os.getpid()
_stop = threading.Event()
_peak = [0.0]


def _rss():
    with open(f"/proc/{_PID}/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024 / 1024
    return 0.0


def _watch():
    while not _stop.is_set():
        c = _rss()
        _peak[0] = max(_peak[0], c)
        if c > 20:
            print(f"  !!! RSS {c:.1f}GB 终止", flush=True)
            os._exit(9)
        time.sleep(0.2)


threading.Thread(target=_watch, daemon=True).start()

from data_io import imread  # noqa: E402
from lut_gpu import lut3d_xyz2rgbKDitp1  # noqa: E402
from rgb2xyz_lut_xyz2rgb_gpu import ForwardLutRGB2XYZ, INV_LUT_FILE  # noqa: E402

p = "/root/autodl-tmp/emma_thesis/dataset700/2.LDS/neutral_front/neutral_front/003_03.jpg"
img = imread(p)
fwd = ForwardLutRGB2XYZ()
xyz = fwd(img).reshape(-1, 3)
print(f"\n=== [2] 整图往返 ({img.shape[1]}x{img.shape[0]}) ===", flush=True)
t0 = time.time()
rgb_out, oog = lut3d_xyz2rgbKDitp1(xyz, datafile=str(INV_LUT_FILE), dedup_mode="fast", device="cuda")
dt = time.time() - t0
out8 = np.clip(np.floor(rgb_out.reshape(img.shape)), 0, 255).astype(np.uint8)
diff = np.abs(out8.astype(np.int16) - img.astype(np.int16))
print(f"  耗时 {dt:.2f}s  oog={oog:.4f}  峰值RSS {_peak[0]:.2f}GB", flush=True)
print(f"  往返像素差: mean={diff.mean():.2f} max={diff.max()} (0~255)", flush=True)
print(f"  输出 NaN/Inf: {int((~np.isfinite(rgb_out)).sum())}", flush=True)
_stop.set()
