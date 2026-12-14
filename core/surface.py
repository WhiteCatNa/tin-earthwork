"""
设计面与 TIN 曲面：斜面设计面、在三角网上任意位置线性插值。
"""
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

import numpy as np
from matplotlib.tri import TrapezoidMapTriFinder, Triangulation
from scipy.spatial import ConvexHull, QhullError, cKDTree

# 退化/共线狭长三角形的相对行列式阈值：高于 IEEE 754 float64 叉积舍入噪声 (~1e-15)
_DEGEN_DET_REL = 1e-14


@dataclass
class PlaneDesign:
    """斜面设计面：H = H0 + ix·(x − X0) + iy·(y − Y0)。

    坡度以 % 计，沿 +X / +Y 方向升高为正（场平常用的“双向坡度”）。
    平面在三角形内是线性的，所以 TIN 法按顶点高差线性插值对斜面仍是精确的。
    """
    x0: float
    y0: float
    h0: float
    slope_x: float = 0.0
    slope_y: float = 0.0

    def elevation(self, x, y):
        return self.h0 + self.slope_x / 100.0 * (x - self.x0) + self.slope_y / 100.0 * (y - self.y0)

    def describe(self) -> str:
        return (
            f"斜面：基准点 ({self.x0:.3f}, {self.y0:.3f}) 高程 {self.h0:.3f} m，"
            f"X 向坡度 {self.slope_x:+.3f}%，Y 向坡度 {self.slope_y:+.3f}%"
        )

    def to_dict(self) -> Dict[str, float]:
        return {"x0": self.x0, "y0": self.y0, "h0": self.h0, "slope_x": self.slope_x, "slope_y": self.slope_y}

    @classmethod
    def from_dict(cls, data: Dict[str, float]) -> "PlaneDesign":
        return cls(
            x0=float(data["x0"]),
            y0=float(data["y0"]),
            h0=float(data["h0"]),
            slope_x=float(data.get("slope_x", 0.0)),
            slope_y=float(data.get("slope_y", 0.0)),
        )


