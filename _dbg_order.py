# -*- coding: utf-8 -*-
"""精确判定 lablut 的 reshape 顺序与 meshgrid 轴映射。"""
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
XYZ9 = np.asarray(d["XYZ9"], dtype=np.float64)
C = int(np.asarray(d["cubeL"]).ravel()[0])
print("C =", C, "lablut", lablut.shape, "indices", indices.shape, "XYZ9", XYZ9.shape)
print("indices 前 10:", indices[:10], " 是否 1..729:", bool(np.array_equal(np.sort(indices), np.arange(1, C**3 + 1))))

# 用"已知物理量"判定：Lab 的 L 随亮度单调。看 lablut 相邻行的 L 差分模式
print("\nlablut[:6]:\n", lablut[:6])
print("\nlablut 首列(L)前20:", lablut[:20, 0].round(3))

# 检验假设 A：indices 给出真实的 (r,g,b) 网格位置
print("\n=== 假设 A: lablut 行 = indices 指定的 1-based 网格位置 ===")
# MATLAB: indices 若来自 find / 或 reshape 顺序，则 (i-1) 在 列主序 下 -> (r,g,b)
# 先试 列主序 (F): idx-1 -> i=idx%C, j=(idx//C)%C, k=idx//C^2
for order in ("F", "C"):
    lutL = lablut[:, 0].reshape(C, C, C, order=order)
    if order == "F":
        # F: 第1个下标变化最快
        for r, g, b in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (8, 8, 8)]:
            print(f"  F lutL[{r},{g},{b}] = {lutL[r, g, b]:.3f}")
    else:
        for r, g, b in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (8, 8, 8)]:
            print(f"  C lutL[{r},{g},{b}] = {lutL[r, g, b]:.3f}")

# 用 indices 反查：找到 lablut 中 L 最大/最小的行号
i_max = int(np.argmax(lablut[:, 0]))
i_min = int(np.argmin(lablut[:, 0]))
print(f"\nL 最大行号={i_max} (indices={indices[i_max]}), L 最小行号={i_min} (indices={indices[i_min]})")

# 假设：indices-1 按 F 序解码成 (r,g,b) 后，L 应由亮度加权 (0.2126r+0.7152g+0.0722b) 决定
ch = np.round(np.linspace(0, 255, C))
def decode_F(idx0, C):
    i = idx0 % C
    j = (idx0 // C) % C
    k = idx0 // (C * C)
    return i, j, k
def decode_C(idx0, C):
    k = idx0 % C
    j = (idx0 // C) % C
    i = idx0 // (C * C)
    return i, j, k

for name, dec in (("F", decode_F), ("C", decode_C)):
    rgb_from_idx = np.array([ch[list(dec(int(v) - 1, C))] for v in indices], dtype=np.float64)
    lum = 0.2126 * rgb_from_idx[:, 0] + 0.7152 * rgb_from_idx[:, 1] + 0.0722 * rgb_from_idx[:, 2]
    corr = np.corrcoef(lum, lablut[:, 0])[0, 1]
    print(f"假设 indices 按 {name} 解码 -> L 与亮度的相关系数 = {corr:.5f}")

# 另一假设：lablut 行顺序就是 F 序，与 indices 无关
for name in ("F", "C"):
    pos = np.arange(C**3)
    rgb_from_pos = np.array([ch[list((decode_F if name == "F" else decode_C)(p, C))] for p in pos])
    lum = 0.2126 * rgb_from_pos[:, 0] + 0.7152 * rgb_from_pos[:, 1] + 0.0722 * rgb_from_pos[:, 2]
    print(f"假设行序本身按 {name} 解码 -> L 与亮度相关系数 = {np.corrcoef(lum, lablut[:, 0])[0, 1]:.5f}")
