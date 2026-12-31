#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""由两期 1 m DEM 渲染汇报用三维地形图（输出到 docs/paper_cahsr/ppt_assets/，不入库）。

  hero.png       2021 年地形 + 挖填着色 + 约束TIN网格，深色，封面与封底
  site_2019.png  施工前（与 site_2021 同一视角）
  site_2021.png  竣工后，叠加挖填着色
竖向夸大 2.5 倍，仅用于展示。依赖 numba。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from matplotlib.path import Path as MplPath
from numba import njit
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates, zoom
from scipy.spatial import Delaunay

CAHSR = Path(__file__).resolve().parents[1] / "docs" / "paper_cahsr"
OUT = CAHSR / "ppt_assets"
UP = 4  # 纹理每米像素数
EXAG = 2.5


@njit(cache=False)
def march(tex, hgt, W, H, cam, yaw, pitch, f, dmax, step, bg):
    """逐列由近及远步进的高度场渲染。"""
    img = np.empty((H, W, 3), np.float32)
    img[:, :] = bg
    ny, nx = hgt.shape
    cy, sy, tp = math.cos(yaw), math.sin(yaw), math.tan(pitch)
    for c in range(W):
        u = (c - W / 2) / f
        ybuf = H
        d = 60.0
        while d < dmax and ybuf > 0:
            # 地面上的水平方向；d 为沿视线的水平前向距离
            e = cam[0] + d * cy + u * d * sy
            n = cam[1] + d * sy - u * d * cy
            i, j = n * UP, e * UP
            if 0 <= i < ny - 1 and 0 <= j < nx - 1:
                i0, j0 = int(i), int(j)
                a, b = i - i0, j - j0
                h = (hgt[i0, j0] * (1 - a) + hgt[i0 + 1, j0] * a) * (1 - b) + (hgt[i0, j0 + 1] * (1 - a) + hgt[i0 + 1, j0 + 1] * a) * b
                dz = h - cam[2]
                r = int(H / 2 - f * (dz / d - tp))  # 移轴投影，竖线保持竖直
                if r < ybuf:
                    for k in range(3):
                        v = (tex[i0, j0, k] * (1 - a) + tex[i0 + 1, j0, k] * a) * (1 - b) + (tex[i0, j0 + 1, k] * (1 - a) + tex[i0 + 1, j0 + 1, k] * a) * b
                        for q in range(max(r, 0), ybuf):
                            img[q, c, k] = v
                    ybuf = max(r, 0)
            d += step * (0.5 + d / 900.0)
    return img


def rgb(h: str) -> np.ndarray:
    return np.array([int(h[k:k + 2], 16) for k in (0, 2, 4)], np.float32) / 255


def shade(z: np.ndarray, az: float = 300, alt: float = 32, ex: float = 3.0) -> np.ndarray:
    gy, gx = np.gradient(z * ex, 1 / UP)
    a, l = math.radians(90 - az), math.radians(alt)
    n = np.sqrt(gx ** 2 + gy ** 2 + 1)
    return np.clip((-gx * math.cos(l) * math.cos(a) - gy * math.cos(l) * math.sin(a) + math.sin(l)) / n, 0, 1)


