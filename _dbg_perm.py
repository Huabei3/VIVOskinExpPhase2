# -*- coding: utf-8 -*-
"""穷举 reshape 顺序 x 轴置换，以 sRGB 物理（纯R/G/B 的 Lab 符号）为判据找出正确映射。"""
import itertools
import sys

ROOT = "/root/autodl-tmp/render_code/I_render_stimuli_python"
sys.path.insert(0, ROOT)
for _m in ("data_io", "color_utils", "lut_gpu", "rgb2xyz_lut_xyz2rgb_gpu"):
    sys.modules.pop(_m, None)

import numpy as np  # noqa: E402
from data_io import load_mat  # noqa: E402
from rgb2xyz_lut_xyz2rgb_gpu import FWD_LUT_FILE  # noqa: E402

d = load_mat(FWD_LUT_FILE)
lablut = np.asarray(d["lablut"], dtype=np.float64)
indices = np.asarray(d["indices"], dtype=np.int64).ravel()
C = int(np.asarray(d["cubeL"]).ravel()[0])
ch = np.round(np.linspace(0, 255, C))
N = C - 1

# sRGB 参考 Lab（D65），用标准公式算，作为判据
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

ref = {name: srgb_to_lab(np.array(v, dtype=float))
       for name, v in (("R", [1, 0, 0]), ("G", [0, 1, 0]), ("B", [0, 0, 1]),
                       ("W", [1, 1, 1]), ("K", [0, 0, 0]),
                       ("C", [0, 1, 1]), ("M", [1, 0, 1]), ("Y", [1, 1, 0]))}
print("=== sRGB 参考 Lab ===")
for k, v in ref.items():
    print(f"  {k}: {v.round(2)}")

print("\n=== 穷举：(是否用 indices) x reshape顺序 x 轴置换 ===")
results = []
for use_idx in (True, False):
    for order in ("F", "C"):
        for perm in itertools.permutations(range(3)):
            cube = np.zeros((C, C, C, 3))
            for row, (L, A, B) in enumerate(lablut):
                if use_idx:
                    p = int(indices[row]) - 1
                else:
                    p = row
                if order == "F":
                    ijk = [p % C, (p // C) % C, p // (C * C)]
                else:
                    ijk = [p // (C * C), (p // C) % C, p % C]
                # perm: 3D 索引的第 n 位对应 RGB 的第 perm[n] 个通道
                key = [0, 0, 0]
                for n in range(3):
                    key[perm[n]] = ijk[n]
                cube[key[0], key[1], key[2]] = (L, A, B)
            # 打分：与 sRGB 参考 Lab 的平均绝对误差（角点）
            errs = []
            for name, (r, g, b) in (("R", (N, 0, 0)), ("G", (0, N, 0)), ("B", (0, 0, N)),
                                    ("W", (N, N, N)), ("K", (0, 0, 0)),
                                    ("C", (0, N, N)), ("M", (N, 0, N)), ("Y", (N, N, 0))):
                errs.append(np.abs(cube[r, g, b] - ref[name]).mean())
            results.append((np.mean(errs), np.max(errs), use_idx, order, perm))

results.sort()
print(f"{'meanErr':>9} {'maxErr':>9}  use_idx  order  perm")
for r in results[:8]:
    print(f"{r[0]:9.2f} {r[1]:9.2f}  {str(r[2]):7}  {r[3]:5}  {r[4]}")

best = results[0]
print(f"\n最佳组合: use_idx={best[2]}, order={best[3]}, perm={best[4]}, meanErr={best[0]:.2f}, maxErr={best[1]:.2f}")