class TinSurface:
    """由三角网定义的分片线性曲面（局部坐标），可在任意位置插值。

    三角网可以是普通 Delaunay，也可以是带特征线的约束三角网；points 中可以有未参与构网的点。
    values 中每个数组与 points 一一对应；网外位置返回 NaN。
    """

    def __init__(self, points: np.ndarray, simplices: np.ndarray, values: Dict[str, np.ndarray]):
        self.points = np.asarray(points, dtype=float).reshape(-1, 2)
        self.simplices = np.asarray(simplices, dtype=np.int64).reshape(-1, 3)
        self.values = {key: np.asarray(value, dtype=float) for key, value in values.items()}
        self._finder = None
        self._finder_built = False
        self._finder_points = None
        self._finder_simplices = None
        self._finder_origin: Optional[np.ndarray] = None
        self._finder_simplex_map: Optional[np.ndarray] = None
        self._fallback_pts: Optional[np.ndarray] = None
        self._fallback_simplices: Optional[np.ndarray] = None
        self._fallback_bboxes: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = None
        self._kdtree = None
        self._kdtree_points = None

    @property
    def triangles_xy(self) -> np.ndarray:
        return self.points[self.simplices]

    def _build_finder(self) -> None:
        """构建局部锚点平移、仅含有效非退化逆时针三角形的定位器，兼容 CGCS2000 大坐标与脏点集。"""
        self._finder_built = True
        self._finder_points = self.points
        self._finder_simplices = self.simplices
        self._finder = None
        self._finder_origin = None
        self._finder_simplex_map = None
        self._fallback_pts = None
        self._fallback_simplices = None
        self._fallback_bboxes = None

        n_pts = len(self.points)
        if not len(self.simplices) or n_pts < 3:
            return
        in_bounds = (self.simplices >= 0).all(axis=1) & (self.simplices < n_pts).all(axis=1)
        distinct = (
            (self.simplices[:, 0] != self.simplices[:, 1])
            & (self.simplices[:, 1] != self.simplices[:, 2])
            & (self.simplices[:, 0] != self.simplices[:, 2])
        )
        cand = np.nonzero(in_bounds & distinct)[0]
        if not len(cand):
            return
        corners = self.points[self.simplices[cand]]
        finite_tri = np.isfinite(corners).all(axis=(1, 2))
        v0 = corners[:, 0]
        e1 = corners[:, 1] - v0
        e2 = corners[:, 2] - v0
        e3 = corners[:, 2] - corners[:, 1]
        det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        scale = np.maximum(
            np.maximum(e1[:, 0] * e1[:, 0] + e1[:, 1] * e1[:, 1], e2[:, 0] * e2[:, 0] + e2[:, 1] * e2[:, 1]),
            e3[:, 0] * e3[:, 0] + e3[:, 1] * e3[:, 1],
        )
        non_degen = finite_tri & np.isfinite(det) & (np.abs(det) > scale * _DEGEN_DET_REL)
        valid_idx = cand[non_degen]
        if not len(valid_idx):
            return

        valid_simplices = self.simplices[valid_idx].copy()
        neg = det[non_degen] < 0.0
        if neg.any():
            c1 = valid_simplices[neg, 1].copy()
            valid_simplices[neg, 1] = valid_simplices[neg, 2]
            valid_simplices[neg, 2] = c1

        used_pts_idx, compact = np.unique(valid_simplices, return_inverse=True)
        compact_simplices = compact.reshape(-1, 3)
        used_pts = self.points[used_pts_idx]
        origin = used_pts.mean(axis=0)
        local_pts = used_pts - origin

        self._finder_origin = origin
        self._finder_simplex_map = valid_idx
        self._fallback_pts = local_pts
        self._fallback_simplices = compact_simplices
        try:
            triangulation = Triangulation(local_pts[:, 0], local_pts[:, 1], compact_simplices)
            self._finder = TrapezoidMapTriFinder(triangulation)
        except (RuntimeError, ValueError):
            self._finder = None

    def _find_triangle_fallback(self, local_xy: np.ndarray) -> np.ndarray:
        """TrapezoidMapTriFinder 对重叠/自交等非标准网报错时的重心兜底定位。"""
        m = len(local_xy)
        out = np.full(m, -1, dtype=np.int64)
        if self._fallback_pts is None or self._fallback_simplices is None or not len(self._fallback_simplices):
            return out
        if self._fallback_bboxes is None:
            tris = self._fallback_pts[self._fallback_simplices]
            self._fallback_bboxes = (
                tris[:, :, 0].min(axis=1),
                tris[:, :, 0].max(axis=1),
                tris[:, :, 1].min(axis=1),
                tris[:, :, 1].max(axis=1),
            )
        xmin, xmax, ymin, ymax = self._fallback_bboxes
        tris = self._fallback_pts[self._fallback_simplices]
        v0 = tris[:, 0]
        e1 = tris[:, 1] - v0
        e2 = tris[:, 2] - v0
        det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        span = max(1.0, float(xmax.max() - xmin.min()), float(ymax.max() - ymin.min()))
        aabb_eps = 1e-9 * span
        bary_eps = 1e-12
        for idx, (qx, qy) in enumerate(local_xy.tolist()):
            cand = np.nonzero(
                (xmin <= qx + aabb_eps)
                & (xmax >= qx - aabb_eps)
                & (ymin <= qy + aabb_eps)
                & (ymax >= qy - aabb_eps)
            )[0]
            if not len(cand):
                continue
            dx = qx - v0[cand, 0]
            dy = qy - v0[cand, 1]
            c_det = det[cand]
            l1 = (dx * e2[cand, 1] - dy * e2[cand, 0]) / c_det
            l2 = (e1[cand, 0] * dy - e1[cand, 1] * dx) / c_det
            l0 = 1.0 - l1 - l2
            hit = np.nonzero((l0 >= -bary_eps) & (l1 >= -bary_eps) & (l2 >= -bary_eps))[0]
            if len(hit):
                out[idx] = int(cand[hit[0]])
        return out

    def find_triangle(self, xy: np.ndarray) -> np.ndarray:
        """每个位置所在三角形的序号，网外为 −1。对任意（非 Delaunay）三角网同样有效。"""
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        if not len(xy):
            return np.empty(0, dtype=np.int64)
        if not len(self.simplices) or len(self.points) < 3:
            return np.full(len(xy), -1, dtype=np.int64)
        finite = np.isfinite(xy[:, 0]) & np.isfinite(xy[:, 1])
        if not finite.any():
            return np.full(len(xy), -1, dtype=np.int64)
        if (
            not self._finder_built
            or self._finder_points is not self.points
            or self._finder_simplices is not self.simplices
        ):
            self._build_finder()
        if self._finder_simplex_map is None or self._finder_origin is None:
            return np.full(len(xy), -1, dtype=np.int64)

        q_local = (xy if finite.all() else xy[finite]) - self._finder_origin
        if self._finder is not None:
            try:
                compact_hit = np.asarray(self._finder(q_local[:, 0], q_local[:, 1]), dtype=np.int64)
            except (RuntimeError, ValueError):
                self._finder = None
                compact_hit = self._find_triangle_fallback(q_local)
        else:
            compact_hit = self._find_triangle_fallback(q_local)

        mapped = np.full(len(compact_hit), -1, dtype=np.int64)
        found = compact_hit >= 0
        if found.any():
            mapped[found] = self._finder_simplex_map[compact_hit[found]]
        if finite.all():
            return mapped
        out = np.full(len(xy), -1, dtype=np.int64)
        out[finite] = mapped
        return out

    def _barycentric(self, xy: np.ndarray, simplex: np.ndarray):
        """返回 (tri_indices, l0, l1, l2)；退化/极端狭长三角形退回三顶点等权平均，避免除零或权重爆炸。"""
        tri_indices = self.simplices[simplex]
        corners = self.points[tri_indices]
        v0 = corners[:, 0]
        e1 = corners[:, 1] - v0
        e2 = corners[:, 2] - v0
        e3 = corners[:, 2] - corners[:, 1]
        d = xy - v0
        det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        scale = np.maximum(
            np.maximum(
                e1[:, 0] * e1[:, 0] + e1[:, 1] * e1[:, 1],
                e2[:, 0] * e2[:, 0] + e2[:, 1] * e2[:, 1],
            ),
            e3[:, 0] * e3[:, 0] + e3[:, 1] * e3[:, 1],
        )
        valid = (np.abs(det) > scale * _DEGEN_DET_REL) & np.isfinite(det)
        safe_det = np.where(valid, det, 1.0)
        l1 = np.where(valid, (d[:, 0] * e2[:, 1] - d[:, 1] * e2[:, 0]) / safe_det, 1.0 / 3.0)
        l2 = np.where(valid, (e1[:, 0] * d[:, 1] - e1[:, 1] * d[:, 0]) / safe_det, 1.0 / 3.0)
        finite = valid & np.isfinite(l1) & np.isfinite(l2)
        if not finite.all():
            l1 = np.where(finite, l1, 1.0 / 3.0)
            l2 = np.where(finite, l2, 1.0 / 3.0)
        l0 = 1.0 - l1 - l2
        return tri_indices, l0, l1, l2

    def _evaluate(self, xy: np.ndarray, simplex: np.ndarray, key: str) -> np.ndarray:
        """按给定三角形的平面求值；点在三角形外时即为该平面的线性外推。"""
        tri_indices, l0, l1, l2 = self._barycentric(xy, simplex)
        tri_values = self.values[key][tri_indices]
        return l0 * tri_values[:, 0] + l1 * tri_values[:, 1] + l2 * tri_values[:, 2]

    def _get_kdtree(self) -> cKDTree:
        if self._kdtree is None or self._kdtree_points is not self.points:
            self._kdtree = cKDTree(self.points)
            self._kdtree_points = self.points
        return self._kdtree

    # 网外外推时参与拟合平面的最近测点数
    EXTRAPOLATION_NEIGHBORS = 8

    def _extrapolate_outside(self, xy_out: np.ndarray, keys: Sequence[str]) -> Tuple[np.ndarray, ...]:
        """网外有限坐标批量最小二乘平面外推（以近邻质心居中，向量化求解 2×2 正规方程）。

        近邻不足 3 个、近邻近似共线或含非有限值时退回最近测点的高程。
        """
        m = len(xy_out)
        points = self.points
        if not len(points):
            return tuple(np.full(m, np.nan, dtype=float) for _ in keys)
        finite_pts = np.isfinite(points[:, 0]) & np.isfinite(points[:, 1])
        if finite_pts.all():
            src_points = points
            tree = self._get_kdtree()
            use_mask = False
        else:
            if not finite_pts.any():
                return tuple(np.full(m, np.nan, dtype=float) for _ in keys)
            src_points = points[finite_pts]
            tree = cKDTree(src_points)
            use_mask = True

        count = min(self.EXTRAPOLATION_NEIGHBORS, len(src_points))
        _, neighbors = tree.query(xy_out, k=count)
        neighbors = np.asarray(neighbors, dtype=np.int64).reshape(m, count)

        pts = src_points[neighbors]
        center = pts.mean(axis=1)
        dx = pts - center[:, None, :]
        dx0 = dx[:, :, 0]
        dx1 = dx[:, :, 1]
        sxx = np.sum(dx0 * dx0, axis=1)
        sxy = np.sum(dx0 * dx1, axis=1)
        syy = np.sum(dx1 * dx1, axis=1)
        det = sxx * syy - sxy * sxy
        trace = sxx + syy
        # 条件数保护：近共线边界近邻（λ2/λ1 <= 1e-12）退回最近测点，防止法向斜率放大发散
        geom_good = (count >= 3) & (trace > 0.0) & (det > 1e-12 * trace * trace) & np.isfinite(det)
        safe_det = np.where(geom_good, det, 1.0)
        delta = xy_out - center

        outputs = []
        for key in keys:
            vals_src = self.values[key][finite_pts] if use_mask else self.values[key]
            vals = vals_src[neighbors]
            fallback = vals[:, 0].copy()
            nan_first = ~np.isfinite(fallback)
            if nan_first.any():
                finite_v = np.isfinite(vals[nan_first])
                has_any = finite_v.any(axis=1)
                if has_any.any():
                    first_col = np.argmax(finite_v[has_any], axis=1)
                    nan_rows = np.nonzero(nan_first)[0][has_any]
                    fallback[nan_rows] = vals[nan_rows, first_col]
            vals_finite = np.all(np.isfinite(vals), axis=1)
            good = geom_good & vals_finite
            if good.any():
                z_mean = np.where(vals_finite, vals.mean(axis=1), 0.0)
                dz = np.where(vals_finite[:, None], vals - z_mean[:, None], 0.0)
                sxz = np.sum(dx0 * dz, axis=1)
                syz = np.sum(dx1 * dz, axis=1)
                a = (syy * sxz - sxy * syz) / safe_det
                b = (sxx * syz - sxy * sxz) / safe_det
                extrap = z_mean + a * delta[:, 0] + b * delta[:, 1]
                outputs.append(np.where(good & np.isfinite(extrap), extrap, fallback))
            else:
                outputs.append(fallback)
        return tuple(outputs)

    def sample_many(self, xy: np.ndarray, keys: Sequence[str], extrapolate: bool = False) -> Tuple[np.ndarray, ...]:
        """在同一批坐标上批量插值（可选外推）多个字段，复用三角形定位、重心权重与近邻查询。"""
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        n = len(xy)
        results = [np.full(n, np.nan, dtype=float) for _ in keys]
        if not n:
            return tuple(results)
        simplex = self.find_triangle(xy)
        inside = simplex >= 0
        if inside.any():
            tri_indices, l0, l1, l2 = self._barycentric(xy[inside], simplex[inside])
            for res, key in zip(results, keys):
                tri_values = self.values[key][tri_indices]
                res[inside] = l0 * tri_values[:, 0] + l1 * tri_values[:, 1] + l2 * tri_values[:, 2]
        if extrapolate:
            finite_xy = np.isfinite(xy[:, 0]) & np.isfinite(xy[:, 1])
            outside = np.nonzero(~inside & finite_xy)[0]
            if len(outside):
                extrap_vals = self._extrapolate_outside(xy[outside], keys)
                for res, vals in zip(results, extrap_vals):
                    res[outside] = vals
        return tuple(results)

    def interpolate(self, xy: np.ndarray, key: str) -> np.ndarray:
        return self.sample_many(xy, (key,), extrapolate=False)[0]

    def extrapolate(self, xy: np.ndarray, key: str) -> np.ndarray:
        """网内线性插值；网外用最近几个测点的最小二乘平面外推。

        不用最近三角形的平面：凸包边缘常有细长三角形，外推会得到离谱的高程。
        最小二乘平面在平面地形下仍精确；近邻共线时退回最近测点的高程。
        """
        return self.sample_many(xy, (key,), extrapolate=True)[0]

    def hull(self) -> np.ndarray:
        """三角网范围（凸包），逆时针顶点。"""
        if not len(self.simplices) or not len(self.points):
            return np.empty((0, 2), dtype=float)
        in_bounds = (self.simplices >= 0).all(axis=1) & (self.simplices < len(self.points)).all(axis=1)
        if not in_bounds.any():
            return np.empty((0, 2), dtype=float)
        used = self.points[np.unique(self.simplices[in_bounds])]
        if len(used) < 3 or not np.all(np.isfinite(used)):
            return np.empty((0, 2), dtype=float)
        try:
            return used[ConvexHull(used - used.mean(axis=0)).vertices]
        except QhullError:
            return np.empty((0, 2), dtype=float)
