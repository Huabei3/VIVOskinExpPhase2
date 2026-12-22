# -*- coding: utf-8 -*-
r"""rgb2xyz_lut_xyz2rgb_gpu.py — 对 dataset700 图片做「设备色彩往返」：rgb -> xyz -> rgb。

管线（严格复用 I_render_stimuli_python 既有实现，不另起语义）：
  1) rgb2xyz  : 正向设备 LUT  lut3d_rgb2xyz1.m 的 Python 等价实现
                 （datai_ipv30_phase2_3.mat 的 lablut 9^3 立方，trilinear 插值 -> Lab
                   -> lab2xyz2(..., 'user', XYZw)，XYZ 为显示器绝对量纲）
                 输入 RGB 取像素原值 0~255（与 MATLAB lut3d_rgb2xyz1 的 meshgrid(0,255,cubeL) 对齐）
  2) xyz2rgb  : 逆向设备 LUT  lut3d_xyz2rgbKDitp1.m 的 Python 等价实现
                 = lut_gpu.lut3d_xyz2rgbKDitp1(XYZ, data_ipv30_phase2_3.mat)
                 内部自动 xyz2lab(xyz, 'user', wd65_scaled) 并做 8 最近邻 KNN +
                 距离倒数加权，KNN 走 CUDA（torch.cdist + topk(8)，float64）

注意两个 mat 文件的区别（少一个 i 就是另一个方向）：
  datai_ipv30_phase2_3.mat -> 正向（lablut/XYZw/method），rgb -> xyz
  data_ipv30_phase2_3.mat  -> 逆向（P_labs/rgb/XYZw），xyz -> rgb

与 main_i_gpu.py 的关系：
  main_i_gpu.py 只做「xyz -> rgb」这一步（渲染链路里 XYZ 来自 original_image_XYZ）；
  本脚本在其前面补上「rgb -> xyz」，使整个链路变为可对任意普通图片使用的自洽往返，
  且 xyz2rgb 完全沿用 main_i_gpu.py 的 handle 约定（LUT_type='phase2' + dedup_mode + device='cuda'）。

用法:
  python rgb2xyz_lut_xyz2rgb_gpu.py                        # 处理 dataset700 全部图片
  python rgb2xyz_lut_xyz2rgb_gpu.py --limit 5              # 先跑 5 张做冒烟
  python rgb2xyz_lut_xyz2rgb_gpu.py --subsets 2.LDS        # 只跑 2.LDS
  python rgb2xyz_lut_xyz2rgb_gpu.py --dedup-mode matlab    # 1:1 对齐 MATLAB uniquetol（慢）
  python rgb2xyz_lut_xyz2rgb_gpu.py --save-xyz             # 额外落盘中间 XYZ（.npy）
  python rgb2xyz_lut_xyz2rgb_gpu.py --no-force             # 跳过已存在的输出
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import cv2
import torch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from color_utils import lab2xyz2                      # noqa: E402
from data_io import imread, im2double, load_mat       # noqa: E402
from lut_gpu import lut3d_xyz2rgbKDitp1               # noqa: E402

PROJ = ROOT.parent                                   # /root/autodl-tmp/render_code
DISPLAY_MODEL = PROJ / "A_characterization" / "display_model"
# 逆向 LUT（xyz -> rgb）：P_labs / rgb / XYZw，供 lut3d_xyz2rgbKDitp1 使用，
# 与 main_i.py 的 LUT_type='phase2' 一致
INV_LUT_FILE = DISPLAY_MODEL / "data_ipv30_phase2_3.mat"
# 正向 LUT（rgb -> xyz）：lablut / XYZw / method，供 lut3d_rgb2xyz1 使用
FWD_LUT_FILE = DISPLAY_MODEL / "datai_ipv30_phase2_3.mat"
LUT_TYPE = "phase2"

DEFAULT_DATASET = Path("/root/autodl-tmp/emma_thesis/dataset700")
DEFAULT_OUT = Path("/root/autodl-tmp/emma_thesis/dataset700_roundtrip")


# ---------------------------------------------------------------------------
# 正向 LUT：lut3d_rgb2xyz1.m 等价实现（rgb -> xyz）
# ---------------------------------------------------------------------------
class ForwardLutRGB2XYZ:
    """MATLAB `lut3d_rgb2xyz1(RGB, datai_file)` 的 Python 等价实现。

    对应 MATLAB 源码:
        load(datai_file);
        [m,j,k] = meshgrid(linspace(0,255,cubeL));
        lutL/lutA/lutB = reshape(lablut(:,1..3), cubeL,cubeL,cubeL);
        P = interp3(m,j,k,lut, RGB(:,1),RGB(:,2),RGB(:,3), method);
        XYZ = lab2xyz2(P, 'user', XYZw);

    语义确认（2026-12-10 对 datai_ipv30_phase2_3.mat 逐项探测 + sRGB 物理校验）:
      - cubeL = 9，网格通道 = round(linspace(0,255,9)) = [0 32 64 96 128 159 191 223 255]
      - 关键: lablut 的 729 行不是按网格顺序排列的，必须用同文件的 indices 字段还原位置。
        indices 为 1..729 的列主序(C 序/行优先)扁平索引：
          i = (indices-1) // C^2 ; j = ((indices-1)//C) % C ; k = (indices-1) % C
        其中 (i,j,k) 依次对应 (R,G,B) 网格下标。
      - 校验依据: 还原后纯红 (255,0,0) -> Lab(53.26, 87.77, 91.14)，纯绿 -> b>0，
        纯蓝 -> b<0，与 sRGB 物理方向一致；白色角点 (255,255,255) -> XYZ 恰等于 XYZw。
        直接 lablut.reshape(order='F'/'C') 会打乱通道，纯红会得到 b<0 的错误结果。
    """

    def __init__(self, path: Path = FWD_LUT_FILE):
        d = load_mat(path)
        self.cubeL = int(np.asarray(d["cubeL"]).ravel()[0])
        self.method = str(np.asarray(d["method"]).ravel()[0]) if "method" in d else "linear"
        self.XYZw = np.asarray(d["XYZw"], dtype=np.float64).reshape(1, 3)
        lablut = np.asarray(d["lablut"], dtype=np.float64)          # (cubeL^3, 3)

        C = self.cubeL
        n_expected = C ** 3
        if lablut.shape != (n_expected, 3):
            raise ValueError(f"lablut shape {lablut.shape} != ({n_expected}, 3)")

        # ---- 按 indices 还原 9^3 立方（lablut 行序不等于网格顺序）----
        cube = np.zeros((n_expected, 3), dtype=np.float64)
        if "indices" in d:
            idx1 = np.asarray(d["indices"], dtype=np.int64).ravel()      # 1-based 扁平索引
            if idx1.size != lablut.shape[0]:
                raise ValueError(f"indices size {idx1.size} != lablut rows {lablut.shape[0]}")
            pos = idx1 - 1                                               # 0-based
            if pos.min() < 0 or pos.max() >= n_expected:
                raise ValueError("indices 越界，不是合法的 1..cubeL^3 排列")
            cube[pos] = lablut                                           # C 序扁平索引 -> 网格
        else:
            cube[:] = lablut

        # 扁平索引按 C 序解释: i=(p)//C^2 (R), j=((p)//C)%C (G), k=p%C (B)
        # reshape 默认 order='C' 的第 1/2/3 维正好是 (i,j,k) -> (R,G,B)
        cube3 = cube.reshape(C, C, C, 3)
        self.lutL = cube3[:, :, :, 0].copy()
        self.lutA = cube3[:, :, :, 1].copy()
        self.lutB = cube3[:, :, :, 2].copy()
        self.grid = np.round(np.linspace(0.0, 255.0, C))            # 网格点（0~255 原始量纲）
        self._interps = self._build_interps()

        if self.method != "linear":
            print(f"[WARN] LUT method='{self.method}'，当前实现按 trilinear(linear) 处理")

    def _build_interps(self):
        """优先 scipy RegularGridInterpolator（等价 MATLAB griddedInterpolant linear）。"""
        try:
            from scipy.interpolate import RegularGridInterpolator
        except ImportError:                                        # pragma: no cover
            return None
        g = self.grid
        return [
            RegularGridInterpolator((g, g, g), arr, method="linear", bounds_error=False,
                                    fill_value=None)               # fill_value=None = 外插
            for arr in (self.lutL, self.lutA, self.lutB)
        ]

    def _trilinear_numpy(self, rgb: np.ndarray) -> np.ndarray:
        """纯 numpy trilinear 兜底（scipy 不可用时）。rgb: (M,3) 0~255。"""
        g = self.grid
        C = self.cubeL
        out = np.empty((rgb.shape[0], 3), dtype=np.float64)
        for c, lut in enumerate((self.lutL, self.lutA, self.lutB)):
            pos = np.empty_like(rgb)
            for ch in range(3):
                idx = np.clip(np.searchsorted(g, rgb[:, ch], side="right") - 1, 0, C - 2)
                pos[:, ch] = idx
            p0 = pos.astype(np.int64)
            t = (rgb - g[p0]) / (g[p0 + 1] - g[p0])
            i0, j0, k0 = p0[:, 0], p0[:, 1], p0[:, 2]
            i1, j1, k1 = i0 + 1, j0 + 1, k0 + 1
            tx, ty, tz = t[:, 0], t[:, 1], t[:, 2]
            c000 = lut[i0, j0, k0]
            c100 = lut[i1, j0, k0]
            c010 = lut[i0, j1, k0]
            c110 = lut[i1, j1, k0]
            c001 = lut[i0, j0, k1]
            c101 = lut[i1, j0, k1]
            c011 = lut[i0, j1, k1]
            c111 = lut[i1, j1, k1]
            c00 = c000 * (1 - tx) + c100 * tx
            c10 = c010 * (1 - tx) + c110 * tx
            c01 = c001 * (1 - tx) + c101 * tx
            c11 = c011 * (1 - tx) + c111 * tx
            c0 = c00 * (1 - ty) + c10 * ty
            c1 = c01 * (1 - ty) + c11 * ty
            out[:, c] = c0 * (1 - tz) + c1 * tz
        return out

    def rgb2lab(self, rgb: np.ndarray) -> np.ndarray:
        rgb = np.asarray(rgb, dtype=np.float64).reshape(-1, 3)
        if self._interps is not None:
            L = self._interps[0](rgb)
            A = self._interps[1](rgb)
            B = self._interps[2](rgb)
            return np.column_stack([L, A, B])
        return self._trilinear_numpy(rgb)

    def __call__(self, rgb: np.ndarray) -> np.ndarray:
        """rgb (M,3) 或 (H,W,3)，取值 0~255 -> xyz (M,3) 或 (H,W,3)，显示器绝对量纲。"""
        arr = np.asarray(rgb, dtype=np.float64)
        shape = arr.shape
        lab = self.rgb2lab(arr.reshape(-1, 3))
        xyz = lab2xyz2(lab, "user", self.XYZw)                      # 与 MATLAB 相同：用 XYZw 做白点
        return xyz.reshape(shape)


# ---------------------------------------------------------------------------
# 单图往返
# ---------------------------------------------------------------------------
def roundtrip_one(img_path: Path, fwd: ForwardLutRGB2XYZ, out_path: Path,
                  dedup_mode: str = "fast", device: str = "cuda",
                  save_xyz: bool = False, quality: int = 95) -> dict:
    """读图 -> rgb2xyz -> xyz2rgb -> 存 jpg。返回统计 dict。"""
    t0 = time.time()
    img_u8 = imread(str(img_path))                    # 与 MATLAB imread 一致（cv2 解码）
    if img_u8.ndim == 2:                              # 灰度图 -> 复制成 3 通道
        img_u8 = np.stack([img_u8] * 3, axis=-1)
    if img_u8.shape[-1] == 4:                         # 带 alpha -> 丢弃
        img_u8 = img_u8[..., :3]
    rgb_u8 = img_u8.astype(np.uint8)
    H, W = rgb_u8.shape[:2]

    # ---- 1) rgb -> xyz（正向设备 LUT，MATLAB lut3d_rgb2xyz1 语义：输入 0~255 原始值）----
    t1 = time.time()
    xyz = fwd(rgb_u8)                                 # (H,W,3)，显示器绝对量纲
    t_fwd = time.time() - t1

    # ---- 2) xyz -> rgb（逆向设备 LUT，等价 lut_gpu.lut3d_xyz2rgbKDitp1）----
    t2 = time.time()
    rgb_out, oog = lut3d_xyz2rgbKDitp1(xyz.reshape(-1, 3), datafile=str(INV_LUT_FILE),
                                       dedup_mode=dedup_mode, device=device)
    t_inv = time.time() - t2

    # ---- 3) 落盘（与 main_i.py 相同：floor(x*255+0.5) + clip）----
    out8 = np.clip(np.floor(rgb_out.reshape(H, W, 3) / 255.0 * 255.0 + 0.5), 0, 255).astype(np.uint8)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), cv2.cvtColor(out8, cv2.COLOR_RGB2BGR),
                [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])

    if save_xyz:
        np.save(out_path.with_suffix(".xyz.npy"), xyz.astype(np.float32))

    # 往返误差（sRGB 空间直接像素差，仅作 sanity check）
    diff = np.abs(out8.astype(np.int16) - rgb_u8.astype(np.int16))
    return {
        "path": str(img_path), "H": H, "W": W,
        "out_of_gamut_ratio": float(oog),
        "mean_abs_diff": float(diff.mean()),
        "max_abs_diff": int(diff.max()),
        "t_fwd_s": t_fwd, "t_inv_s": t_inv, "t_total_s": time.time() - t0,
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(
        description="dataset700 设备色彩往返：rgb -> xyz（正向 LUT）-> rgb（逆向 LUT, GPU）")
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="dataset700 根目录")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="输出根目录")
    ap.add_argument("--subsets", nargs="*", default=None,
                    help="只处理指定一级子目录，如 1.CFD 2.LDS；默认全部")
    ap.add_argument("--limit", type=int, default=None, help="只处理前 N 张（冒烟用）")
    ap.add_argument("--dedup-mode", choices=["matlab", "fast", "none"], default="fast",
                    help="逆向 LUT 去重语义，默认 fast（与 main_i_gpu.py 一致）")
    ap.add_argument("--device", default="cuda", help="逆向 LUT KNN 设备，默认 cuda")
    ap.add_argument("--quality", type=int, default=95, help="输出 JPEG quality，默认 95")
    ap.add_argument("--save-xyz", action="store_true", help="额外保存中间 XYZ（.xyz.npy）")
    ap.add_argument("--no-force", action="store_true", help="跳过已存在的输出文件")
    ap.add_argument("--save-csv", action="store_true", help="把逐图统计写到 out/manifest.csv")
    ap.add_argument("--dry-run", action="store_true", help="只列出将处理的图片")
    args = ap.parse_args()

    if args.device.startswith("cuda") and not torch.cuda.is_available():
        raise SystemExit("ERROR: 无可用的 CUDA，请改用 --device cpu")
    if torch.cuda.is_available():
        print(f"[rgb2xyz_lut_xyz2rgb_gpu] device: CUDA ({torch.cuda.get_device_name(0)})")
    print(f"[rgb2xyz_lut_xyz2rgb_gpu] 正向 LUT: {FWD_LUT_FILE}")
    print(f"[rgb2xyz_lut_xyz2rgb_gpu] 逆向 LUT: {INV_LUT_FILE}")

    t_load = time.time()
    fwd = ForwardLutRGB2XYZ()
    print(f"[rgb2xyz_lut_xyz2rgb_gpu] 正向 LUT 已加载: cubeL={fwd.cubeL}, method={fwd.method}, "
          f"XYZw={fwd.XYZw.ravel()}, 网格={fwd.grid.astype(int).tolist()}  "
          f"({time.time() - t_load:.2f}s)")

    # ---- 枚举图片 ----
    root = args.dataset.resolve()
    if not root.is_dir():
        raise SystemExit(f"ERROR: dataset 不存在: {root}")
    if args.subsets:
        base_dirs = [root / s for s in args.subsets]
    else:
        base_dirs = sorted([p for p in root.iterdir() if p.is_dir()])
    images: list[Path] = []
    for bd in base_dirs:
        if not bd.is_dir():
            print(f"[WARN] 跳过不存在的目录: {bd}")
            continue
        images.extend(sorted([p for p in bd.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg")]))
    if args.limit:
        images = images[:args.limit]
    print(f"[rgb2xyz_lut_xyz2rgb_gpu] 待处理图片: {len(images)} 张 -> {args.out}")

    if args.dry_run:
        for p in images[:30]:
            print("  ", p.relative_to(root))
        if len(images) > 30:
            print(f"   ... 共 {len(images)} 张")
        return

    # ---- 逐图处理（统一 batch 1，逐图计时）----
    rows: list[dict] = []
    n_done = n_skip = n_fail = 0
    t_all = time.time()
    for i, p in enumerate(images, 1):
        out_path = args.out / p.relative_to(root)
        if args.no_force and out_path.exists():
            n_skip += 1
            continue
        try:
            st = roundtrip_one(p, fwd, out_path, dedup_mode=args.dedup_mode,
                               device=args.device, save_xyz=args.save_xyz,
                               quality=args.quality)
            rows.append(st)
            n_done += 1
            print(f"  [{i}/{len(images)}] {p.relative_to(root)}  {st['W']}x{st['H']}  "
                  f"dE~mean={st['mean_abs_diff']:.2f}/255  oog={st['out_of_gamut_ratio']:.4f}  "
                  f"fwd={st['t_fwd_s']:.2f}s inv={st['t_inv_s']:.2f}s")
        except Exception as e:                                 # noqa: BLE001
            n_fail += 1
            print(f"  [FAIL] {p.relative_to(root)}: {type(e).__name__}: {e}")

    dt = time.time() - t_all
    print(f"\n[rgb2xyz_lut_xyz2rgb_gpu] 完成: ok={n_done} skip={n_skip} fail={n_fail} "
          f"总耗时 {dt:.1f}s (~{dt / max(n_done, 1):.2f}s/图)")

    if args.save_csv and rows:
        import pandas as pd
        args.out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(args.out / "manifest.csv", index=False, encoding="utf-8-sig")
        print(f"[rgb2xyz_lut_xyz2rgb_gpu] manifest -> {args.out / 'manifest.csv'}")


if __name__ == "__main__":
    main()
