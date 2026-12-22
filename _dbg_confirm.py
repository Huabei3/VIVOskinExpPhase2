# -*- coding: utf-8 -*-
"""确认 use_idx=True / order='C' / perm=(0,1,2) 时角点 Lab 与 sRGB 参考一致。"""
import sys

ROOT = "/root/autodl-tmp/render_code/I_render_stimuli_python"
sys.path.insert(0, ROOT)
for _m in ("data_io", "color_utils", "lut_gpu", "rgb2xyz_lut_xyz2rgb_gpu"):
    sys.modules.pop(_m, None)

import numpy as np  # noqa: E402
from data_io import load_mat  # noqa: E402
from rgb2xyz_lut_xyz2rgb_gpu import FWD_LUT_FILE  # noqa: E402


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


d = load_mat(FWD_LUT_FILE)
lablut = np.asarray(d["lablut"], dtype=np.float64)
indices = np.asarray(d["indices"], dtype=np.int64).ravel()
C = int(np.asarray(d["cubeL"]).ravel()[0])
ch = np.round(np.linspace(0, 255, C))
N = C - 1

cube = np.zeros((C, C, C, 3))
for row, idx1 in enumerate(indices):
    p = int(idx1) - 1
    i = p // (C * C)
    j = (p // C) % C
    k = p % C
    cube[i, j, k] = lablut[row]

print("=== 修正映射（indices -> C 序 -> (r,g,b)）角点 Lab vs sRGB 参考 ===")
for name, (r, g, b), v in (("K", (0, 0, 0), [0, 0, 0]), ("W", (N, N, N), [1, 1, 1]),
                           ("R", (N, 0, 0), [1, 0, 0]), ("G", (0, N, 0), [0, 1, 0]),
                           ("B", (0, 0, N), [0, 0, 1]), ("C", (0, N, N), [0, 1, 1]),
                           ("M", (N, 0, N), [1, 0, 1]), ("Y", (N, N, 0), [1, 1, 0])):
    got = cube[r, g, b]
    ref = srgb_to_lab(np.array(v, dtype=float))
    print(f"  {name}: 实测=({got[0]:7.2f},{got[1]:8.2f},{got[2]:8.2f})   "
          f"sRGB=({ref[0]:7.2f},{ref[1]:8.2f},{ref[2]:8.2f})   dE76={np.linalg.norm(got-ref):6.2f}")

print("\n=== 灰阶 L 单调 ===")
g = np.array([cube[i, i, i, 0] for i in range(C)])
print(" ", g.round(3), "\n  单调:", bool(np.all(np.diff(g) > 0)))

print("\n=== 与 sRGB 平均偏差（显示器本身色偏）===")
allpts = cube.reshape(-1, 3)
ref_all = np.array([srgb_to_lab(np.array([r, g_, b], dtype=float) / 255.0)
                    for r in ch for g_ in ch for b in ch])
print(f"  mean|dLab| = {np.abs(allpts - ref_all).mean():.2f}")