def mesh_layer(shape, o) -> np.ndarray:
    """约束TIN边线栅格化为 0～1 覆盖度。"""
    p = json.loads((CAHSR / "public_data" / "cahsr_case1b.tinproj.json").read_text(encoding="utf-8"))
    xy = np.array([[q["x"] - o[0], q["y"] - o[1]] for q in p["points"]])
    ring = MplPath(np.array(p["boundary"]) - o)
    tri = Delaunay(xy).simplices
    tri = tri[ring.contains_points(xy[tri].mean(1))]
    edges = np.unique(np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1), axis=0)
    lay = np.zeros(shape, np.float32)
    for a, b in edges:
        n = int(np.hypot(*(xy[a] - xy[b])) * UP * 1.6) + 2
        t = np.linspace(0, 1, n)[:, None]
        q = ((xy[a] * (1 - t) + xy[b] * t) * UP).astype(int)
        ok = (q[:, 0] >= 0) & (q[:, 0] < shape[1]) & (q[:, 1] >= 0) & (q[:, 1] < shape[0])
        lay[q[ok, 1], q[ok, 0]] = 1
    return np.clip(gaussian_filter(lay, 0.75) * 2.2, 0, 1)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    d = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    o = np.array([d["xs"][0], d["ys"][0]], float)
    z0, z1 = (d[k].astype(float) for k in ("z2019", "z2021_aligned"))
    base = np.median(z0)
    up = lambda a: zoom(gaussian_filter(a, 0.6), UP, order=1).astype(np.float32)
    Z0, Z1 = up(z0 - base), up(z1 - base)
    h = up(np.where(np.abs(d["h_cut_pos"]) > 0.25, d["h_cut_pos"], 0).astype(float))
    ny, nx = Z1.shape
    ring = MplPath(np.array(json.loads((CAHSR / "public_data" / "cahsr_case1b.tinproj.json").read_text(encoding="utf-8"))["boundary"]) - o)
    gx, gy = np.meshgrid(np.arange(z1.shape[1]), np.arange(z1.shape[0]))
    inside = ring.contains_points(np.c_[gx.ravel(), gy.ravel()], radius=1.0).reshape(z1.shape).astype(float)
    h *= np.clip(zoom(inside, UP, order=1), 0, 1).astype(np.float32)  # 只给工况1B范围着色
    mesh = mesh_layer((ny, nx), o)
    ii, jj = np.mgrid[0:ny, 0:nx]
    edge = np.minimum(np.minimum(ii, ny - ii), np.minimum(jj, nx - jj)) / UP

    def tint(col, amount, target):
        return col * (1 - amount[..., None]) + target * amount[..., None]

    def render(tex, Zs, bg, name, cam, look, f, W=3840, H=2160, out=1920, post=None):
        v = np.array(look, float) - cam
        img = march(tex.astype(np.float32), (Zs * EXAG).astype(np.float32), W, H, np.array(cam, float),
                    math.atan2(v[1], v[0]), math.atan2(v[2], math.hypot(v[0], v[1])), f, 1700.0, 0.22, bg)
        im = Image.fromarray((np.clip(post(img) if post else img, 0, 1) * 255).astype(np.uint8))
        im.resize((out, out * H // W), Image.LANCZOS).save(OUT / name)
        print(name)

    # ---- 封面（深色）
    bg = rgb("10282C")
    s = shade(Z1)[..., None]
    col = rgb("1B4247") * (0.35 + 1.15 * s)
    cut, fill = np.clip(h / 3.5, 0, 1), np.clip(-h / 5.0, 0, 1)
    lit = 0.35 + 1.05 * s
    col = tint(col, cut ** 0.6 * 0.95, rgb("F0873C") * lit)
    col = tint(col, fill ** 0.6 * 0.95, rgb("2BC4B0") * lit)
    col = tint(col, mesh * 0.55, rgb("F4FFFC"))
    fog = np.clip(1 - edge / 130, 0, 1) ** 1.3
    col = tint(col, fog, bg)

    def fade(img):  # 底部渐隐，给标题留位置
        t = np.linspace(0, 1, img.shape[0])[:, None, None]
        k = np.clip((t - 0.52) / 0.26, 0, 1)
        k = k * k * (3 - 2 * k) * 0.96
        return img * (1 - k) + bg * k

    render(col, Z1, bg, "hero.png", (150, -330, 330), (384, 135, 0), 3320, out=2560, post=fade)

    # ---- 前后对比（浅色）
    white = rgb("FFFFFF")
    for Zs, name, with_h in ((Z0, "site_2019.png", False), (Z1, "site_2021.png", True)):
        s = shade(Zs)[..., None]
        c = rgb("DDE3E1") * (0.45 + 0.95 * s)
        if with_h:
            lit = 0.45 + 0.95 * s
            c = tint(c, cut ** 0.6 * 0.85, rgb("D9715E") * lit)
            c = tint(c, fill ** 0.6 * 0.85, rgb("5B97C4") * lit)
        c = tint(c, np.clip(1 - edge / 45, 0, 1), white)
        render(c, Zs, white, name, (170, -420, 440), (420, 185, 0), 3000, W=3200, H=1800, out=1800)


if __name__ == "__main__":
    main()
