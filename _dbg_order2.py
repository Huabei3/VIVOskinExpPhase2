# -*- coding: utf-8 -*-
"""用 indices 精确重建 9^3 立方，并验证 RGB->Lab 的物理正确性。"""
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

# 按 indices 填入 3D 数组（列主序扁平索引 -> (i,j,k)）
lutL = np.zeros((C, C, C)); lutA = np.zeros((C, C, C)); lutB = np.zeros((C, C, C))
for row, idx1 in enumerate(indices):
    p = int(idx1) - 1
    i, j, k = p % C, (p // C) % C, p // (C * C)
    lutL[i, j, k], lutA[i, j, k], lutB[i, j, k] = lablut[row]

print("=== 用 indices 重建后各角点 Lab ===")
for r, g, b in [(0, 0, 0), (8, 8, 8), (8, 0, 0), (0, 8, 0), (0, 0, 8), (8, 8, 0), (0, 8, 8), (8, 0, 8)]:
    print(f"  RGB=({ch[r]:3.0f},{ch[g]:3.0f},{ch[b]:3.0f})  Lab=({lutL[r,g,b]:7.3f},{lutA[r,g,b]:8.3f},{lutB[r,g,b]:8.3f})")

print("\n=== 灰阶链 (i,i,i) 的 L，应单调递增 ===")
grayL = np.array([lutL[i, i, i] for i in range(C)])
print(" ", grayL.round(3))
print("  单调:", bool(np.all(np.diff(grayL) > 0)))

print("\n=== 亮度排序检验：Y = 0.2126R+0.7152G+0.0722B ===")
rr, gg, bb = np.meshgrid(ch, ch, ch, indexing="ij")
Y = 0.2126 * rr + 0.7152 * gg + 0.0722 * bb
print("  corr(Y, L) =", np.corrcoef(Y.ravel(), lutL.ravel())[0, 1])

print("\n=== 对比：原脚本的 order='F' 直接 reshape（错误方式）===")
F = lablut[:, 0].reshape(C, C, C, order="F")
print("  F[1,0,0] =", round(F[1, 0, 0], 3), " (应为 R 通道 +32 对应的 L，约 6.8)")
print("  修正后[1,0,0] =", round(lutL[1, 0, 0], 3))

# 同时验证 "R 变亮 -> a 变正"  等
print("\n=== 通道方向验证 (R/G/B 加到 255，其余 0) ===")
for name, (r, g, b) in (("R", (8, 0, 0)), ("G", (0, 8, 0)), ("B", (0, 0, 8))):
    print(f"  {name}: Lab=({lutL[r,g,b]:7.2f},{lutA[r,g,b]:8.2f},{lutB[r,g,b]:8.2f})")
print("  期望: R->a>0, G->b>0 & a>0, B->b<0")
