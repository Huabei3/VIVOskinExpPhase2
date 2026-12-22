# -*- coding: utf-8 -*-
"""验证 rgb2xyz_lut_xyz2rgb_gpu.py 正向 LUT 的正确性。"""
import sys

ROOT = "/root/autodl-tmp/render_code/I_render_stimuli_python"
sys.path.insert(0, ROOT)
for _m in ("data_io", "color_utils", "lut_gpu", "rgb2xyz_lut_xyz2rgb_gpu"):
    sys.modules.pop(_m, None)

import numpy as np  # noqa: E402
from rgb2xyz_lut_xyz2rgb_gpu import ForwardLutRGB2XYZ, FWD_LUT_FILE  # noqa: E402
from data_io import load_mat  # noqa: E402
from color_utils import lab2xyz2, xyz2lab  # noqa: E402


def srgb_to_lab(rgb01):
    M = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    lin = np.where(rgb01 <= 0.04045, rgb01 / 12.92, ((rgb01 + 0.055) / 1.055) ** 2.4)
    xyz = lin @ M.T
    wp = np.array([0.95047, 1.0, 1.08883])
    t = xyz / wp
    f = np.where(t > (6 / 29) ** 3, np.cbrt(t), t / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


print("FWD_LUT_FILE =", FWD_LUT_FILE)
fwd = ForwardLutRGB2XYZ()
C = fwd.cubeL

# ---- 1) 网格点（经 indices 还原后）应精确复现 lablut ----
d = load_mat(FWD_LUT_FILE)
lablut = np.asarray(d["lablut"], dtype=np.float64)
indices = np.asarray(d["indices"], dtype=np.int64).ravel()
chan = fwd.grid
pts, expect = [], []
for row, idx1 in enumerate(indices):
    p = int(idx1) - 1
    i, j, k = p // (C * C), (p // C) % C, p % C
    pts.append([chan[i], chan[j], chan[k]])
    expect.append(lablut[row])
pts = np.array(pts)
expect = np.array(expect)
got = fwd.rgb2lab(pts)
print(f"[1] {C**3} 网格点复现 lablut: max|err| = {np.abs(got - expect).max():.3e}")

# ---- 2) numpy 兜底 vs scipy ----
_bak = fwd._interps
fwd._interps = None
got2 = fwd.rgb2lab(pts)
fwd._interps = _bak
print(f"[2] numpy 兜底 vs scipy: max|err| = {np.abs(got2 - expect).max():.3e}")

# ---- 3) 白色角点 -> XYZw ----
white_xyz = fwd(np.array([[[255.0, 255.0, 255.0]]]))
print(f"[3] (255,255,255) -> XYZ = {white_xyz.ravel().round(4)}")
print(f"    XYZw                  = {fwd.XYZw.ravel().round(4)}")

# ---- 4) sRGB 物理方向 ----
print("[4] 纯色 Lab 与 sRGB 参考对比:")
for name, v in (("R", [255, 0, 0]), ("G", [0, 255, 0]), ("B", [0, 0, 255]), ("W", [255, 255, 255])):
    lab_got = fwd.rgb2lab(np.array([v], dtype=np.float64))[0]
    lab_ref = srgb_to_lab(np.array(v, dtype=np.float64) / 255.0)
    print(f"    {name}: 设备LUT=({lab_got[0]:7.2f},{lab_got[1]:8.2f},{lab_got[2]:8.2f})  "
          f"sRGB=({lab_ref[0]:7.2f},{lab_ref[1]:8.2f},{lab_ref[2]:8.2f})  "
          f"dE76={np.linalg.norm(lab_got - lab_ref):6.2f}")
print("    判据: R 的 a>0, G 的 b>0, B 的 b<0")

# ---- 5) lab->xyz->lab 自洽 ----
rng = np.random.default_rng(0)
rgb_rand = rng.uniform(0, 255, (2000, 3))
lab_rand = fwd.rgb2lab(rgb_rand)
lab_back = xyz2lab(lab2xyz2(lab_rand, "user", fwd.XYZw), "user", fwd.XYZw)
print(f"[5] lab->xyz->lab 自洽: max|err| = {np.abs(lab_back - lab_rand).max():.3e}")

# ---- 6) 灰阶 L 单调 ----
L = fwd.rgb2lab(np.array([[g, g, g] for g in range(0, 256, 15)], dtype=np.float64))[:, 0]
print(f"[6] 灰阶 L 单调递增: {bool(np.all(np.diff(L) > 0))}  L(0)={L[0]:.2f}  L(255)={L[-1]:.2f}")
