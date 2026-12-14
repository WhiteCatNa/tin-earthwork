#include "core/calculator.hpp"
#include "core/geometry.hpp"
#include "core/parallel.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <iomanip>
#include <limits>
#include <map>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace tin {

namespace {

constexpr double DUPLICATE_TOL = 1e-3;
constexpr double ELEVATION_TOL = 1e-3;
constexpr double COVERAGE_WARN_RATIO = 0.995;
constexpr size_t kReduceBlockSize = 4096;

struct NeumaierSum {
    double sum = 0.0;
    double comp = 0.0;

    inline void add(double x) noexcept {
        const double t = sum + x;
        if (std::abs(sum) >= std::abs(x)) {
            comp += (sum - t) + x;
        } else {
            comp += (x - t) + sum;
        }
        sum = t;
    }

    inline double value() const noexcept {
        return sum + comp;
    }
};

inline void safe_split(double a, double b, double& t_a, double& t_b) noexcept {
    const double s = a + b;
    if (std::isfinite(s) && s > 0.0) {
        t_a = std::clamp(a / s, 0.0, 1.0);
        t_b = std::clamp(b / s, 0.0, 1.0);
    } else {
        const double ha = 0.5 * a;
        const double hb = 0.5 * b;
        const double hs = ha + hb;
        t_a = (hs > 0.0) ? std::clamp(ha / hs, 0.0, 1.0) : 0.5;
        t_b = (hs > 0.0) ? std::clamp(hb / hs, 0.0, 1.0) : 0.5;
    }
}

inline XY interp_edge(const XY& p_from, const XY& p_to, double t, double s) noexcept {
    if (t < s) {
        return {p_from.x + t * (p_to.x - p_from.x), p_from.y + t * (p_to.y - p_from.y)};
    }
    if (s < t) {
        return {p_to.x + s * (p_from.x - p_to.x), p_to.y + s * (p_from.y - p_to.y)};
    }
    const bool from_first = (p_from.x < p_to.x) || (p_from.x == p_to.x && p_from.y <= p_to.y);
    const XY& a = from_first ? p_from : p_to;
    const XY& b = from_first ? p_to : p_from;
    return {a.x + 0.5 * (b.x - a.x), a.y + 0.5 * (b.y - a.y)};
}

inline XY intersect_edge_sym(const XY& a, const XY& b, double sa, double sb) noexcept {
    const double aa = std::abs(sa);
    const double ab = std::abs(sb);
    double ta = 0.0, tb = 0.0;
    safe_split(aa, ab, ta, tb);
    return interp_edge(a, b, ta, tb);
}

bool triangle_level_crossing(
    const XY& p0, const XY& p1, const XY& p2,
    double v0, double v1, double v2,
    XY& out0, XY& out1) noexcept {
    if (!std::isfinite(v0) || !std::isfinite(v1) || !std::isfinite(v2)) return false;
    if ((v0 > 0.0 && v1 > 0.0 && v2 > 0.0) || (v0 < 0.0 && v1 < 0.0 && v2 < 0.0)) {
        return false;
    }
    const XY pts[3] = {p0, p1, p2};
    const double vals[3] = {v0, v1, v2};
    XY found[3];
    int count = 0;
    for (int i = 0; i < 3; ++i) {
        const int j = (i + 1 == 3) ? 0 : (i + 1);
        const double vi = vals[i];
        const double vj = vals[j];
        XY cand;
        if (vi == 0.0) {
            cand = pts[i];
        } else if ((vi > 0.0 && vj < 0.0) || (vi < 0.0 && vj > 0.0)) {
            cand = intersect_edge_sym(pts[i], pts[j], vi, vj);
        } else {
            continue;
        }
        bool dup = false;
        for (int k = 0; k < count; ++k) {
            if (found[k] == cand) {
                dup = true;
                break;
            }
        }
        if (!dup) {
            found[count++] = cand;
        }
    }
    if (count != 2) return false;
    out0 = found[0];
    out1 = found[1];
    return out0 != out1;
}

inline bool edge_exceeds_max(const XY& a, const XY& b, double max_len, double max_len2) noexcept {
    const double dx = a.x - b.x;
    const double dy = a.y - b.y;
    const double d2 = dx * dx + dy * dy;
    if (d2 > max_len2 * 1.000000001) return true;
    if (d2 < max_len2 * 0.999999999) return false;
    return std::hypot(dx, dy) > max_len;
}

bool triangle_zero_segment(
    const XY& g0, const XY& g1, const XY& g2,
    double d0, double d1, double d2,
    XY& out0, XY& out1) noexcept {
    const XY g[3] = {g0, g1, g2};
    const double d[3] = {d0, d1, d2};
    const int n_pos = (d0 > 0.0 ? 1 : 0) + (d1 > 0.0 ? 1 : 0) + (d2 > 0.0 ? 1 : 0);
    const int n_neg = (d0 < 0.0 ? 1 : 0) + (d1 < 0.0 ? 1 : 0) + (d2 < 0.0 ? 1 : 0);
    if (n_pos == 0 || n_neg == 0) return false;
    if (n_pos == 1 && n_neg == 2) {
        const int s = (d0 > 0.0) ? 0 : ((d1 > 0.0) ? 1 : 2);
        const int a = (s + 1) % 3;
        const int b = (s + 2) % 3;
        double ta = 0.0, sa = 0.0, tb = 0.0, sb = 0.0;
        safe_split(d[s], -d[a], ta, sa);
        safe_split(d[s], -d[b], tb, sb);
        out0 = interp_edge(g[s], g[a], ta, sa);
        out1 = interp_edge(g[s], g[b], tb, sb);
        return out0 != out1;
    }
    if (n_pos == 2 && n_neg == 1) {
        const int s = (d0 < 0.0) ? 0 : ((d1 < 0.0) ? 1 : 2);
        const int a = (s + 1) % 3;
        const int b = (s + 2) % 3;
        double ta = 0.0, sa = 0.0, tb = 0.0, sb = 0.0;
        safe_split(-d[s], d[a], ta, sa);
        safe_split(-d[s], d[b], tb, sb);
        out0 = interp_edge(g[s], g[a], ta, sa);
        out1 = interp_edge(g[s], g[b], tb, sb);
        return out0 != out1;
    }
    const int z = (d0 == 0.0) ? 0 : ((d1 == 0.0) ? 1 : 2);
    const int a = (z + 1) % 3;
    const int b = (z + 2) % 3;
    double ta = 0.0, sb = 0.0;
    if (d[a] > 0.0) {
        safe_split(d[a], -d[b], ta, sb);
    } else {
        safe_split(-d[a], d[b], ta, sb);
    }
    out0 = g[z];
    out1 = interp_edge(g[a], g[b], ta, sb);
    return out0 != out1;
}

struct RingBox {
    double x0 = 0.0, y0 = 0.0, x1 = 0.0, y1 = 0.0;
};

RingBox compute_ring_box(const std::vector<XY>& ring) noexcept {
    if (ring.empty()) return {0.0, 0.0, 0.0, 0.0};
    RingBox b{ring[0].x, ring[0].y, ring[0].x, ring[0].y};
    for (const auto& p : ring) {
        b.x0 = std::min(b.x0, p.x);
        b.x1 = std::max(b.x1, p.x);
        b.y0 = std::min(b.y0, p.y);
        b.y1 = std::max(b.y1, p.y);
    }
    return b;
}

bool rings_cross(const std::vector<XY>& a, const std::vector<XY>& b) {
    const size_t na = a.size();
    const size_t nb = b.size();
    if (na < 2 || nb < 2) return false;
    const RingBox ba = compute_ring_box(a);
    const RingBox bb = compute_ring_box(b);
    if (ba.x1 < bb.x0 || bb.x1 < ba.x0 || ba.y1 < bb.y0 || bb.y1 < ba.y0) {
        return false;
    }
    for (size_t i = 0; i < na; ++i) {
        const XY& a0 = a[i];
        const XY& a1 = a[(i + 1 == na) ? 0 : (i + 1)];
        const double axmin = std::min(a0.x, a1.x);
        const double axmax = std::max(a0.x, a1.x);
        const double aymin = std::min(a0.y, a1.y);
        const double aymax = std::max(a0.y, a1.y);
        if (axmax < bb.x0 || axmin > bb.x1 || aymax < bb.y0 || aymin > bb.y1) {
            continue;
        }
        for (size_t j = 0; j < nb; ++j) {
            const XY& b0 = b[j];
            const XY& b1 = b[(j + 1 == nb) ? 0 : (j + 1)];
            if (std::max(b0.x, b1.x) < axmin || std::min(b0.x, b1.x) > axmax ||
                std::max(b0.y, b1.y) < aymin || std::min(b0.y, b1.y) > aymax) {
                continue;
            }
            if (segments_cross(a0, a1, b0, b1)) {
                return true;
            }
        }
    }
    return false;
}

// 依据简单多边形凸耳/内对角线定理构造严格内点（对任意深凹 C/U/W 形多边形恒有效）
std::optional<XY> find_ring_interior_point(const std::vector<XY>& ring) {
    const size_t n = ring.size();
    if (n < 3) return std::nullopt;
    size_t start_k = 0;
    for (size_t i = 1; i < n; ++i) {
        if (ring[i].x < ring[start_k].x ||
            (ring[i].x == ring[start_k].x && ring[i].y < ring[start_k].y)) {
            start_k = i;
        }
    }
    for (size_t step = 0; step < n; ++step) {
        const size_t k = (start_k + step) % n;
        const size_t prev_i = (k == 0) ? (n - 1) : (k - 1);
        const size_t next_i = (k + 1 == n) ? 0 : (k + 1);
        const XY& prev = ring[prev_i];
        const XY& curr = ring[k];
        const XY& next = ring[next_i];
        if (robust_orient2d(prev, curr, next) <= 0.0) continue;

        bool has_inside = false;
        size_t best_j = 0;
        double best_score = -1.0;
        for (size_t j = 0; j < n; ++j) {
            if (j == prev_i || j == k || j == next_i) continue;
            const XY& u = ring[j];
            if (robust_orient2d(prev, curr, u) >= 0.0 &&
                robust_orient2d(curr, next, u) >= 0.0 &&
                robust_orient2d(next, prev, u) >= 0.0) {
                const double score = robust_orient2d(next, prev, u);
                if (!has_inside || score > best_score) {
                    has_inside = true;
                    best_score = score;
                    best_j = j;
                }
            }
        }
        const XY cand = has_inside
                            ? XY{curr.x + 0.5 * (ring[best_j].x - curr.x),
                                 curr.y + 0.5 * (ring[best_j].y - curr.y)}
                            : XY{(prev.x + curr.x + next.x) / 3.0,
                                 (prev.y + curr.y + next.y) / 3.0};
        if (point_in_ring(cand, ring)) {
            return cand;
        }
    }
    return std::nullopt;
}

bool ring_inside_ring(const std::vector<XY>& inner, const std::vector<XY>& outer) {
    if (inner.empty() || outer.size() < 3) return false;
    const RingBox bi = compute_ring_box(inner);
    const RingBox bo = compute_ring_box(outer);
    if (bi.x0 < bo.x0 || bi.x1 > bo.x1 || bi.y0 < bo.y0 || bi.y1 > bo.y1) {
        return false;
    }
    for (const auto& pt : inner) {
        if (!point_in_ring(pt, outer)) return false;
    }
    if (rings_cross(inner, outer)) return false;
    const size_t ni = inner.size();
    for (size_t i = 0; i < ni; ++i) {
        const XY& a = inner[i];
        const XY& b = inner[(i + 1 == ni) ? 0 : (i + 1)];
        const XY mid{a.x + 0.5 * (b.x - a.x), a.y + 0.5 * (b.y - a.y)};
        if (!point_in_ring(mid, outer)) return false;
    }
    return true;
}

bool rings_overlap(const std::vector<XY>& a, const std::vector<XY>& b) {
    if (a.size() < 3 || b.size() < 3) return false;
    const RingBox ba = compute_ring_box(a);
    const RingBox bb = compute_ring_box(b);
    if (ba.x1 < bb.x0 || bb.x1 < ba.x0 || ba.y1 < bb.y0 || bb.y1 < ba.y0) {
        return false;
    }
    if (rings_cross(a, b)) return true;
    for (const auto& pt : a) {
        if (point_in_ring(pt, b)) return true;
    }
    for (const auto& pt : b) {
        if (point_in_ring(pt, a)) return true;
    }
    for (size_t i = 0; i < a.size(); ++i) {
        const XY& p0 = a[i];
        const XY& p1 = a[(i + 1 == a.size()) ? 0 : (i + 1)];
        const XY mid{p0.x + 0.5 * (p1.x - p0.x), p0.y + 0.5 * (p1.y - p0.y)};
        if (point_in_ring(mid, b)) return true;
    }
    for (size_t i = 0; i < b.size(); ++i) {
        const XY& p0 = b[i];
        const XY& p1 = b[(i + 1 == b.size()) ? 0 : (i + 1)];
        const XY mid{p0.x + 0.5 * (p1.x - p0.x), p0.y + 0.5 * (p1.y - p0.y)};
        if (point_in_ring(mid, a)) return true;
    }
    if (auto ia = find_ring_interior_point(a); ia.has_value() && point_in_ring(*ia, b)) {
        return true;
    }
    if (auto ib = find_ring_interior_point(b); ib.has_value() && point_in_ring(*ib, a)) {
        return true;
    }
    return false;
}

inline int clamp_slab(double v, int max_idx) noexcept {
    if (!(v > 0.0)) return 0;
    const double hi = static_cast<double>(max_idx);
    if (v >= hi) return max_idx;
    return static_cast<int>(std::floor(v));
}

// 边界/挖空环 Y-Slab CSR 空间加速索引：将 50 万面 × 复杂多边形分类从 O(N*M) 降至 O(N+M) 且与原判定严格等价
struct RingQueryAccel {
    struct Edge {
        XY s{};
        XY e{};
        XY lo{};
        XY hi{};
        double xmin = 0.0;
        double xmax = 0.0;
        double ymin = 0.0;
        double ymax = 0.0;
        double ux = 0.0;
        double uy = 0.0;
        double len = 0.0;
        bool has_dir = false;
        bool non_horiz = false;
    };

    RingBox box{};
    std::vector<Edge> edges;
    bool use_slabs = false;
    int nbins = 1;
    double inv_dy = 1.0;
    std::vector<int> slab_off;
    std::vector<int> slab_items;

    void build(const std::vector<XY>& ring) {
        edges.clear();
        slab_off.clear();
        slab_items.clear();
        use_slabs = false;
        box = compute_ring_box(ring);
        const size_t n = ring.size();
        if (n < 2) return;

        edges.reserve(n);
        for (size_t i = 0; i < n; ++i) {
            const XY& s = ring[i];
            const XY& e = ring[(i + 1 == n) ? 0 : (i + 1)];
            if (!std::isfinite(s.x) || !std::isfinite(s.y) ||
                !std::isfinite(e.x) || !std::isfinite(e.y)) {
                continue;
            }
            Edge ed;
            ed.s = s;
            ed.e = e;
            const bool s_low = (s.y < e.y);
            ed.lo = s_low ? s : e;
            ed.hi = s_low ? e : s;
            ed.xmin = (s.x < e.x) ? s.x : e.x;
            ed.xmax = (s.x < e.x) ? e.x : s.x;
            ed.ymin = ed.lo.y;
            ed.ymax = ed.hi.y;
            ed.non_horiz = (s.y != e.y);
            const double dx = e.x - s.x;
            const double dy = e.y - s.y;
            const double l = std::hypot(dx, dy);
            if (l > 0.0 && std::isfinite(l)) {
                const double inv_l = 1.0 / l;
                ed.ux = dx * inv_l;
                ed.uy = dy * inv_l;
                ed.len = l;
                ed.has_dir = true;
            }
            edges.push_back(ed);
        }

        const double span_y = box.y1 - box.y0;
        if (edges.size() >= 16 && span_y > 0.0 && std::isfinite(span_y)) {
            nbins = std::clamp(static_cast<int>(edges.size()), 16, 256);
            inv_dy = static_cast<double>(nbins) / span_y;
            if (std::isfinite(inv_dy) && inv_dy > 0.0) {
                use_slabs = true;
                slab_off.assign(static_cast<size_t>(nbins + 1), 0);
                for (const auto& ed : edges) {
                    const int b0 = clamp_slab((ed.ymin - box.y0) * inv_dy, nbins - 1);
                    const int b1 = clamp_slab((ed.ymax - box.y0) * inv_dy, nbins - 1);
                    for (int b = b0; b <= b1; ++b) {
                        ++slab_off[static_cast<size_t>(b + 1)];
                    }
                }
                for (int b = 1; b <= nbins; ++b) {
                    slab_off[static_cast<size_t>(b)] += slab_off[static_cast<size_t>(b - 1)];
                }
                slab_items.assign(static_cast<size_t>(slab_off.back()), 0);
                std::vector<int> cur = slab_off;
                for (size_t k = 0; k < edges.size(); ++k) {
                    const auto& ed = edges[k];
                    const int b0 = clamp_slab((ed.ymin - box.y0) * inv_dy, nbins - 1);
                    const int b1 = clamp_slab((ed.ymax - box.y0) * inv_dy, nbins - 1);
                    for (int b = b0; b <= b1; ++b) {
                        slab_items[static_cast<size_t>(cur[static_cast<size_t>(b)]++)] = static_cast<int>(k);
                    }
                }
            }
        }
    }

    bool contains(const XY& pt) const noexcept {
        if (edges.size() < 3 || !std::isfinite(pt.x) || !std::isfinite(pt.y)) return false;
        if (pt.x < box.x0 || pt.x > box.x1 || pt.y < box.y0 || pt.y >= box.y1) return false;
        auto edge_crosses = [&](const Edge& ed) noexcept -> bool {
            if (!ed.non_horiz || pt.y < ed.lo.y || pt.y >= ed.hi.y || pt.x >= ed.xmax) {
                return false;
            }
            if (pt.x < ed.xmin) return true;
            const double dl = (ed.hi.x - ed.lo.x) * (pt.y - ed.lo.y);
            const double dr = (ed.hi.y - ed.lo.y) * (pt.x - ed.lo.x);
            double det = dl - dr;
            const double dsum = std::abs(dl) + std::abs(dr);
            if (dsum > 0.0 && std::abs(det) < 3.3306690738754716e-16 * dsum) {
                det = robust_orient2d(ed.lo, ed.hi, pt);
            }
            return det > 0.0;
        };
        bool inside = false;
        if (!use_slabs) {
            for (const auto& ed : edges) {
                if (edge_crosses(ed)) inside = !inside;
            }
            return inside;
        }
        const int b = clamp_slab((pt.y - box.y0) * inv_dy, nbins - 1);
        const int beg = slab_off[static_cast<size_t>(b)];
        const int end = slab_off[static_cast<size_t>(b + 1)];
        for (int k = beg; k < end; ++k) {
            if (edge_crosses(edges[static_cast<size_t>(slab_items[static_cast<size_t>(k)])])) {
                inside = !inside;
            }
        }
        return inside;
    }

    bool touches(
        const XY& p0, const XY& p1, const XY& p2,
        double txmin_raw, double txmax_raw, double tymin_raw, double tymax_raw,
        double eps) const noexcept {
        if (edges.size() < 2) return false;
        const double tol = (std::isfinite(eps) && eps > 0.0) ? eps : 0.0;
        const double txmin = txmin_raw - tol;
        const double txmax = txmax_raw + tol;
        const double tymin = tymin_raw - tol;
        const double tymax = tymax_raw + tol;
        if (txmax < box.x0 || txmin > box.x1 || tymax < box.y0 || tymin > box.y1) {
            return false;
        }

        struct TriAxis {
            XY origin;
            double nx = 0.0;
            double ny = 0.0;
            double tmin = 0.0;
            double tmax = 0.0;
            bool valid = false;
        };
        TriAxis tri_axes[3];
        bool tri_axes_ready = false;
        auto ensure_tri_axes = [&]() noexcept {
            if (tri_axes_ready) return;
            tri_axes_ready = true;
            const XY tri[3] = {p0, p1, p2};
            for (int i = 0; i < 3; ++i) {
                const XY& a = tri[i];
                const XY& b = tri[(i + 1 == 3) ? 0 : (i + 1)];
                const XY& c = tri[(i + 2 >= 3) ? (i - 1) : (i + 2)];
                const double nx = -(b.y - a.y);
                const double ny = (b.x - a.x);
                const double nlen = std::hypot(nx, ny);
                if (nlen > 0.0 && std::isfinite(nlen)) {
                    const double inv_nlen = 1.0 / nlen;
                    const double unx = nx * inv_nlen;
                    const double uny = ny * inv_nlen;
                    const double tc = (c.x - a.x) * unx + (c.y - a.y) * uny;
                    tri_axes[i] = {a, unx, uny, std::min(0.0, tc), std::max(0.0, tc), true};
                }
            }
        };

        auto edge_hits = [&](const Edge& ed) noexcept -> bool {
            if (ed.xmax < txmin || ed.xmin > txmax || ed.ymax < tymin || ed.ymin > tymax) {
                return false;
            }
            if (ed.has_dir) {
                const double nx = -ed.uy;
                const double ny = ed.ux;
                const double r0x = p0.x - ed.s.x, r0y = p0.y - ed.s.y;
                const double r1x = p1.x - ed.s.x, r1y = p1.y - ed.s.y;
                const double r2x = p2.x - ed.s.x, r2y = p2.y - ed.s.y;

                const double np0 = r0x * nx + r0y * ny;
                const double np1 = r1x * nx + r1y * ny;
                const double np2 = r2x * nx + r2y * ny;
                if (std::max(np0, std::max(np1, np2)) < -tol ||
                    std::min(np0, std::min(np1, np2)) > tol) {
                    return false;
                }

                const double up0 = r0x * ed.ux + r0y * ed.uy;
                const double up1 = r1x * ed.ux + r1y * ed.uy;
                const double up2 = r2x * ed.ux + r2y * ed.uy;
                if (std::max(up0, std::max(up1, up2)) < -tol ||
                    std::min(up0, std::min(up1, up2)) > ed.len + tol) {
                    return false;
                }
            }
            ensure_tri_axes();
            for (int i = 0; i < 3; ++i) {
                const auto& ax = tri_axes[i];
                if (!ax.valid) continue;
                const double sp0 = (ed.s.x - ax.origin.x) * ax.nx + (ed.s.y - ax.origin.y) * ax.ny;
                const double sp1 = (ed.e.x - ax.origin.x) * ax.nx + (ed.e.y - ax.origin.y) * ax.ny;
                const double smin = (sp0 < sp1) ? sp0 : sp1;
                const double smax = (sp0 < sp1) ? sp1 : sp0;
                if (ax.tmax < smin - tol || ax.tmin > smax + tol) {
                    return false;
                }
            }
            return true;
        };

        if (!use_slabs) {
            for (const auto& ed : edges) {
                if (edge_hits(ed)) return true;
            }
            return false;
        }
        const int b0 = clamp_slab((tymin - box.y0) * inv_dy, nbins - 1);
        const int b1 = clamp_slab((tymax - box.y0) * inv_dy, nbins - 1);
        for (int b = b0; b <= b1; ++b) {
            const int beg = slab_off[static_cast<size_t>(b)];
            const int end = slab_off[static_cast<size_t>(b + 1)];
            for (int k = beg; k < end; ++k) {
                if (edge_hits(edges[static_cast<size_t>(slab_items[static_cast<size_t>(k)])])) {
                    return true;
                }
            }
        }
        return false;
    }
};

void check_finite_points(const std::vector<SurveyPoint>& pts, const std::string& label) {
    constexpr double kMaxSafeCoord = 1e12;
    for (const auto& p : pts) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) || !std::isfinite(p.design_z)) {
            throw std::runtime_error("测点 " + p.id + "(" + label + ") 坐标或高程包含空值或非数字");
        }
        if (std::abs(p.x) > kMaxSafeCoord || std::abs(p.y) > kMaxSafeCoord) {
            throw std::runtime_error("测点 " + p.id + "(" + label + ") 平面坐标超出工程有效量级");
        }
    }
}

inline long long fast_llround_scaled(double v) noexcept {
    if (std::abs(v) < 4503599627370496.0) [[likely]] {
        const long long q = static_cast<long long>(v);
        const double frac = v - static_cast<double>(q);
        if (frac >= 0.5) return q + 1;
        if (frac <= -0.5) return q - 1;
        return q;
    }
    return static_cast<long long>(std::llround(v));
}

inline double triangle_area_accurate(const XY& a, const XY& b, const XY& c) noexcept {
    double detleft = (b.x - a.x) * (c.y - a.y);
    double detright = (b.y - a.y) * (c.x - a.x);
    double det = detleft - detright;
    double detsum = std::abs(detleft) + std::abs(detright);
    if (std::abs(det) < 3.3306690738754716e-16 * detsum && detsum > 0.0) [[unlikely]] {
        det = robust_orient2d(a, b, c);
    }
    return std::abs(det) * 0.5;
}

std::string fmt3(double v) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(3) << v;
    return os.str();
}

std::string fmt1(double v) {
    std::ostringstream os;
    os << std::fixed << std::setprecision(1) << v;
    return os.str();
}

struct PlaneCoeff {
    double a = 0.0, b = 0.0, c = 0.0, x0 = 0.0, y0 = 0.0;
    double zmin = 0.0, zmax = 0.0;

    inline double eval(const XY& v) const noexcept {
        const double val = c + a * (v.x - x0) + b * (v.y - y0);
        return std::isfinite(val) ? std::clamp(val, zmin, zmax) : c;
    }
};

PlaneCoeff compute_tri_plane(const XY& p0, const XY& p1, const XY& p2, double z0, double z1, double z2) {
    const double zmin = std::min({z0, z1, z2});
    const double zmax = std::max({z0, z1, z2});
    const double avg = (z0 + z1 + z2) / 3.0;
    const double x1 = p1.x - p0.x, y1 = p1.y - p0.y;
    const double x2 = p2.x - p0.x, y2 = p2.y - p0.y;
    const double dz1 = z1 - z0, dz2 = z2 - z0;
    const double dl = x1 * y2;
    const double dr = x2 * y1;
    double det = dl - dr;
    const double detsum = std::abs(dl) + std::abs(dr);
    if (detsum > 0.0 && std::abs(det) < 3.3306690738754716e-16 * detsum) {
        det = robust_orient2d(p0, p1, p2);
    }
    const double scale = std::max(x1 * x1 + y1 * y1, x2 * x2 + y2 * y2);
    const double deg_tol = std::max(1e-18, scale * 1e-24);
    if (!std::isfinite(det) || std::abs(det) <= deg_tol) {
        return {0.0, 0.0, avg, 0.0, 0.0, zmin, zmax};
    }
    const double a = (dz1 * y2 - dz2 * y1) / det;
    const double b = (dz2 * x1 - dz1 * x2) / det;
    if (!std::isfinite(a) || !std::isfinite(b)) {
        return {0.0, 0.0, avg, 0.0, 0.0, zmin, zmax};
    }
    return {a, b, z0, p0.x, p0.y, zmin, zmax};
}

// 目标 Triangle 为刚默认构造的空槽时跳过空 vector 的赋值分支（常规算量 >99% 三角形无裁剪/混合多边形）
inline void assign_fresh_triangle(Triangle& dst, const Triangle& src) {
    dst.id = src.id;
    dst.v0 = src.v0;
    dst.v1 = src.v1;
    dst.v2 = src.v2;
    dst.p0 = src.p0;
    dst.p1 = src.p1;
    dst.p2 = src.p2;
    dst.area = src.area;
    dst.avg_delta_z = src.avg_delta_z;
    dst.volume = src.volume;
    dst.cut_volume = src.cut_volume;
    dst.fill_volume = src.fill_volume;
    dst.cut_area = src.cut_area;
    dst.fill_area = src.fill_area;
    dst.is_boundary = src.is_boundary;
    dst.is_clipped = src.is_clipped;
    dst.is_mixed = src.is_mixed;
    if (!src.cut_polygon.empty()) dst.cut_polygon = src.cut_polygon;
    if (!src.fill_polygon.empty()) dst.fill_polygon = src.fill_polygon;
    if (!src.zero_segments.empty()) dst.zero_segments = src.zero_segments;
}

} // namespace

TINEarthworkCalculator::TINEarthworkCalculator(double design_elevation)
    : design_elevation_(design_elevation) {}

void TINEarthworkCalculator::clear_mesh_state() {
    triangles_.clear();
    extra_points_.clear();
    unique_to_input_idx_.clear();
    regions_.clear();
    hole_regions_.clear();
    ring_.clear();
    hole_rings_.clear();
    trimmed_triangles_.clear();
    breakline_polylines_.clear();
    warnings_.clear();
    boundary_area_ = 0.0;
    hole_area_ = 0.0;
    overlap_ratio_.reset();
    tin_a_ = TinSurface{};
    tin_b_ = TinSurface{};
    active_design_mode_ = ActiveDesignMode::FromTin;
}

void TINEarthworkCalculator::sync_tin_a_design() {
    if (tin_a_.empty() || !tin_b_.empty()) return;
    const auto& tpts = tin_a_.points();
    const auto& tsimps = tin_a_.simplices();
    const size_t n = tpts.size();
    if (n == 0 || unique_to_input_idx_.size() != n) return;
    std::vector<double> nat_z(n);
    std::vector<double> des_z(n);
    size_t extra_cursor = 0;
    for (size_t i = 0; i < n; ++i) {
        const int in_idx = unique_to_input_idx_[i];
        if (in_idx >= 0 && static_cast<size_t>(in_idx) < points_.size()) {
            const auto& p = points_[static_cast<size_t>(in_idx)];
            nat_z[i] = p.z;
            des_z[i] = p.design_z;
        } else if (extra_cursor < extra_points_.size()) {
            const auto& p = extra_points_[extra_cursor++];
            nat_z[i] = p.z;
            des_z[i] = p.design_z;
        } else {
            return;
        }
    }
    std::vector<XY> pts_copy = tpts;
    std::vector<TriIndex> simps_copy = tsimps;
    tin_a_.build(std::move(pts_copy), std::move(simps_copy), std::move(nat_z), std::move(des_z));
}

void TINEarthworkCalculator::apply_design() {
    if (design_overrides_.empty() && !design_plane_.has_value()) {
        const double dz = design_elevation_;
        for (auto& pt : points_) {
            pt.design_z = dz;
            pt.delta_z = pt.z - dz;
        }
        for (auto& pt : extra_points_) {
            pt.design_z = dz;
            pt.delta_z = pt.z - dz;
        }
        if (compare_points_.empty()) {
            for (auto& tri : triangles_) {
                tri.p0.design_z = dz; tri.p0.delta_z = tri.p0.z - dz;
                tri.p1.design_z = dz; tri.p1.delta_z = tri.p1.z - dz;
                tri.p2.design_z = dz; tri.p2.delta_z = tri.p2.z - dz;
            }
            if (!tin_a_.empty() && tin_b_.empty()) {
                active_design_mode_ = ActiveDesignMode::Flat;
            }
        }
        design_minmax_valid_ = !points_.empty();
        cached_design_min_ = dz;
        cached_design_max_ = dz;
        return;
    }

    if (design_overrides_.empty() && design_plane_.has_value()) {
        const PlaneDesign& pl = *design_plane_;
        double dmin = std::numeric_limits<double>::infinity();
        double dmax = -std::numeric_limits<double>::infinity();
        for (auto& pt : points_) {
            const double dz = pl.elevation(pt.x, pt.y);
            pt.design_z = dz;
            pt.delta_z = pt.z - dz;
            dmin = std::min(dmin, dz);
            dmax = std::max(dmax, dz);
        }
        for (auto& pt : extra_points_) {
            pt.design_z = pl.elevation(pt.x, pt.y);
            pt.delta_z = pt.z - pt.design_z;
        }
        if (compare_points_.empty()) {
            for (auto& tri : triangles_) {
                tri.p0.design_z = pl.elevation(tri.p0.x, tri.p0.y);
                tri.p0.delta_z = tri.p0.z - tri.p0.design_z;
                tri.p1.design_z = pl.elevation(tri.p1.x, tri.p1.y);
                tri.p1.delta_z = tri.p1.z - tri.p1.design_z;
                tri.p2.design_z = pl.elevation(tri.p2.x, tri.p2.y);
                tri.p2.delta_z = tri.p2.z - tri.p2.design_z;
            }
            if (!tin_a_.empty() && tin_b_.empty()) {
                active_design_mode_ = ActiveDesignMode::Plane;
            }
        }
        design_minmax_valid_ = !points_.empty();
        if (design_minmax_valid_) {
            cached_design_min_ = dmin;
            cached_design_max_ = dmax;
        }
        return;
    }

    auto update = [&](SurveyPoint& pt, bool check_override) {
        if (check_override) {
            auto it = design_overrides_.find(pt.id);
            if (it != design_overrides_.end()) {
                pt.design_z = it->second;
                pt.delta_z = pt.z - pt.design_z;
                return;
            }
        }
        if (design_plane_.has_value()) {
            pt.design_z = design_plane_->elevation(pt.x, pt.y);
        } else {
            pt.design_z = design_elevation_;
        }
        pt.delta_z = pt.z - pt.design_z;
    };
    double dmin = std::numeric_limits<double>::infinity();
    double dmax = -std::numeric_limits<double>::infinity();
    for (auto& pt : points_) {
        update(pt, true);
        dmin = std::min(dmin, pt.design_z);
        dmax = std::max(dmax, pt.design_z);
    }
    design_minmax_valid_ = !points_.empty();
    if (design_minmax_valid_) {
        cached_design_min_ = dmin;
        cached_design_max_ = dmax;
    }
    for (auto& pt : extra_points_) update(pt, false);
    if (compare_points_.empty()) {
        for (auto& tri : triangles_) {
            update(tri.p0, true);
            update(tri.p1, true);
            update(tri.p2, true);
        }
        if (!tin_a_.empty() && tin_b_.empty()) {
            active_design_mode_ = ActiveDesignMode::FromTin;
            sync_tin_a_design();
        }
    }
}

void TINEarthworkCalculator::add_points(const std::vector<SurveyPoint>& points) {
    if (&points == &points_) {
        auto copy = points;
        add_points(copy);
        return;
    }
    clear_mesh_state();

    if (design_overrides_.empty() && !design_plane_.has_value()) {
        // 单遍融合拷贝 + 设平/逐点设计高程探测：常规平场工况省去 40MB 前置全表扫描与二次读写
        const double dz = design_elevation_;
        const size_t npts = points.size();
        points_.clear();
        points_.reserve(npts);
        bool any_design = false;
        bool single_design = true;
        long long first_design_key = 0;
        double first_design_z = 0.0;
        double dmin = std::numeric_limits<double>::infinity();
        double dmax = -std::numeric_limits<double>::infinity();

        for (size_t i = 0; i < npts; ++i) {
            const auto& src = points[i];
            if (src.has_design_z) {
                if (!any_design) {
                    any_design = true;
                    // 回填 [0..i) 为输入原始 design_z，严格保持原双遍语义
                    for (size_t j = 0; j < i; ++j) {
                        const double orig_dz = points[j].design_z;
                        points_[j].design_z = orig_dz;
                        points_[j].delta_z = points_[j].z - orig_dz;
                        dmin = std::min(dmin, orig_dz);
                        dmax = std::max(dmax, orig_dz);
                    }
                    if (std::isfinite(src.design_z) && std::abs(src.design_z) < 1e12) {
                        first_design_key = static_cast<long long>(std::llround(src.design_z * 1e6));
                        first_design_z = src.design_z;
                    } else {
                        single_design = false;
                    }
                } else if (single_design) {
                    if (std::isfinite(src.design_z) && std::abs(src.design_z) < 1e12) {
                        const long long key = static_cast<long long>(std::llround(src.design_z * 1e6));
                        if (key != first_design_key) single_design = false;
                    } else {
                        single_design = false;
                    }
                }
                points_.push_back(src);
                auto& dst = points_.back();
                dst.delta_z = dst.z - dst.design_z;
                dmin = std::min(dmin, dst.design_z);
                dmax = std::max(dmax, dst.design_z);
            } else if (!any_design) {
                points_.push_back(src);
                auto& dst = points_.back();
                dst.design_z = dz;
                dst.delta_z = dst.z - dz;
            } else {
                points_.push_back(src);
                auto& dst = points_.back();
                dst.delta_z = dst.z - dst.design_z;
                dmin = std::min(dmin, dst.design_z);
                dmax = std::max(dmax, dst.design_z);
            }
        }
        design_minmax_valid_ = !points_.empty();
        if (any_design) {
            if (single_design) {
                design_elevation_ = first_design_z;
            }
            if (design_minmax_valid_) {
                cached_design_min_ = dmin;
                cached_design_max_ = dmax;
            }
        } else {
            cached_design_min_ = dz;
            cached_design_max_ = dz;
        }
        return;
    }

    bool any_design = false;
    bool single_design = true;
    long long first_design_key = 0;
    double first_design_z = 0.0;
    for (const auto& pt : points) {
        if (!pt.has_design_z) continue;
        if (std::isfinite(pt.design_z) && std::abs(pt.design_z) < 1e12) {
            const long long key = static_cast<long long>(std::llround(pt.design_z * 1e6));
            if (!any_design) {
                any_design = true;
                first_design_key = key;
                first_design_z = pt.design_z;
            } else if (key != first_design_key) {
                single_design = false;
            }
        } else {
            any_design = true;
            single_design = false;
        }
    }

    if (any_design) {
        points_.clear();
        points_.reserve(points.size());
        double dmin = std::numeric_limits<double>::infinity();
        double dmax = -std::numeric_limits<double>::infinity();
        for (const auto& src : points) {
            points_.push_back(src);
            auto& dst = points_.back();
            dst.delta_z = dst.z - dst.design_z;
            dmin = std::min(dmin, dst.design_z);
            dmax = std::max(dmax, dst.design_z);
        }
        if (single_design) {
            design_elevation_ = first_design_z;
        }
        design_minmax_valid_ = !points_.empty();
        if (design_minmax_valid_) {
            cached_design_min_ = dmin;
            cached_design_max_ = dmax;
        }
    } else if (design_overrides_.empty() && design_plane_.has_value()) {
        const PlaneDesign& pl = *design_plane_;
        points_.clear();
        points_.reserve(points.size());
        double dmin = std::numeric_limits<double>::infinity();
        double dmax = -std::numeric_limits<double>::infinity();
        for (const auto& src : points) {
            points_.push_back(src);
            auto& dst = points_.back();
            const double dz = pl.elevation(dst.x, dst.y);
            dst.design_z = dz;
            dst.delta_z = dst.z - dz;
            dmin = std::min(dmin, dz);
            dmax = std::max(dmax, dz);
        }
        design_minmax_valid_ = !points_.empty();
        if (design_minmax_valid_) {
            cached_design_min_ = dmin;
            cached_design_max_ = dmax;
        }
    } else {
        points_ = points;
        apply_design();
    }
}

void TINEarthworkCalculator::set_design_elevation(double elevation) {
    if (!std::isfinite(elevation)) {
        throw std::runtime_error("设计高程必须是有限数字");
    }
    design_elevation_ = elevation;
    design_plane_.reset();
    design_overrides_.clear();
    apply_design();
}

void TINEarthworkCalculator::set_design_elevations(const std::map<std::string, double>& overrides, double default_elev) {
    if (!std::isfinite(default_elev)) {
        throw std::runtime_error("默认设计高程必须是有限数字");
    }
    for (const auto& kv : overrides) {
        if (!std::isfinite(kv.second)) {
            throw std::runtime_error("测点 " + kv.first + " 的设计高程包含非数字值");
        }
    }
    design_elevation_ = default_elev;
    design_plane_.reset();
    design_overrides_ = overrides;
    apply_design();
}

void TINEarthworkCalculator::set_design_plane(const PlaneDesign& plane, const std::map<std::string, double>& overrides) {
    if (!std::isfinite(plane.x0) || !std::isfinite(plane.y0) || !std::isfinite(plane.h0) ||
        !std::isfinite(plane.slope_x) || !std::isfinite(plane.slope_y)) {
        throw std::runtime_error("设计斜面参数包含无效或非有限数值");
    }
    for (const auto& kv : overrides) {
        if (!std::isfinite(kv.second)) {
            throw std::runtime_error("测点 " + kv.first + " 的设计高程覆盖值包含非数字值");
        }
    }
    design_plane_ = plane;
    design_overrides_ = overrides;
    apply_design();
}

void TINEarthworkCalculator::set_compare_points(const std::vector<SurveyPoint>& points) {
    clear_mesh_state();
    compare_points_ = points;
}

void TINEarthworkCalculator::set_boundary(const std::vector<XY>& boundary) {
    clear_mesh_state();
    boundary_ = boundary;
}

void TINEarthworkCalculator::set_holes(const std::vector<std::vector<XY>>& holes, bool validate) {
    clear_mesh_state();
    holes_.clear();
    for (const auto& h : holes) {
        if (h.size() >= 3) holes_.push_back(h);
    }
    validate_holes_ = validate;
}

void TINEarthworkCalculator::set_breaklines(const std::vector<Breakline>& breaklines) {
    clear_mesh_state();
    breaklines_ = breaklines;
}

void TINEarthworkCalculator::set_max_edge_length(double length) {
    if (!std::isfinite(length) || length < 0.0) {
        throw std::runtime_error("最大边长必须是不小于 0 的数字");
    }
    clear_mesh_state();
    max_edge_length_ = length;
}

void TINEarthworkCalculator::set_soil_factors(const SoilFactors& factors) {
    if (factors.loose <= 0.0 || factors.compact <= 0.0 || !std::isfinite(factors.loose) || !std::isfinite(factors.compact)) {
        throw std::runtime_error("可松性系数必须大于 0");
    }
    soil_factors_ = factors;
}

std::vector<int> TINEarthworkCalculator::unique_point_indices(
    const std::vector<SurveyPoint>& pts, const std::string& label, XY* out_min_xy, bool check_finite, bool check_design) {
    const int n = static_cast<int>(pts.size());
    size_t cap = 16;
    while (cap < pts.size() * 2 + 8) cap <<= 1;
    const size_t mask = cap - 1;

    // 8B 单数组指纹开放寻址哈希表：免除独立 16B keys[] 分配与探测冲突时的二级随机 L3 访存
    struct Slot {
        uint32_t tag;
        int idx;
    };
    std::vector<Slot> slots(cap, Slot{0u, -1});

    auto mix64 = [](uint64_t x) noexcept -> uint64_t {
        x += 0x9e3779b97f4a7c15ULL;
        x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
        x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
        return x ^ (x >> 31);
    };

    constexpr double kMaxSafeCoord = 1e12;
    auto check_one_finite = [&](const SurveyPoint& p) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) || !std::isfinite(p.design_z)) {
            throw std::runtime_error("测点 " + p.id + "(" + label + ") 坐标或高程包含空值或非数字");
        }
        if (std::abs(p.x) > kMaxSafeCoord || std::abs(p.y) > kMaxSafeCoord) {
            throw std::runtime_error("测点 " + p.id + "(" + label + ") 平面坐标超出工程有效量级");
        }
    };

    constexpr double kInvDupTol = 1.0 / DUPLICATE_TOL; // 1000.0 精确二进制浮点，替代百万次 divsd
    std::vector<int> keep;
    keep.reserve(pts.size());
    int ignored_count = 0;
    double min_x = std::numeric_limits<double>::infinity();
    double min_y = std::numeric_limits<double>::infinity();

    for (int i = 0; i < n; ++i) {
        const auto& p = pts[static_cast<size_t>(i)];
        if (check_finite) {
            check_one_finite(p);
        }
        const long long kx = fast_llround_scaled(p.x * kInvDupTol);
        const long long ky = fast_llround_scaled(p.y * kInvDupTol);

        const uint64_t h = mix64(static_cast<uint64_t>(kx) ^
                                 (static_cast<uint64_t>(ky) * 0x9e3779b97f4a7c15ULL));
        const uint32_t tag = static_cast<uint32_t>(h >> 32);
        size_t pos = static_cast<size_t>(h) & mask;
        while (true) {
            const Slot& sl = slots[pos];
            if (sl.idx < 0) {
                slots[pos] = Slot{tag, i};
                keep.push_back(i);
                if (p.x < min_x) min_x = p.x;
                if (p.y < min_y) min_y = p.y;
                break;
            }
            if (sl.tag == tag) {
                const auto& first = pts[static_cast<size_t>(sl.idx)];
                const long long fkx = fast_llround_scaled(first.x * kInvDupTol);
                const long long fky = fast_llround_scaled(first.y * kInvDupTol);
                if (fkx == kx && fky == ky) {
                    if (std::abs(p.z - first.z) > ELEVATION_TOL ||
                        (check_design && std::abs(p.design_z - first.design_z) > ELEVATION_TOL)) {
                        if (check_finite) {
                            for (int rem = i + 1; rem < n; ++rem) {
                                check_one_finite(pts[static_cast<size_t>(rem)]);
                            }
                        }
                        throw std::runtime_error(
                            label + "测点坐标重复但高程不同: " + first.id + "(" + fmt3(first.z) + ") 与 " +
                            p.id + "(" + fmt3(p.z) + ") @ (" + fmt3(first.x) + ", " + fmt3(first.y) + ")");
                    }
                    ++ignored_count;
                    break;
                }
            }
            pos = (pos + 1) & mask;
        }
    }

    if (out_min_xy != nullptr && !keep.empty()) {
        *out_min_xy = {min_x, min_y};
    }
    if (ignored_count > 0) {
        warnings_.push_back("已忽略 " + std::to_string(ignored_count) + " 个完全重复的" + label + "测点");
    }
    return keep;
}

bool TINEarthworkCalculator::triangulate_design(
    std::vector<SurveyPoint>& out_pts,
    std::vector<Triangle>* prealloc_result_tris,
    XY* out_local_span) {
    XY min_xy{0.0, 0.0};
    auto uniq = unique_point_indices(points_, "", &min_xy, true);
    if (uniq.size() < 3) {
        throw std::runtime_error("至少需要 3 个不重复的测量点才能构建三角网");
    }

    const double ox = min_xy.x;
    const double oy = min_xy.y;
    origin_ = {ox, oy};

    std::vector<Breakline> local_bl;
    breakline_polylines_.clear();
    for (const auto& bl : breaklines_) {
        if (bl.points.size() < 2) continue;
        check_finite_points(bl.points, "特征线");
        Breakline copy = bl;
        std::vector<XY> poly;
        poly.reserve(copy.points.size());
        for (auto& pt : copy.points) {
            const double gx = pt.x;
            const double gy = pt.y;
            poly.push_back({gx, gy});
            pt.x = gx - ox;
            pt.y = gy - oy;
            if (!pt.has_design_z) {
                pt.design_z = design_plane_.has_value() ? design_plane_->elevation(gx, gy) : design_elevation_;
            }
            pt.delta_z = pt.z - pt.design_z;
        }
        breakline_polylines_.push_back(std::move(poly));
        local_bl.push_back(std::move(copy));
    }

    extra_points_.clear();
    out_pts.clear();
    std::vector<XY> out_local;
    std::vector<double> nat_z, des_z;
    std::vector<TriIndex> simplices_raw;
    bool triangles_preallocated = false;

    if (local_bl.empty()) {
        // 零冗余拷贝直通路径：十万点级构网直接一次填充并在无重复点时复用 points_ 避免 36MB+ SurveyPoint 拷贝
        const size_t nu = uniq.size();
        out_local.reserve(nu);
        nat_z.reserve(nu);
        des_z.reserve(nu);
        double max_lx = 0.0;
        double max_ly = 0.0;
        if (nu == points_.size()) {
            for (size_t i = 0; i < nu; ++i) {
                const SurveyPoint& gp = points_[i];
                const double lx = gp.x - ox;
                const double ly = gp.y - oy;
                out_local.push_back({lx, ly});
                if (lx > max_lx) max_lx = lx;
                if (ly > max_ly) max_ly = ly;
                nat_z.push_back(gp.z);
                des_z.push_back(gp.design_z);
            }
        } else {
            out_pts.reserve(nu);
            for (size_t i = 0; i < nu; ++i) {
                const SurveyPoint& gp = points_[static_cast<size_t>(uniq[i])];
                const double lx = gp.x - ox;
                const double ly = gp.y - oy;
                out_local.push_back({lx, ly});
                if (lx > max_lx) max_lx = lx;
                if (ly > max_ly) max_ly = ly;
                nat_z.push_back(gp.z);
                des_z.push_back(gp.design_z);
                out_pts.push_back(gp);
            }
        }
        if (out_local_span != nullptr) {
            *out_local_span = {max_lx, max_ly};
        }
        unique_to_input_idx_ = std::move(uniq);

        // 双核流水线重叠：Core 0 执行单线程 Delaunay 构网的同时，Core 1 预分配并预缺页 triangles_（及 result.triangles）
        // 依据欧拉公式 nt = 2*nu - 2 - h < 2*nu，后续仅需 O(1) 截断缩容，零重分配与零数据竞争（nu >= 8192 对应 >= 16384 面）
        const unsigned pre_threads = detail::resolve_thread_count(num_threads_, nu, 4096);
        if (pre_threads >= 2u) {
            const size_t est_nt = nu * 2;
            std::exception_ptr pre_ex = nullptr;
            std::thread pre_worker([&, est_nt]() {
                try {
                    triangles_.clear();
                    triangles_.resize(est_nt);
                    if (prealloc_result_tris != nullptr) {
                        prealloc_result_tris->clear();
                        prealloc_result_tris->resize(est_nt);
                    }
                } catch (...) {
                    pre_ex = std::current_exception();
                }
            });
            struct JoinGuard {
                std::thread& t;
                ~JoinGuard() {
                    if (t.joinable()) t.join();
                }
            } guard{pre_worker};
            (void)guard;

            try {
                simplices_raw = build_delaunay(out_local);
            } catch (...) {
                if (pre_worker.joinable()) pre_worker.join();
                clear_mesh_state();
                if (prealloc_result_tris != nullptr) prealloc_result_tris->clear();
                throw;
            }
            if (pre_worker.joinable()) pre_worker.join();
            if (pre_ex) {
                clear_mesh_state();
                if (prealloc_result_tris != nullptr) prealloc_result_tris->clear();
                std::rethrow_exception(pre_ex);
            }
            triangles_preallocated = true;
        } else {
            simplices_raw = build_delaunay(out_local);
        }
    } else {
        std::vector<SurveyPoint> base_local;
        base_local.reserve(uniq.size());
        for (int idx : uniq) {
            SurveyPoint pt = points_[static_cast<size_t>(idx)];
            pt.x -= ox;
            pt.y -= oy;
            base_local.push_back(std::move(pt));
        }

        auto cdt = build_constrained_delaunay(base_local, local_bl, DUPLICATE_TOL);
        unique_to_input_idx_.assign(cdt.all_points.size(), -1);
        for (size_t i = 0; i < uniq.size() && i < unique_to_input_idx_.size(); ++i) {
            unique_to_input_idx_[i] = uniq[i];
        }
        out_pts.reserve(cdt.all_points.size());
        out_local.reserve(cdt.all_points.size());
        nat_z.resize(cdt.all_points.size());
        des_z.resize(cdt.all_points.size());
        for (size_t i = 0; i < cdt.all_points.size(); ++i) {
            SurveyPoint gp = std::move(cdt.all_points[i]);
            out_local.push_back({gp.x, gp.y});
            gp.x += ox;
            gp.y += oy;
            if (static_cast<int>(i) >= cdt.base_point_count) {
                if (!gp.has_design_z) {
                    gp.design_z = design_plane_.has_value() ? design_plane_->elevation(gp.x, gp.y) : design_elevation_;
                }
                gp.delta_z = gp.z - gp.design_z;
                extra_points_.push_back(gp);
            }
            nat_z[i] = gp.z;
            des_z[i] = gp.design_z;
            out_pts.push_back(std::move(gp));
        }
        simplices_raw = std::move(cdt.simplices);
    }

    // 过滤超长外缘三角形
    std::vector<TriIndex> out_tris;
    if (max_edge_length_ <= 0.0) {
        out_tris = std::move(simplices_raw);
    } else {
        const double max_len2 = max_edge_length_ * max_edge_length_;
        out_tris.reserve(simplices_raw.size());
        for (const auto& t : simplices_raw) {
            const XY& a = out_local[static_cast<size_t>(t.a)];
            const XY& b = out_local[static_cast<size_t>(t.b)];
            const XY& c = out_local[static_cast<size_t>(t.c)];
            if (edge_exceeds_max(a, b, max_edge_length_, max_len2) ||
                edge_exceeds_max(b, c, max_edge_length_, max_len2) ||
                edge_exceeds_max(c, a, max_edge_length_, max_len2)) {
                trimmed_triangles_.push_back({to_global(a), to_global(b), to_global(c)});
                continue;
            }
            out_tris.push_back(t);
        }
    }

    if (out_tris.empty()) {
        clear_mesh_state();
        if (prealloc_result_tris != nullptr) prealloc_result_tris->clear();
        throw std::runtime_error("所有三角形均因最大边长限制被剔除，请增大最大边长阈值");
    }

    // 直接右值移入 tin_a_，免除 50 万点级 20MB (out_local + out_tris) 二次拷贝
    tin_a_.build(std::move(out_local), std::move(out_tris), std::move(nat_z), std::move(des_z));
    tin_b_ = TinSurface{};
    active_design_mode_ = ActiveDesignMode::FromTin;
    overlap_ratio_.reset();
    return triangles_preallocated;
}

void TINEarthworkCalculator::triangulate_compare(
    std::vector<SurveyPoint>& out_pts, std::vector<XY>& out_local, std::vector<TriIndex>& out_tris) {

    if (compare_points_.size() < 3) {
        throw std::runtime_error("两期对比时后期测量至少需要 3 个测点");
    }
    check_finite_points(compare_points_, "后期");

    XY min_a{0.0, 0.0};
    XY min_b{0.0, 0.0};
    auto uniq_a = unique_point_indices(points_, "前期", &min_a, false, false);
    auto uniq_b = unique_point_indices(compare_points_, "后期", &min_b, false, false);
    if (uniq_a.size() < 3) {
        throw std::runtime_error("两期对比时前期测量至少需要 3 个不重复的测点");
    }
    if (uniq_b.size() < 3) {
        throw std::runtime_error("两期对比时后期测量至少需要 3 个不重复的测点");
    }

    const double ox = std::min(min_a.x, min_b.x);
    const double oy = std::min(min_a.y, min_b.y);
    origin_ = {ox, oy};

    std::vector<XY> local_a(uniq_a.size()), local_b(uniq_b.size());
    std::vector<double> za(uniq_a.size()), zb(uniq_b.size());
    double minx = std::numeric_limits<double>::infinity();
    double maxx = -std::numeric_limits<double>::infinity();
    double miny = std::numeric_limits<double>::infinity();
    double maxy = -std::numeric_limits<double>::infinity();
    for (size_t k = 0; k < uniq_a.size(); ++k) {
        const auto& p = points_[static_cast<size_t>(uniq_a[k])];
        local_a[k] = {p.x - ox, p.y - oy};
        za[k] = p.z;
        minx = std::min(minx, local_a[k].x); maxx = std::max(maxx, local_a[k].x);
        miny = std::min(miny, local_a[k].y); maxy = std::max(maxy, local_a[k].y);
    }
    for (size_t k = 0; k < uniq_b.size(); ++k) {
        const auto& p = compare_points_[static_cast<size_t>(uniq_b[k])];
        local_b[k] = {p.x - ox, p.y - oy};
        zb[k] = p.z;
        minx = std::min(minx, local_b[k].x); maxx = std::max(maxx, local_b[k].x);
        miny = std::min(miny, local_b[k].y); maxy = std::max(maxy, local_b[k].y);
    }

    std::vector<TriIndex> raw_a, raw_b;
    const unsigned del_threads = detail::resolve_thread_count(
        num_threads_, std::max(local_a.size(), local_b.size()), 1024);
    if (del_threads >= 2u && std::max(local_a.size(), local_b.size()) >= 2048) {
        std::exception_ptr ep_b = nullptr;
        std::thread tb([&]() {
            try {
                raw_b = build_delaunay(local_b);
            } catch (...) {
                ep_b = std::current_exception();
            }
        });
        std::exception_ptr ep_a = nullptr;
        try {
            raw_a = build_delaunay(local_a);
        } catch (...) {
            ep_a = std::current_exception();
        }
        tb.join();
        if (ep_a) std::rethrow_exception(ep_a);
        if (ep_b) std::rethrow_exception(ep_b);
    } else {
        raw_a = build_delaunay(local_a);
        raw_b = build_delaunay(local_b);
    }

    std::vector<TriIndex> simp_a, simp_b;
    simp_a.reserve(raw_a.size());
    simp_b.reserve(raw_b.size());
    const double max_len2 = max_edge_length_ * max_edge_length_;
    for (const auto& t : raw_a) {
        if (max_edge_length_ > 0.0) {
            const XY& a = local_a[static_cast<size_t>(t.a)];
            const XY& b = local_a[static_cast<size_t>(t.b)];
            const XY& c = local_a[static_cast<size_t>(t.c)];
            if (edge_exceeds_max(a, b, max_edge_length_, max_len2) ||
                edge_exceeds_max(b, c, max_edge_length_, max_len2) ||
                edge_exceeds_max(c, a, max_edge_length_, max_len2)) {
                trimmed_triangles_.push_back({to_global(a), to_global(b), to_global(c)});
                continue;
            }
        }
        simp_a.push_back(t);
    }
    for (const auto& t : raw_b) {
        if (max_edge_length_ > 0.0) {
            const XY& a = local_b[static_cast<size_t>(t.a)];
            const XY& b = local_b[static_cast<size_t>(t.b)];
            const XY& c = local_b[static_cast<size_t>(t.c)];
            if (edge_exceeds_max(a, b, max_edge_length_, max_len2) ||
                edge_exceeds_max(b, c, max_edge_length_, max_len2) ||
                edge_exceeds_max(c, a, max_edge_length_, max_len2)) {
                trimmed_triangles_.push_back({to_global(a), to_global(b), to_global(c)});
                continue;
            }
        }
        simp_b.push_back(t);
    }

    double extent = std::max({maxx - minx, maxy - miny, 1.0});
    double area_tol = (extent * 1e-9) * extent * 1e-3;
    double key_tol = extent * 1e-9;

    // 计算两个三角网的精确交集细胞单元
    struct Box { double x0, y0, x1, y1; };
    std::vector<Box> box_a(simp_a.size()), box_b(simp_b.size());
    std::vector<PlaneCoeff> planes_a(simp_a.size()), planes_b(simp_b.size());
    NeumaierSum hull_a_acc;

    for (size_t i = 0; i < simp_a.size(); ++i) {
        const auto& t = simp_a[i];
        const XY &p0 = local_a[static_cast<size_t>(t.a)], &p1 = local_a[static_cast<size_t>(t.b)], &p2 = local_a[static_cast<size_t>(t.c)];
        box_a[i] = {std::min({p0.x, p1.x, p2.x}), std::min({p0.y, p1.y, p2.y}),
                    std::max({p0.x, p1.x, p2.x}), std::max({p0.y, p1.y, p2.y})};
        planes_a[i] = compute_tri_plane(p0, p1, p2, za[static_cast<size_t>(t.a)], za[static_cast<size_t>(t.b)], za[static_cast<size_t>(t.c)]);
        hull_a_acc.add(triangle_area_accurate(p0, p1, p2));
    }
    const double hull_a_area = hull_a_acc.value();
    for (size_t j = 0; j < simp_b.size(); ++j) {
        const auto& t = simp_b[j];
        const XY &p0 = local_b[static_cast<size_t>(t.a)], &p1 = local_b[static_cast<size_t>(t.b)], &p2 = local_b[static_cast<size_t>(t.c)];
        box_b[j] = {std::min({p0.x, p1.x, p2.x}), std::min({p0.y, p1.y, p2.y}),
                    std::max({p0.x, p1.x, p2.x}), std::max({p0.y, p1.y, p2.y})};
        planes_b[j] = compute_tri_plane(p0, p1, p2, zb[static_cast<size_t>(t.a)], zb[static_cast<size_t>(t.b)], zb[static_cast<size_t>(t.c)]);
    }

    struct PairLLHash {
        size_t operator()(const std::pair<long long, long long>& k) const noexcept {
            uint64_t a = static_cast<uint64_t>(k.first) * 0x9e3779b97f4a7c15ULL;
            uint64_t b = static_cast<uint64_t>(k.second) * 0xbf58476d1ce4e5b9ULL;
            uint64_t h = a ^ (b + 0x9e3779b97f4a7c15ULL + (a << 6) + (a >> 2));
            h ^= h >> 33;
            h *= 0xff51afd7ed558ccdULL;
            return static_cast<size_t>(h ^ (h >> 33));
        }
    };

    auto make_key = [&](const XY& p) {
        return std::make_pair(
            static_cast<long long>(std::llround(p.x / key_tol)),
            static_cast<long long>(std::llround(p.y / key_tol)));
    };

    std::unordered_map<std::pair<long long, long long>, std::string, PairLLHash> names;
    std::unordered_map<std::pair<long long, long long>, int, PairLLHash> input_idx_a;
    names.reserve((uniq_a.size() + uniq_b.size()) * 2 + 16);
    input_idx_a.reserve(uniq_a.size() * 2 + 16);
    for (size_t k = 0; k < uniq_b.size(); ++k) {
        names[make_key(local_b[k])] = "后期-" + compare_points_[static_cast<size_t>(uniq_b[k])].id;
    }
    for (size_t k = 0; k < uniq_a.size(); ++k) {
        auto ka = make_key(local_a[k]);
        names[ka] = points_[static_cast<size_t>(uniq_a[k])].id;
        input_idx_a[ka] = uniq_a[k];
    }

    // 2D 均匀 CSR 空间网格索引（将 O(Ta * Tb) 降为 O(Ta + Tb)）+ 确定性多线程并行求交
    const int grid_res = std::clamp(static_cast<int>(std::sqrt(static_cast<double>(simp_b.size()))), 8, 256);
    const double g_span_x = std::max(maxx - minx, 1e-6);
    const double g_span_y = std::max(maxy - miny, 1e-6);
    const double inv_gx = static_cast<double>(grid_res) / g_span_x;
    const double inv_gy = static_cast<double>(grid_res) / g_span_y;
    const int num_gcells = grid_res * grid_res;

    auto box_to_cells = [&](const Box& b, int& gx0, int& gx1, int& gy0, int& gy1) noexcept {
        gx0 = std::clamp(static_cast<int>((b.x0 - minx) * inv_gx - 1e-9), 0, grid_res - 1);
        gx1 = std::clamp(static_cast<int>((b.x1 - minx) * inv_gx + 1e-9), 0, grid_res - 1);
        gy0 = std::clamp(static_cast<int>((b.y0 - miny) * inv_gy - 1e-9), 0, grid_res - 1);
        gy1 = std::clamp(static_cast<int>((b.y1 - miny) * inv_gy + 1e-9), 0, grid_res - 1);
    };

    std::vector<int> cell_off(static_cast<size_t>(num_gcells + 1), 0);
    struct CellSpan { int gx0, gx1, gy0, gy1; };
    std::vector<CellSpan> b_spans(simp_b.size());
    for (size_t jb = 0; jb < simp_b.size(); ++jb) {
        CellSpan sp{};
        box_to_cells(box_b[jb], sp.gx0, sp.gx1, sp.gy0, sp.gy1);
        b_spans[jb] = sp;
        for (int gy = sp.gy0; gy <= sp.gy1; ++gy) {
            const int row = gy * grid_res;
            for (int gx = sp.gx0; gx <= sp.gx1; ++gx) {
                ++cell_off[static_cast<size_t>(row + gx + 1)];
            }
        }
    }
    for (int c = 1; c <= num_gcells; ++c) {
        cell_off[static_cast<size_t>(c)] += cell_off[static_cast<size_t>(c - 1)];
    }
    std::vector<int> cell_items(static_cast<size_t>(cell_off.back()));
    std::vector<int> write_cur = cell_off;
    for (size_t jb = 0; jb < simp_b.size(); ++jb) {
        const auto& sp = b_spans[jb];
        for (int gy = sp.gy0; gy <= sp.gy1; ++gy) {
            const int row = gy * grid_res;
            for (int gx = sp.gx0; gx <= sp.gx1; ++gx) {
                cell_items[static_cast<size_t>(write_cur[static_cast<size_t>(row + gx)]++)] = static_cast<int>(jb);
            }
        }
    }

    struct OverlayCell {
        size_t ia = 0;
        size_t jb = 0;
        double cell_area = 0.0;
        uint8_t nverts = 0;
        XY verts[8]{};
    };

    auto clip_tri_tri_stack = [](const XY a[3], const XY b[3], XY out_verts[8]) noexcept -> int {
        XY tri_a[3] = {a[0], a[1], a[2]};
        const double oa = robust_orient2d(tri_a[0], tri_a[1], tri_a[2]);
        if (oa == 0.0 || !std::isfinite(oa)) return 0;
        if (oa < 0.0) std::swap(tri_a[1], tri_a[2]);
        XY tri_b[3] = {b[0], b[1], b[2]};
        const double ob = robust_orient2d(tri_b[0], tri_b[1], tri_b[2]);
        if (ob == 0.0 || !std::isfinite(ob)) return 0;
        if (ob < 0.0) std::swap(tri_b[1], tri_b[2]);

        XY cur[8] = {tri_a[0], tri_a[1], tri_a[2]};
        int n = 3;
        XY nxt[8];
        double side[8];

        for (int e = 0; e < 3; ++e) {
            const XY& s = tri_b[e];
            const XY& t = tri_b[(e + 1 == 3) ? 0 : (e + 1)];
            const double ex = t.x - s.x;
            const double ey = t.y - s.y;
            bool all_in = true, any_in = false;
            for (int i = 0; i < n; ++i) {
                double dl = ex * (cur[i].y - s.y);
                double dr = ey * (cur[i].x - s.x);
                double sv = dl - dr;
                double dsum = std::abs(dl) + std::abs(dr);
                if (dsum > 0.0 && std::abs(sv) < 3.3306690738754716e-16 * dsum) {
                    sv = robust_orient2d(s, t, cur[i]);
                }
                side[i] = sv;
                bool ins = (sv >= 0.0);
                all_in = all_in && ins;
                any_in = any_in || ins;
            }
            if (!any_in) return 0;
            if (all_in) continue;

            int nn = 0;
            auto push_nxt = [&](const XY& pt) noexcept {
                if ((nn == 0 || nxt[nn - 1] != pt) && nn < 8) {
                    nxt[nn++] = pt;
                }
            };
            for (int i = 0; i < n; ++i) {
                int j = (i + 1 == n) ? 0 : (i + 1);
                double si = side[i], sj = side[j];
                bool in_i = (si >= 0.0), in_j = (sj >= 0.0);
                if (in_i) {
                    push_nxt(cur[i]);
                }
                if (in_i != in_j && si != 0.0 && sj != 0.0) {
                    push_nxt(intersect_edge_sym(cur[i], cur[j], si, sj));
                }
            }
            while (nn >= 2 && nxt[0] == nxt[nn - 1]) {
                --nn;
            }
            if (nn < 3) return 0;
            for (int i = 0; i < nn; ++i) cur[i] = nxt[i];
            n = nn;
        }
        for (int i = 0; i < n; ++i) out_verts[i] = cur[i];
        return n;
    };

    const unsigned ov_threads = detail::resolve_thread_count(num_threads_, simp_a.size(), 256);
    std::vector<std::vector<OverlayCell>> worker_cells(ov_threads);

    detail::parallel_for_chunks(simp_a.size(), ov_threads, [&](unsigned tid, size_t begin, size_t end) {
        auto& out_buf = worker_cells[tid];
        out_buf.reserve((end - begin) * 3);
        std::vector<uint32_t> visit_stamp(simp_b.size(), 0);
        uint32_t stamp = 0;
        std::vector<size_t> cands;
        cands.reserve(32);

        for (size_t ia = begin; ia < end; ++ia) {
            const auto& ta = simp_a[ia];
            const Box& ba = box_a[ia];
            const XY poly_a[3] = {
                local_a[static_cast<size_t>(ta.a)],
                local_a[static_cast<size_t>(ta.b)],
                local_a[static_cast<size_t>(ta.c)]
            };

            int gx0 = 0, gx1 = 0, gy0 = 0, gy1 = 0;
            box_to_cells(ba, gx0, gx1, gy0, gy1);
            if (++stamp == 0) {
                std::fill(visit_stamp.begin(), visit_stamp.end(), 0);
                stamp = 1;
            }
            cands.clear();
            for (int gy = gy0; gy <= gy1; ++gy) {
                const int row = gy * grid_res;
                for (int gx = gx0; gx <= gx1; ++gx) {
                    const int cell = row + gx;
                    const int cb = cell_off[static_cast<size_t>(cell)];
                    const int ce = cell_off[static_cast<size_t>(cell + 1)];
                    for (int k = cb; k < ce; ++k) {
                        size_t jb = static_cast<size_t>(cell_items[static_cast<size_t>(k)]);
                        if (visit_stamp[jb] != stamp) {
                            visit_stamp[jb] = stamp;
                            cands.push_back(jb);
                        }
                    }
                }
            }
            if (cands.size() > 1) {
                std::sort(cands.begin(), cands.end());
            }
            for (size_t jb : cands) {
                const Box& bb = box_b[jb];
                if (ba.x1 < bb.x0 || ba.x0 > bb.x1 || ba.y1 < bb.y0 || ba.y0 > bb.y1) {
                    continue;
                }
                const auto& tb = simp_b[jb];
                const XY poly_b[3] = {
                    local_b[static_cast<size_t>(tb.a)],
                    local_b[static_cast<size_t>(tb.b)],
                    local_b[static_cast<size_t>(tb.c)]
                };
                OverlayCell cell;
                int nv = clip_tri_tri_stack(poly_a, poly_b, cell.verts);
                if (nv < 3) continue;
                double area2 = 0.0;
                const XY& v0 = cell.verts[0];
                for (int k = 1; k + 1 < nv; ++k) {
                    area2 += (cell.verts[k].x - v0.x) * (cell.verts[k + 1].y - v0.y) -
                             (cell.verts[k + 1].x - v0.x) * (cell.verts[k].y - v0.y);
                }
                double cell_area = std::abs(area2) * 0.5;
                if (cell_area <= area_tol) continue;
                cell.ia = ia;
                cell.jb = jb;
                cell.cell_area = cell_area;
                cell.nverts = static_cast<uint8_t>(nv);
                out_buf.push_back(cell);
            }
        }
    });

    size_t total_cells = 0;
    for (const auto& wc : worker_cells) total_cells += wc.size();

    std::unordered_map<std::pair<long long, long long>, int, PairLLHash> vert_map;
    vert_map.reserve(total_cells * 3 + 32);
    out_pts.clear();
    out_local.clear();
    out_tris.clear();
    unique_to_input_idx_.clear();
    out_pts.reserve(total_cells * 2 + 16);
    out_local.reserve(total_cells * 2 + 16);
    out_tris.reserve(total_cells * 2 + 16);
    unique_to_input_idx_.reserve(total_cells * 2 + 16);
    int crossing_id = 0;
    NeumaierSum overlap_area_acc;

    std::vector<int> ring_idx;
    ring_idx.reserve(8);

    // 按严格升序 (ia, jb) 确定性汇总顶点与三角面，保证单线程与多线程结果位级一致
    for (const auto& wc : worker_cells) {
        for (const auto& cell : wc) {
            overlap_area_acc.add(cell.cell_area);
            ring_idx.clear();
            const auto& pa = planes_a[cell.ia];
            const auto& pb = planes_b[cell.jb];
            for (uint8_t vi = 0; vi < cell.nverts; ++vi) {
                const XY& v = cell.verts[vi];
                auto key = make_key(v);
                auto it = vert_map.find(key);
                int idx = -1;
                if (it != vert_map.end()) {
                    idx = it->second;
                } else {
                    idx = static_cast<int>(out_pts.size());
                    vert_map.emplace(key, idx);
                    double z1 = pa.eval(v);
                    double z2 = pb.eval(v);
                    auto nit = names.find(key);
                    std::string pid = (nit != names.end()) ? nit->second : ("交点" + std::to_string(++crossing_id));
                    auto iit = input_idx_a.find(key);
                    unique_to_input_idx_.push_back((iit != input_idx_a.end()) ? iit->second : -1);
                    out_local.push_back(v);
                    out_pts.push_back(SurveyPoint{pid, v.x + ox, v.y + oy, z1, z2, z1 - z2, true});
                }
                if (ring_idx.empty() || ring_idx.back() != idx) {
                    ring_idx.push_back(idx);
                }
            }
            if (ring_idx.size() >= 2 && ring_idx.front() == ring_idx.back()) {
                ring_idx.pop_back();
            }
            for (size_t k = 1; k + 1 < ring_idx.size(); ++k) {
                int i0 = ring_idx[0], i1 = ring_idx[k], i2 = ring_idx[k + 1];
                double a3 = triangle_area_accurate(
                    out_local[static_cast<size_t>(i0)],
                    out_local[static_cast<size_t>(i1)],
                    out_local[static_cast<size_t>(i2)]);
                if (a3 > area_tol) {
                    out_tris.push_back({i0, i1, i2});
                }
            }
        }
    }
    const double overlap_area = overlap_area_acc.value();

    if (out_tris.empty()) {
        clear_mesh_state();
        throw std::runtime_error("前期和后期测量的范围没有重叠，无法对比。请检查坐标系与 X/Y 方向是否一致");
    }
    auto za_copy = za;
    auto zb_copy = zb;
    tin_a_.build(std::move(local_a), std::move(simp_a), std::move(za), std::move(za_copy));
    tin_b_.build(std::move(local_b), std::move(simp_b), std::move(zb), std::move(zb_copy));
    active_design_mode_ = ActiveDesignMode::FromTin;
    if (hull_a_area > 0.0) {
        overlap_ratio_ = overlap_area / hull_a_area;
    }
}

std::vector<XY> TINEarthworkCalculator::prepare_boundary() const {
    if (boundary_.empty()) return {};
    std::vector<XY> shifted;
    shifted.reserve(boundary_.size());
    for (const auto& p : boundary_) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            throw std::runtime_error("计算边界含有非数字坐标");
        }
        shifted.push_back({p.x - origin_.x, p.y - origin_.y});
    }
    auto ring = normalize_ring(shifted);
    if (ring.size() < 3) {
        throw std::runtime_error("计算边界无效：至少需要 3 个不重复的顶点");
    }
    if (ring_self_intersects(ring)) {
        throw std::runtime_error("计算边界的边线相互交叉，请在边界页修正后再计算");
    }
    if (std::abs(signed_area(ring)) <= 0.0) {
        throw std::runtime_error("计算边界无效：顶点共线，围不成面积");
    }
    return ring;
}

std::vector<std::vector<XY>> TINEarthworkCalculator::prepare_holes(const std::vector<XY>& ring) const {
    std::vector<std::vector<XY>> out;
    out.reserve(holes_.size());
    for (const auto& raw : holes_) {
        std::vector<XY> shifted;
        shifted.reserve(raw.size());
        for (const auto& pt : raw) {
            if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) {
                throw std::runtime_error("挖空区含有非数字坐标");
            }
            shifted.push_back({pt.x - origin_.x, pt.y - origin_.y});
        }
        auto h = normalize_ring(shifted);
        if (!validate_holes_) {
            if (h.size() >= 3 && std::abs(signed_area(h)) > 0.0) {
                out.push_back(std::move(h));
            }
            continue;
        }
        if (h.size() < 3 || std::abs(signed_area(h)) <= 0.0) {
            throw std::runtime_error("挖空区无效：至少需要 3 个不共线顶点");
        }
        if (ring_self_intersects(h)) {
            throw std::runtime_error("挖空区的边线相互交叉，请修正后再计算");
        }
        if (!ring.empty() && !ring_inside_ring(h, ring)) {
            throw std::runtime_error("挖空区必须位于计算边界内部");
        }
        for (const auto& other : out) {
            if (rings_overlap(h, other)) {
                throw std::runtime_error("多个挖空区相互重叠，请合并后再计算");
            }
        }
        out.push_back(std::move(h));
    }
    return out;
}

bool TINEarthworkCalculator::prepare_clip_geometry(
    const std::vector<XY>& local,
    const std::vector<TriIndex>& simplices,
    std::vector<uint8_t>& outside,
    std::vector<uint8_t>& clipped_flag,
    const XY* known_local_span) {

    regions_.clear();
    hole_regions_.clear();

    double extent = 1.0;
    if (known_local_span != nullptr) {
        extent = std::max({known_local_span->x, known_local_span->y, 1.0});
    } else if (!local.empty()) {
        double xmin = local[0].x, xmax = local[0].x;
        double ymin = local[0].y, ymax = local[0].y;
        for (const auto& lp : local) {
            xmin = std::min(xmin, lp.x);
            xmax = std::max(xmax, lp.x);
            ymin = std::min(ymin, lp.y);
            ymax = std::max(ymax, lp.y);
        }
        extent = std::max({xmax - xmin, ymax - ymin, 1.0});
    }
    eps_ = extent * 1e-9;
    double area_tol = eps_ * extent * 1e-3;

    ring_ = prepare_boundary();
    boundary_area_ = ring_.empty() ? 0.0 : std::abs(signed_area(ring_));
    hole_rings_ = prepare_holes(ring_);
    hole_area_ = 0.0;
    for (const auto& h : hole_rings_) {
        hole_area_ += std::abs(signed_area(h));
    }
    if (!ring_.empty()) {
        boundary_area_ = std::max(0.0, boundary_area_ - hole_area_);
    }

    const int nt = static_cast<int>(simplices.size());
    const bool has_clip_geom = !ring_.empty() || !hole_rings_.empty();
    outside.clear();
    clipped_flag.clear();

    if (has_clip_geom) {
        outside.assign(static_cast<size_t>(nt), 0);
        clipped_flag.assign(static_cast<size_t>(nt), 0);
        RingQueryAccel ring_accel;
        if (!ring_.empty()) {
            ring_accel.build(ring_);
        }
        std::vector<RingQueryAccel> hole_accels(hole_rings_.size());
        for (size_t hi = 0; hi < hole_rings_.size(); ++hi) {
            hole_accels[hi].build(hole_rings_[hi]);
        }
        const size_t geom_edges = ring_.size() + hole_rings_.size() * 8;
        const size_t min_per_thread = (geom_edges >= 24) ? 512 : 2048;
        const unsigned clip_threads = detail::resolve_thread_count(
            num_threads_, static_cast<size_t>(nt), min_per_thread);

        std::vector<std::vector<std::pair<int, std::vector<XY>>>> w_regions(clip_threads);
        std::vector<std::vector<std::pair<int, std::vector<std::vector<XY>>>>> w_holes(clip_threads);

        detail::parallel_for_chunks(static_cast<size_t>(nt), clip_threads, [&](unsigned tid, size_t begin, size_t end) {
            auto& loc_reg = w_regions[tid];
            auto& loc_hol = w_holes[tid];
            std::vector<XY> reg_poly;
            std::vector<std::vector<XY>> hol_polys;
            for (size_t idx = begin; idx < end; ++idx) {
                const int i = static_cast<int>(idx);
                const auto& t = simplices[idx];
                const XY& p0 = local[static_cast<size_t>(t.a)];
                const XY& p1 = local[static_cast<size_t>(t.b)];
                const XY& p2 = local[static_cast<size_t>(t.c)];
                const double txmin = std::min({p0.x, p1.x, p2.x});
                const double txmax = std::max({p0.x, p1.x, p2.x});
                const double tymin = std::min({p0.y, p1.y, p2.y});
                const double tymax = std::max({p0.y, p1.y, p2.y});

                bool has_reg_poly = false;
                double region_area = -1.0;

                if (!ring_.empty()) {
                    const RingBox& rbox = ring_accel.box;
                    if (txmax < rbox.x0 - eps_ || txmin > rbox.x1 + eps_ ||
                        tymax < rbox.y0 - eps_ || tymin > rbox.y1 + eps_) {
                        outside[idx] = 1;
                        continue;
                    }
                    if (!ring_accel.touches(p0, p1, p2, txmin, txmax, tymin, tymax, eps_)) {
                        XY centroid{(p0.x + p1.x + p2.x) / 3.0, (p0.y + p1.y + p2.y) / 3.0};
                        if (!ring_accel.contains(centroid)) {
                            outside[idx] = 1;
                            continue;
                        }
                    } else {
                        reg_poly = clip_ring_to_triangle(ring_, p0, p1, p2);
                        double r_area = std::abs(signed_area(reg_poly));
                        double full_area = triangle_area_accurate(p0, p1, p2);
                        if (r_area <= area_tol) {
                            outside[idx] = 1;
                            continue;
                        }
                        if (full_area - r_area > area_tol + full_area * 1e-9) {
                            has_reg_poly = true;
                            region_area = r_area;
                        } else {
                            region_area = full_area;
                        }
                    }
                }

                bool is_out = false;
                hol_polys.clear();
                double holes_sum = 0.0;
                for (size_t hi = 0; hi < hole_rings_.size(); ++hi) {
                    const auto& haccel = hole_accels[hi];
                    const RingBox& hbox = haccel.box;
                    if (txmax < hbox.x0 - eps_ || txmin > hbox.x1 + eps_ ||
                        tymax < hbox.y0 - eps_ || tymin > hbox.y1 + eps_) {
                        continue;
                    }
                    const auto& hole = hole_rings_[hi];
                    if (!haccel.touches(p0, p1, p2, txmin, txmax, tymin, tymax, eps_)) {
                        XY centroid{(p0.x + p1.x + p2.x) / 3.0, (p0.y + p1.y + p2.y) / 3.0};
                        if (haccel.contains(centroid)) {
                            is_out = true;
                            break;
                        }
                    } else {
                        auto piece = clip_ring_to_triangle(hole, p0, p1, p2);
                        double piece_area = std::abs(signed_area(piece));
                        if (piece_area <= area_tol) continue;
                        if (region_area < 0.0) {
                            region_area = triangle_area_accurate(p0, p1, p2);
                        }
                        hol_polys.push_back(std::move(piece));
                        holes_sum += piece_area;
                        if (region_area - holes_sum <= area_tol + region_area * 1e-9) {
                            is_out = true;
                            break;
                        }
                    }
                }
                if (is_out) {
                    outside[idx] = 1;
                    continue;
                }
                if (has_reg_poly) {
                    clipped_flag[idx] = 1;
                    loc_reg.emplace_back(i, std::move(reg_poly));
                }
                if (!hol_polys.empty()) {
                    clipped_flag[idx] = 1;
                    loc_hol.emplace_back(i, std::move(hol_polys));
                }
            }
        });

        for (auto& wr : w_regions) {
            for (auto& kv : wr) {
                regions_.emplace_hint(regions_.end(), kv.first, std::move(kv.second));
            }
        }
        for (auto& wh : w_holes) {
            for (auto& kv : wh) {
                hole_regions_.emplace_hint(hole_regions_.end(), kv.first, std::move(kv.second));
            }
        }
    }
    return has_clip_geom;
}

void TINEarthworkCalculator::classify(
    const std::vector<SurveyPoint>& pts,
    const std::vector<XY>& local,
    const std::vector<TriIndex>& simplices,
    bool triangles_preallocated,
    const XY* known_local_span) {

    std::vector<uint8_t> outside;
    std::vector<uint8_t> clipped_flag;
    bool has_clip_geom = false;
    try {
        has_clip_geom = prepare_clip_geometry(local, simplices, outside, clipped_flag, known_local_span);
    } catch (...) {
        clear_mesh_state();
        throw;
    }
    const size_t nt = simplices.size();

    const unsigned cnthreads = detail::resolve_thread_count(num_threads_, nt, 4096);
    if (!triangles_preallocated && cnthreads <= 1u) {
        triangles_.clear();
        triangles_.reserve(nt);
        for (size_t idx = 0; idx < nt; ++idx) {
            const auto& t = simplices[idx];
            triangles_.emplace_back();
            Triangle& tri = triangles_.back();
            tri.id = static_cast<int>(idx);
            tri.v0 = t.a;
            tri.v1 = t.b;
            tri.v2 = t.c;
            tri.p0 = pts[static_cast<size_t>(t.a)];
            tri.p1 = pts[static_cast<size_t>(t.b)];
            tri.p2 = pts[static_cast<size_t>(t.c)];
            tri.area = triangle_area_accurate(
                {tri.p0.x, tri.p0.y},
                {tri.p1.x, tri.p1.y},
                {tri.p2.x, tri.p2.y});
            tri.is_boundary = has_clip_geom ? (outside[idx] != 0) : false;
            tri.is_clipped = has_clip_geom ? (clipped_flag[idx] != 0) : false;
        }
    } else {
        if (triangles_preallocated) {
            triangles_.resize(nt); // O(1) 截断缩容，零重分配与零缺页
        } else {
            triangles_.clear();
            triangles_.resize(nt);
        }
        detail::parallel_for_chunks(nt, cnthreads, [&](unsigned /*tid*/, size_t begin, size_t end) {
            for (size_t idx = begin; idx < end; ++idx) {
                const auto& t = simplices[idx];
                Triangle& tri = triangles_[idx];
                tri.id = static_cast<int>(idx);
                tri.v0 = t.a;
                tri.v1 = t.b;
                tri.v2 = t.c;
                tri.p0 = pts[static_cast<size_t>(t.a)];
                tri.p1 = pts[static_cast<size_t>(t.b)];
                tri.p2 = pts[static_cast<size_t>(t.c)];
                tri.area = triangle_area_accurate(
                    {tri.p0.x, tri.p0.y},
                    {tri.p1.x, tri.p1.y},
                    {tri.p2.x, tri.p2.y});
                tri.is_boundary = has_clip_geom ? (outside[idx] != 0) : false;
                tri.is_clipped = has_clip_geom ? (clipped_flag[idx] != 0) : false;
            }
        });
    }
}

void TINEarthworkCalculator::build_tin() {
    if (points_.size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能构建三角网");
    }
    warnings_.clear();
    trimmed_triangles_.clear();

    std::vector<SurveyPoint> pts;
    if (!compare_points_.empty()) {
        check_finite_points(points_, "");
        std::vector<XY> local;
        std::vector<TriIndex> simplices;
        triangulate_compare(pts, local, simplices);
        classify(pts, local, simplices);
    } else {
        XY local_span{0.0, 0.0};
        const bool no_bl = breaklines_.empty();
        const bool prealloc = triangulate_design(pts, nullptr, no_bl ? &local_span : nullptr);
        const auto& pts_ref = pts.empty() ? points_ : pts;
        classify(pts_ref, tin_a_.points(), tin_a_.simplices(), prealloc, no_bl ? &local_span : nullptr);
    }
}

void TINEarthworkCalculator::build_from_mesh(
    const std::vector<SurveyPoint>& vertex_points, const std::vector<TriIndex>& simplices) {
    warnings_.clear();
    trimmed_triangles_.clear();
    design_minmax_valid_ = false;
    check_finite_points(vertex_points, "");
    if (vertex_points.empty() || simplices.empty()) {
        throw std::runtime_error("三角网顶点或单元为空");
    }
    const int n_verts = static_cast<int>(vertex_points.size());
    for (const auto& t : simplices) {
        if (t.a < 0 || t.a >= n_verts || t.b < 0 || t.b >= n_verts || t.c < 0 || t.c >= n_verts) {
            throw std::runtime_error("三角网单元顶点索引越界");
        }
    }
    double ox = vertex_points[0].x, oy = vertex_points[0].y;
    for (const auto& p : vertex_points) {
        ox = std::min(ox, p.x);
        oy = std::min(oy, p.y);
    }
    origin_ = {ox, oy};
    std::vector<XY> local(vertex_points.size());
    for (size_t i = 0; i < vertex_points.size(); ++i) {
        local[i] = {vertex_points[i].x - ox, vertex_points[i].y - oy};
    }
    unique_to_input_idx_.resize(vertex_points.size());
    for (size_t i = 0; i < vertex_points.size(); ++i) {
        unique_to_input_idx_[i] = static_cast<int>(i);
    }
    extra_points_.clear();
    breakline_polylines_.clear();
    overlap_ratio_.reset();
    tin_a_ = TinSurface{};
    tin_b_ = TinSurface{};
    active_design_mode_ = ActiveDesignMode::FromTin;
    classify(vertex_points, local, simplices);
}

std::vector<Segment> TINEarthworkCalculator::clip_local_to_region(int tri_id, const XY& ls, const XY& le) const {
    const bool clip_outer = !ring_.empty() && regions_.count(tri_id) > 0;
    const bool clip_hole = !hole_regions_.empty() && hole_regions_.count(tri_id) > 0;
    if (!clip_outer && !clip_hole) {
        return {{to_global(ls), to_global(le)}};
    }
    std::vector<Segment> segs = {{ls, le}};
    if (clip_outer) {
        segs = clip_segment_to_ring(ls, le, ring_, true);
    }
    if (clip_hole) {
        for (const auto& hole : hole_rings_) {
            std::vector<Segment> next;
            for (const auto& s : segs) {
                auto parts = clip_segment_to_ring(s.first, s.second, hole, false);
                next.insert(next.end(), parts.begin(), parts.end());
            }
            segs = std::move(next);
            if (segs.empty()) break;
        }
    }
    std::vector<Segment> out;
    out.reserve(segs.size());
    for (const auto& s : segs) {
        out.push_back({to_global(s.first), to_global(s.second)});
    }
    return out;
}

std::vector<Segment> TINEarthworkCalculator::clip_to_region(int tri_id, const XY& start, const XY& end) const {
    const bool clip_outer = !ring_.empty() && regions_.count(tri_id) > 0;
    const bool clip_hole = !hole_regions_.empty() && hole_regions_.count(tri_id) > 0;
    if (!clip_outer && !clip_hole) {
        return {{start, end}};
    }
    XY ls{start.x - origin_.x, start.y - origin_.y};
    XY le{end.x - origin_.x, end.y - origin_.y};
    return clip_local_to_region(tri_id, ls, le);
}

void TINEarthworkCalculator::subtract_holes(Triangle& tri) const {
    auto hit = hole_regions_.find(tri.id);
    if (hit == hole_regions_.end()) return;

    const XY v0{tri.p0.x - origin_.x, tri.p0.y - origin_.y};
    const XY v1{tri.p1.x - origin_.x, tri.p1.y - origin_.y};
    const XY v2{tri.p2.x - origin_.x, tri.p2.y - origin_.y};
    const double dz0 = tri.p0.delta_z;
    const double dz1 = tri.p1.delta_z;
    const double dz2 = tri.p2.delta_z;
    const double min_dz = std::min({dz0, dz1, dz2});
    const double max_dz = std::max({dz0, dz1, dz2});
    auto plane = linear_plane(
        {0.0, 0.0},
        {v1.x - v0.x, v1.y - v0.y},
        {v2.x - v0.x, v2.y - v0.y},
        dz0, dz1, dz2, eps_ * eps_);

    std::vector<double> vals;
    for (const auto& piece : hit->second) {
        vals.resize(piece.size());
        if (!plane.has_value()) {
            double avg = (dz0 + dz1 + dz2) / 3.0;
            std::fill(vals.begin(), vals.end(), avg);
        } else {
            auto [a, b, c] = *plane;
            for (size_t i = 0; i < piece.size(); ++i) {
                double val = a * (piece[i].x - v0.x) + b * (piece[i].y - v0.y) + c;
                vals[i] = std::clamp(val, min_dz, max_dz);
            }
        }
        bool has_pos = false, has_neg = false;
        for (double v : vals) {
            if (v > 0.0) has_pos = true;
            if (v < 0.0) has_neg = true;
        }
        const auto [area, vol] = polygon_integral(piece, vals);
        tri.area -= area;
        if (!has_pos && !has_neg) {
            (void)vol;
        } else if (!has_neg) {
            if (vol > 0.0) {
                tri.cut_volume -= vol;
                tri.cut_area -= area;
            }
        } else if (!has_pos) {
            if (vol < 0.0) {
                tri.fill_volume += vol;
                tri.fill_area -= area;
            }
        } else {
            (void)vol;
            auto [cut_poly, cut_vals] = clip_by_sign(piece, vals, true);
            auto [cut_a, cut_v] = polygon_integral(cut_poly, cut_vals);
            auto [fill_poly, fill_vals] = clip_by_sign(piece, vals, false);
            auto [fill_a, fill_v] = polygon_integral(fill_poly, fill_vals);
            if (cut_v > 0.0) {
                tri.cut_volume -= cut_v;
                tri.cut_area -= cut_a;
            }
            if (fill_v < 0.0) {
                tri.fill_volume += fill_v;
                tri.fill_area -= fill_a;
            }
        }
    }
    tri.area = std::max(0.0, tri.area);
    tri.cut_area = std::max(0.0, tri.cut_area);
    tri.fill_area = std::max(0.0, tri.fill_area);
    tri.cut_volume = std::max(0.0, tri.cut_volume);
    tri.fill_volume = std::max(0.0, tri.fill_volume);
    tri.volume = tri.cut_volume - tri.fill_volume;
    tri.avg_delta_z = (tri.area > 0.0) ? (tri.volume / tri.area) : 0.0;
}

void TINEarthworkCalculator::calculate_triangle(Triangle& tri) const {
    const double dz0 = tri.p0.delta_z;
    const double dz1 = tri.p1.delta_z;
    const double dz2 = tri.p2.delta_z;
    if (!std::isfinite(dz0) || !std::isfinite(dz1) || !std::isfinite(dz2)) {
        tri.area = tri.volume = tri.cut_volume = tri.fill_volume = 0.0;
        tri.cut_area = tri.fill_area = tri.avg_delta_z = 0.0;
        return;
    }

    const bool may_have_region = tri.is_clipped && !regions_.empty();
    auto reg_it = may_have_region ? regions_.find(tri.id) : regions_.end();
    if (reg_it == regions_.end()) {
        const bool may_have_hole = tri.is_clipped && !hole_regions_.empty();
        if (may_have_hole || !std::isfinite(tri.area) || tri.area <= 0.0) {
            tri.area = triangle_area_accurate(
                {tri.p0.x, tri.p0.y},
                {tri.p1.x, tri.p1.y},
                {tri.p2.x, tri.p2.y});
        }
        if (!std::isfinite(tri.area) || tri.area <= 0.0) {
            tri.area = 0.0;
            return;
        }

        const bool has_cut = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
        const bool has_fill = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
        if (!(has_cut && has_fill)) {
            tri.volume = tri.area * (dz0 + dz1 + dz2) / 3.0;
            if (tri.volume > 0.0) {
                tri.cut_volume = tri.volume;
                tri.cut_area = tri.area;
            } else if (tri.volume < 0.0) {
                tri.fill_volume = -tri.volume;
                tri.fill_area = tri.area;
            }
            tri.avg_delta_z = tri.volume / tri.area;
            if (may_have_hole) {
                subtract_holes(tri);
            }
            return;
        }

        // 未裁剪跨零混合三角形闭式解析剖分（零临时堆分配、全正项防相消，严格满足超薄层零线守恒）
        const XY g[3] = {{tri.p0.x, tri.p0.y}, {tri.p1.x, tri.p1.y}, {tri.p2.x, tri.p2.y}};
        const double d[3] = {dz0, dz1, dz2};
        const int n_pos = (dz0 > 0.0 ? 1 : 0) + (dz1 > 0.0 ? 1 : 0) + (dz2 > 0.0 ? 1 : 0);
        const int n_neg = (dz0 < 0.0 ? 1 : 0) + (dz1 < 0.0 ? 1 : 0) + (dz2 < 0.0 ? 1 : 0);
        const double area = tri.area;
        const double third_area = area / 3.0;
        XY z_start{0.0, 0.0};
        XY z_end{0.0, 0.0};

        if (n_pos == 1 && n_neg == 2) {
            const int s = (dz0 > 0.0) ? 0 : ((dz1 > 0.0) ? 1 : 2);
            const int a = (s + 1) % 3;
            const int b = (s + 2) % 3;
            const double u = d[s];
            const double v = -d[a];
            const double w = -d[b];
            double ta = 0.0, sa = 0.0, tb = 0.0, sb = 0.0;
            safe_split(u, v, ta, sa);
            safe_split(u, w, tb, sb);
            const XY qa = interp_edge(g[s], g[a], ta, sa);
            const XY qb = interp_edge(g[s], g[b], tb, sb);
            tri.cut_area = area * (ta * tb);
            tri.fill_area = area * (sa * sb + sa * tb + ta * sb);
            tri.cut_volume = third_area * (ta * tb * u);
            tri.fill_volume = third_area * (sa * v + sb * w + ta * sb * v);
            tri.cut_polygon.assign({g[s], qa, qb});
            tri.fill_polygon.assign({qa, g[a], g[b], qb});
            z_start = qa;
            z_end = qb;
        } else if (n_pos == 2 && n_neg == 1) {
            const int s = (dz0 < 0.0) ? 0 : ((dz1 < 0.0) ? 1 : 2);
            const int a = (s + 1) % 3;
            const int b = (s + 2) % 3;
            const double u = -d[s];
            const double v = d[a];
            const double w = d[b];
            double ta = 0.0, sa = 0.0, tb = 0.0, sb = 0.0;
            safe_split(u, v, ta, sa);
            safe_split(u, w, tb, sb);
            const XY qa = interp_edge(g[s], g[a], ta, sa);
            const XY qb = interp_edge(g[s], g[b], tb, sb);
            tri.fill_area = area * (ta * tb);
            tri.cut_area = area * (sa * sb + sa * tb + ta * sb);
            tri.fill_volume = third_area * (ta * tb * u);
            tri.cut_volume = third_area * (sa * v + sb * w + ta * sb * v);
            tri.fill_polygon.assign({g[s], qa, qb});
            tri.cut_polygon.assign({qa, g[a], g[b], qb});
            z_start = qa;
            z_end = qb;
        } else {
            // 恰有一顶点高差严格为 0，另两顶点一正一负
            const int z = (dz0 == 0.0) ? 0 : ((dz1 == 0.0) ? 1 : 2);
            const int a = (z + 1) % 3;
            const int b = (z + 2) % 3;
            double ta = 0.0, sb = 0.0;
            if (d[a] > 0.0) {
                const double u = d[a];
                const double v = -d[b];
                safe_split(u, v, ta, sb);
                const XY q = interp_edge(g[a], g[b], ta, sb);
                tri.cut_area = area * ta;
                tri.fill_area = area * sb;
                tri.cut_volume = third_area * (ta * u);
                tri.fill_volume = third_area * (sb * v);
                tri.cut_polygon.assign({g[z], g[a], q});
                tri.fill_polygon.assign({g[z], q, g[b]});
                z_start = g[z];
                z_end = q;
            } else {
                const double v = -d[a];
                const double u = d[b];
                safe_split(v, u, ta, sb);
                const XY q = interp_edge(g[a], g[b], ta, sb);
                tri.fill_area = area * ta;
                tri.cut_area = area * sb;
                tri.fill_volume = third_area * (ta * v);
                tri.cut_volume = third_area * (sb * u);
                tri.fill_polygon.assign({g[z], g[a], q});
                tri.cut_polygon.assign({g[z], q, g[b]});
                z_start = g[z];
                z_end = q;
            }
        }

        tri.is_mixed = true;
        tri.volume = tri.cut_volume - tri.fill_volume;
        tri.avg_delta_z = tri.volume / area;
        if (z_start != z_end) {
            if (may_have_hole && hole_regions_.count(tri.id) > 0) {
                XY lv0{tri.p0.x - origin_.x, tri.p0.y - origin_.y};
                XY lv1{tri.p1.x - origin_.x, tri.p1.y - origin_.y};
                XY lv2{tri.p2.x - origin_.x, tri.p2.y - origin_.y};
                XY lz_s{0.0, 0.0}, lz_e{0.0, 0.0};
                if (triangle_zero_segment(lv0, lv1, lv2, dz0, dz1, dz2, lz_s, lz_e)) {
                    tri.zero_segments = clip_local_to_region(tri.id, lz_s, lz_e);
                }
            } else {
                tri.zero_segments.push_back({z_start, z_end});
            }
        }
        if (may_have_hole) {
            subtract_holes(tri);
        }
        return;
    }

    // 边界裁剪多边形路径（锚定于三角形首顶点消除大坐标平面截距相消）
    const XY v0{tri.p0.x - origin_.x, tri.p0.y - origin_.y};
    const XY v1{tri.p1.x - origin_.x, tri.p1.y - origin_.y};
    const XY v2{tri.p2.x - origin_.x, tri.p2.y - origin_.y};
    const auto& poly = reg_it->second;
    std::vector<double> values(poly.size());
    const double min_dz = std::min({dz0, dz1, dz2});
    const double max_dz = std::max({dz0, dz1, dz2});
    auto plane = linear_plane(
        {0.0, 0.0},
        {v1.x - v0.x, v1.y - v0.y},
        {v2.x - v0.x, v2.y - v0.y},
        dz0, dz1, dz2, eps_ * eps_);
    if (!plane.has_value()) {
        double avg = (dz0 + dz1 + dz2) / 3.0;
        std::fill(values.begin(), values.end(), avg);
    } else {
        auto [a, b, c] = *plane;
        for (size_t i = 0; i < poly.size(); ++i) {
            double val = a * (poly[i].x - v0.x) + b * (poly[i].y - v0.y) + c;
            values[i] = std::clamp(val, min_dz, max_dz);
        }
    }

    bool has_cut = false, has_fill = false;
    for (double v : values) {
        if (v > 0.0) has_cut = true;
        if (v < 0.0) has_fill = true;
    }

    if (!(has_cut && has_fill)) {
        auto [area, vol] = polygon_integral(poly, values);
        tri.area = area;
        tri.volume = vol;
        if (tri.volume > 0.0) {
            tri.cut_volume = tri.volume;
            tri.cut_area = tri.area;
        } else if (tri.volume < 0.0) {
            tri.fill_volume = -tri.volume;
            tri.fill_area = tri.area;
        }
        auto& target = (tri.volume < 0.0 || (has_fill && !has_cut)) ? tri.fill_polygon : tri.cut_polygon;
        target.reserve(poly.size());
        for (const auto& p : poly) target.push_back(to_global(p));
        tri.avg_delta_z = (tri.area > 0.0) ? (tri.volume / tri.area) : 0.0;
        if (tri.is_clipped && !hole_regions_.empty()) subtract_holes(tri);
        return;
    }

    auto [cut_p, cut_v] = clip_by_sign(poly, values, true);
    auto [fill_p, fill_v] = clip_by_sign(poly, values, false);
    auto [ca, cv] = polygon_integral(cut_p, cut_v);
    auto [fa, fv] = polygon_integral(fill_p, fill_v);

    tri.is_mixed = (ca > 0.0 && fa > 0.0);
    tri.cut_area = ca;
    tri.fill_area = fa;
    tri.cut_volume = std::max(cv, 0.0);
    tri.fill_volume = std::max(-fv, 0.0);
    tri.volume = tri.cut_volume - tri.fill_volume;
    tri.area = tri.cut_area + tri.fill_area;
    tri.avg_delta_z = (tri.area > 0.0) ? (tri.volume / tri.area) : 0.0;

    if (ca > 0.0 || fa <= 0.0) {
        tri.cut_polygon.reserve(cut_p.size());
        for (const auto& p : cut_p) tri.cut_polygon.push_back(to_global(p));
    }
    if (fa > 0.0) {
        tri.fill_polygon.reserve(fill_p.size());
        for (const auto& p : fill_p) tri.fill_polygon.push_back(to_global(p));
    }

    if (tri.is_mixed) {
        XY lz_start{0.0, 0.0};
        XY lz_end{0.0, 0.0};
        if (triangle_zero_segment(v0, v1, v2, dz0, dz1, dz2, lz_start, lz_end)) {
            tri.zero_segments = clip_local_to_region(tri.id, lz_start, lz_end);
        }
    }
    if (tri.is_clipped && !hole_regions_.empty()) subtract_holes(tri);
}

void TINEarthworkCalculator::finalize_calculation_result(CalculationResult& result, double elapsed_ms) const {
    result.net_volume = result.total_cut - result.total_fill;
    result.soil_balance = SoilBalance{result.total_cut, result.total_fill, soil_factors_};

    if (!points_.empty()) {
        if (design_minmax_valid_) {
            result.design_min = cached_design_min_;
            result.design_max = cached_design_max_;
        } else {
            double dmin = points_[0].design_z;
            double dmax = points_[0].design_z;
            for (const auto& p : points_) {
                dmin = std::min(dmin, p.design_z);
                dmax = std::max(dmax, p.design_z);
            }
            result.design_min = dmin;
            result.design_max = dmax;
        }
    } else if (!triangles_.empty()) {
        double dmin = triangles_[0].p0.design_z;
        double dmax = triangles_[0].p0.design_z;
        for (const auto& tri : triangles_) {
            dmin = std::min({dmin, tri.p0.design_z, tri.p1.design_z, tri.p2.design_z});
            dmax = std::max({dmax, tri.p0.design_z, tri.p1.design_z, tri.p2.design_z});
        }
        result.design_min = dmin;
        result.design_max = dmax;
    }

    if (!compare_points_.empty()) {
        result.design_description = "两期对比：以后期测量（" + std::to_string(compare_points_.size()) + " 个点）为比较面，高差 = 前期 − 后期";
    } else if (design_plane_.has_value()) {
        result.design_description =
            "斜面：基准点 (" + fmt3(design_plane_->x0) + ", " + fmt3(design_plane_->y0) +
            ") 高程 " + fmt3(design_plane_->h0) + " m，X向坡度 " +
            fmt3(design_plane_->slope_x) + "%，Y向坡度 " + fmt3(design_plane_->slope_y) + "%";
    } else if (result.uniform_design()) {
        result.design_description = fmt3(result.design_min) + " m";
    } else {
        result.design_description = "分区/逐点设计高程 " + fmt3(result.design_min) + " ~ " + fmt3(result.design_max) + " m";
    }

    result.warnings = warnings_;
    if (result.boundary_area > 0.0) {
        double ratio = result.computed_area / result.boundary_area;
        if (ratio < COVERAGE_WARN_RATIO) {
            double missing = result.boundary_area - result.computed_area;
            if (result.computed_area <= 0.0) {
                result.warnings.push_back(
                    "计算边界（" + fmt1(result.boundary_area) + " m²）内没有测点覆盖，方量为 0。"
                    "请检查边界位置或 X/Y 方向是否一致。");
            } else {
                result.warnings.push_back(
                    "计算边界面积 " + fmt1(result.boundary_area) + " m²，其中 " + fmt1(missing) +
                    " m²（" + fmt1((1.0 - ratio) * 100.0) + "%）不在测点覆盖范围内，未计入方量。");
            }
        }
    } else if (result.is_compare && overlap_ratio_.has_value() && *overlap_ratio_ < COVERAGE_WARN_RATIO) {
        result.warnings.push_back(
            "后期测量只覆盖了前期范围的 " + fmt1(*overlap_ratio_ * 100.0) + "%，只计算两期共同覆盖部分。");
    }

    result.elapsed_ms = elapsed_ms;
}

CalculationResult TINEarthworkCalculator::calculate_volumes() {
    auto t0 = std::chrono::steady_clock::now();
    if (triangles_.empty()) {
        build_tin();
    }

    CalculationResult result;
    result.boundary_points = boundary_;
    result.holes = holes_;
    result.breakline_polylines = breakline_polylines_;
    result.trimmed_triangles = trimmed_triangles_;
    result.boundary_area = boundary_area_;
    result.hole_area = hole_area_;
    result.is_compare = !compare_points_.empty();
    result.compare_point_count = static_cast<int>(compare_points_.size());

    const size_t nt = triangles_.size();
    unsigned default_nt = std::clamp(std::thread::hardware_concurrency(), 1u, 4u);
    unsigned req_nt = (num_threads_ > 0u) ? std::min(num_threads_, 16u) : default_nt;
    unsigned nthreads = (nt >= 16384) ? req_nt : 1u;

    // 固定分块（4096 面/块）+ 64B 缓存行对齐防伪共享 + Neumaier 补偿求和：无论线程数为 1/2/4/8/16，归约顺序与结果严格位级一致
    struct alignas(64) BlockAcc {
        NeumaierSum cut;
        NeumaierSum fill;
        NeumaierSum area;
        int tris = 0;
        int mixed = 0;
        int clipped = 0;
    };
    const size_t num_blocks = (nt + kReduceBlockSize - 1) / kReduceBlockSize;
    std::vector<BlockAcc> blocks(num_blocks);

    auto eval_tri_fast = [&](Triangle& tri) {
        if (!tri.is_clipped) {
            const double dz0 = tri.p0.delta_z;
            const double dz1 = tri.p1.delta_z;
            const double dz2 = tri.p2.delta_z;
            if (std::isfinite(dz0) && std::isfinite(dz1) && std::isfinite(dz2) &&
                std::isfinite(tri.area) && tri.area > 0.0) {
                const bool has_cut = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
                const bool has_fill = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
                if (!(has_cut && has_fill)) {
                    tri.volume = tri.area * (dz0 + dz1 + dz2) / 3.0;
                    if (tri.volume > 0.0) {
                        tri.cut_volume = tri.volume;
                        tri.cut_area = tri.area;
                    } else if (tri.volume < 0.0) {
                        tri.fill_volume = -tri.volume;
                        tri.fill_area = tri.area;
                    }
                    tri.avg_delta_z = tri.volume / tri.area;
                    return;
                }
            }
        }
        calculate_triangle(tri);
    };

    auto process_block_push = [&](size_t b) {
        const size_t begin = b * kReduceBlockSize;
        const size_t end = std::min(nt, begin + kReduceBlockSize);
        BlockAcc acc;
        for (size_t i = begin; i < end; ++i) {
            auto& tri = triangles_[i];
            tri.volume = tri.cut_volume = tri.fill_volume = 0.0;
            tri.cut_area = tri.fill_area = tri.avg_delta_z = 0.0;
            tri.is_mixed = false;
            if (!tri.cut_polygon.empty()) tri.cut_polygon.clear();
            if (!tri.fill_polygon.empty()) tri.fill_polygon.clear();
            if (!tri.zero_segments.empty()) tri.zero_segments.clear();
            if (tri.is_boundary) {
                result.triangles.push_back(tri);
                continue;
            }

            eval_tri_fast(tri);
            acc.cut.add(tri.cut_volume);
            acc.fill.add(tri.fill_volume);
            acc.area.add(tri.area);
            acc.tris += 1;
            if (tri.is_mixed) acc.mixed += 1;
            if (tri.is_clipped) acc.clipped += 1;
            result.triangles.push_back(tri);
        }
        blocks[b] = acc;
    };

    auto process_block_mt = [&](size_t b) {
        const size_t begin = b * kReduceBlockSize;
        const size_t end = std::min(nt, begin + kReduceBlockSize);
        BlockAcc acc;
        for (size_t i = begin; i < end; ++i) {
            auto& tri = triangles_[i];
            tri.volume = tri.cut_volume = tri.fill_volume = 0.0;
            tri.cut_area = tri.fill_area = tri.avg_delta_z = 0.0;
            tri.is_mixed = false;
            if (!tri.cut_polygon.empty()) tri.cut_polygon.clear();
            if (!tri.fill_polygon.empty()) tri.fill_polygon.clear();
            if (!tri.zero_segments.empty()) tri.zero_segments.clear();
            if (tri.is_boundary) {
                assign_fresh_triangle(result.triangles[i], tri);
                continue;
            }

            eval_tri_fast(tri);
            acc.cut.add(tri.cut_volume);
            acc.fill.add(tri.fill_volume);
            acc.area.add(tri.area);
            acc.tris += 1;
            if (tri.is_mixed) acc.mixed += 1;
            if (tri.is_clipped) acc.clipped += 1;
            assign_fresh_triangle(result.triangles[i], tri);
        }
        blocks[b] = acc;
    };

    if (nthreads <= 1u || num_blocks <= 1) {
        result.triangles.reserve(nt);
        for (size_t b = 0; b < num_blocks; ++b) {
            process_block_push(b);
        }
    } else {
        const unsigned active_threads = static_cast<unsigned>(std::min<size_t>(nthreads, num_blocks));
        result.triangles.resize(nt);
        detail::parallel_for_chunks(num_blocks, active_threads, [&](unsigned /*tid*/, size_t b_begin, size_t b_end) {
            for (size_t b = b_begin; b < b_end; ++b) {
                process_block_mt(b);
            }
        });
    }

    NeumaierSum total_cut_acc;
    NeumaierSum total_fill_acc;
    NeumaierSum total_area_acc;
    for (const auto& blk : blocks) {
        total_cut_acc.add(blk.cut.sum);
        total_cut_acc.add(blk.cut.comp);
        total_fill_acc.add(blk.fill.sum);
        total_fill_acc.add(blk.fill.comp);
        total_area_acc.add(blk.area.sum);
        total_area_acc.add(blk.area.comp);
        result.triangle_count += blk.tris;
        result.mixed_triangle_count += blk.mixed;
        result.clipped_triangle_count += blk.clipped;
    }
    result.total_cut = total_cut_acc.value();
    result.total_fill = total_fill_acc.value();
    result.computed_area = total_area_acc.value();

    auto t1 = std::chrono::steady_clock::now();
    finalize_calculation_result(result, std::chrono::duration<double, std::milli>(t1 - t0).count());
    return result;
}

CalculationResult TINEarthworkCalculator::run_full_calculation(std::optional<double> design_elevation) {
    if (design_elevation.has_value()) {
        set_design_elevation(*design_elevation);
    }
    if (!compare_points_.empty() || !breaklines_.empty()) {
        build_tin();
        return calculate_volumes();
    }

    // 融合端到端快路径：构网与双容器预缺页在双核重叠执行，classify + calculate_volumes 合为单遍 L1 热缓存块并行
    if (points_.size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能构建三角网");
    }
    warnings_.clear();
    trimmed_triangles_.clear();

    CalculationResult result;
    std::vector<SurveyPoint> pts;
    XY local_span{0.0, 0.0};
    const bool prealloc = triangulate_design(pts, &result.triangles, &local_span);

    auto t0 = std::chrono::steady_clock::now();
    const auto& pts_ref = pts.empty() ? points_ : pts;
    const auto& local = tin_a_.points();
    const auto& simplices = tin_a_.simplices();

    std::vector<uint8_t> outside;
    std::vector<uint8_t> clipped_flag;
    bool has_clip_geom = false;
    try {
        has_clip_geom = prepare_clip_geometry(local, simplices, outside, clipped_flag, &local_span);
    } catch (...) {
        clear_mesh_state();
        throw;
    }

    result.boundary_points = boundary_;
    result.holes = holes_;
    result.breakline_polylines = breakline_polylines_;
    result.trimmed_triangles = trimmed_triangles_;
    result.boundary_area = boundary_area_;
    result.hole_area = hole_area_;
    result.is_compare = false;
    result.compare_point_count = 0;

    const size_t nt = simplices.size();
    unsigned default_nt = std::clamp(std::thread::hardware_concurrency(), 1u, 4u);
    unsigned req_nt = (num_threads_ > 0u) ? std::min(num_threads_, 16u) : default_nt;
    unsigned nthreads = (nt >= 16384) ? req_nt : 1u;

    struct alignas(64) BlockAcc {
        NeumaierSum cut;
        NeumaierSum fill;
        NeumaierSum area;
        int tris = 0;
        int mixed = 0;
        int clipped = 0;
    };
    const size_t num_blocks = (nt + kReduceBlockSize - 1) / kReduceBlockSize;
    std::vector<BlockAcc> blocks(num_blocks);

    auto fill_and_eval_tri = [&](size_t idx, Triangle& tri, BlockAcc& acc) {
        const auto& t = simplices[idx];
        tri.id = static_cast<int>(idx);
        tri.v0 = t.a;
        tri.v1 = t.b;
        tri.v2 = t.c;
        tri.p0 = pts_ref[static_cast<size_t>(t.a)];
        tri.p1 = pts_ref[static_cast<size_t>(t.b)];
        tri.p2 = pts_ref[static_cast<size_t>(t.c)];
        tri.area = triangle_area_accurate(
            {tri.p0.x, tri.p0.y},
            {tri.p1.x, tri.p1.y},
            {tri.p2.x, tri.p2.y});
        tri.is_boundary = has_clip_geom ? (outside[idx] != 0) : false;
        tri.is_clipped = has_clip_geom ? (clipped_flag[idx] != 0) : false;
        if (tri.is_boundary) {
            return;
        }
        if (!tri.is_clipped) {
            const double dz0 = tri.p0.delta_z;
            const double dz1 = tri.p1.delta_z;
            const double dz2 = tri.p2.delta_z;
            if (std::isfinite(dz0) && std::isfinite(dz1) && std::isfinite(dz2) &&
                std::isfinite(tri.area) && tri.area > 0.0) {
                const bool has_cut = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
                const bool has_fill = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
                if (!(has_cut && has_fill)) {
                    tri.volume = tri.area * (dz0 + dz1 + dz2) / 3.0;
                    if (tri.volume > 0.0) {
                        tri.cut_volume = tri.volume;
                        tri.cut_area = tri.area;
                    } else if (tri.volume < 0.0) {
                        tri.fill_volume = -tri.volume;
                        tri.fill_area = tri.area;
                    }
                    tri.avg_delta_z = tri.volume / tri.area;
                    acc.cut.add(tri.cut_volume);
                    acc.fill.add(tri.fill_volume);
                    acc.area.add(tri.area);
                    acc.tris += 1;
                    return;
                }
            }
        }
        calculate_triangle(tri);
        acc.cut.add(tri.cut_volume);
        acc.fill.add(tri.fill_volume);
        acc.area.add(tri.area);
        acc.tris += 1;
        if (tri.is_mixed) acc.mixed += 1;
        if (tri.is_clipped) acc.clipped += 1;
    };

    if (!prealloc && (nthreads <= 1u || num_blocks <= 1)) {
        triangles_.clear();
        triangles_.reserve(nt);
        result.triangles.clear();
        result.triangles.reserve(nt);
        for (size_t b = 0; b < num_blocks; ++b) {
            const size_t begin = b * kReduceBlockSize;
            const size_t end = std::min(nt, begin + kReduceBlockSize);
            BlockAcc acc;
            for (size_t i = begin; i < end; ++i) {
                triangles_.emplace_back();
                Triangle& tri = triangles_.back();
                fill_and_eval_tri(i, tri, acc);
                result.triangles.push_back(tri);
            }
            blocks[b] = acc;
        }
    } else {
        if (prealloc) {
            triangles_.resize(nt);
            result.triangles.resize(nt);
        } else {
            triangles_.clear();
            triangles_.resize(nt);
            result.triangles.clear();
            result.triangles.resize(nt);
        }
        const unsigned active_threads = (nthreads <= 1u || num_blocks <= 1)
                                            ? 1u
                                            : static_cast<unsigned>(std::min<size_t>(nthreads, num_blocks));
        auto process_block_fused = [&](size_t b) {
            const size_t begin = b * kReduceBlockSize;
            const size_t end = std::min(nt, begin + kReduceBlockSize);
            BlockAcc acc;
            for (size_t i = begin; i < end; ++i) {
                Triangle& tri = triangles_[i];
                fill_and_eval_tri(i, tri, acc);
                assign_fresh_triangle(result.triangles[i], tri);
            }
            blocks[b] = acc;
        };

        if (active_threads <= 1u) {
            for (size_t b = 0; b < num_blocks; ++b) {
                process_block_fused(b);
            }
        } else {
            try {
                detail::parallel_for_chunks(num_blocks, active_threads, [&](unsigned /*tid*/, size_t b_begin, size_t b_end) {
                    for (size_t b = b_begin; b < b_end; ++b) {
                        process_block_fused(b);
                    }
                });
            } catch (...) {
                clear_mesh_state();
                throw;
            }
        }
    }

    NeumaierSum total_cut_acc;
    NeumaierSum total_fill_acc;
    NeumaierSum total_area_acc;
    for (const auto& blk : blocks) {
        total_cut_acc.add(blk.cut.sum);
        total_cut_acc.add(blk.cut.comp);
        total_fill_acc.add(blk.fill.sum);
        total_fill_acc.add(blk.fill.comp);
        total_area_acc.add(blk.area.sum);
        total_area_acc.add(blk.area.comp);
        result.triangle_count += blk.tris;
        result.mixed_triangle_count += blk.mixed;
        result.clipped_triangle_count += blk.clipped;
    }
    result.total_cut = total_cut_acc.value();
    result.total_fill = total_fill_acc.value();
    result.computed_area = total_area_acc.value();

    auto t1 = std::chrono::steady_clock::now();
    finalize_calculation_result(result, std::chrono::duration<double, std::milli>(t1 - t0).count());
    return result;
}

void TINEarthworkCalculator::prepare_surface_index() const {
    if (!tin_a_.empty()) tin_a_.prepare_grid();
    if (!tin_b_.empty()) tin_b_.prepare_grid();
}

std::tuple<double, double, bool> TINEarthworkCalculator::sample_surface(double x, double y, bool extrapolate) const {
    if (tin_a_.empty()) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan, false};
    }
    double lx = x - origin_.x;
    double ly = y - origin_.y;
    if (tin_b_.empty()) {
        double nat = 0.0;
        double des = 0.0;
        bool ext = false;
        if (extrapolate) {
            std::tie(nat, des, ext) = tin_a_.extrapolate(lx, ly);
        } else {
            std::tie(nat, des) = tin_a_.interpolate(lx, ly);
        }
        if (std::isfinite(nat)) {
            if (active_design_mode_ == ActiveDesignMode::Flat) {
                des = design_elevation_;
            } else if (active_design_mode_ == ActiveDesignMode::Plane && design_plane_.has_value()) {
                des = design_plane_->elevation(x, y);
            }
        }
        return {nat, des, ext};
    }
    if (extrapolate) {
        auto [na, unused_a, ea] = tin_a_.extrapolate(lx, ly);
        auto [nb, unused_b, eb] = tin_b_.extrapolate(lx, ly);
        (void)unused_a;
        (void)unused_b;
        return {na, nb, ea || eb};
    }
    auto [na, unused_a] = tin_a_.interpolate(lx, ly);
    auto [nb, unused_b] = tin_b_.interpolate(lx, ly);
    (void)unused_a;
    (void)unused_b;
    return {na, nb, false};
}

std::vector<XY> TINEarthworkCalculator::coverage_polygon() const {
    if (tin_a_.empty()) return {};
    auto region = tin_a_.hull();
    if (!tin_b_.empty()) {
        region = clip_convex_polygons(region, tin_b_.hull());
    }
    for (auto& p : region) p = to_global(p);
    return region;
}

std::vector<Segment> TINEarthworkCalculator::level_segments(bool use_design, double level) const {
    std::vector<Segment> segs;
    if (!std::isfinite(level)) return segs;

    struct SegKey {
        long long x0 = 0, y0 = 0, x1 = 0, y1 = 0;
        bool operator==(const SegKey& o) const noexcept {
            return x0 == o.x0 && y0 == o.y0 && x1 == o.x1 && y1 == o.y1;
        }
    };
    struct SegKeyHash {
        size_t operator()(const SegKey& k) const noexcept {
            uint64_t h = static_cast<uint64_t>(k.x0) * 0x9e3779b97f4a7c15ULL;
            h ^= (static_cast<uint64_t>(k.y0) * 0xbf58476d1ce4e5b9ULL) + (h << 6) + (h >> 2);
            h ^= (static_cast<uint64_t>(k.x1) * 0x94d049bb133111ebULL) + (h << 6) + (h >> 2);
            h ^= (static_cast<uint64_t>(k.y1) * 0xff51afd7ed558ccdULL) + (h << 6) + (h >> 2);
            h ^= h >> 33;
            return static_cast<size_t>(h);
        }
    };
    std::unordered_set<SegKey, SegKeyHash> seen;
    seen.reserve(std::min<size_t>(triangles_.size() / 4 + 64, 65536));

    auto try_emit = [&](const XY& local_a, const XY& local_b, const XY& global_a, const XY& global_b) {
        if (!std::isfinite(local_a.x) || !std::isfinite(local_a.y) ||
            !std::isfinite(local_b.x) || !std::isfinite(local_b.y) ||
            std::abs(local_a.x) > 1e12 || std::abs(local_a.y) > 1e12 ||
            std::abs(local_b.x) > 1e12 || std::abs(local_b.y) > 1e12) {
            return;
        }
        long long ax = static_cast<long long>(std::llround(local_a.x * 1e6));
        long long ay = static_cast<long long>(std::llround(local_a.y * 1e6));
        long long bx = static_cast<long long>(std::llround(local_b.x * 1e6));
        long long by = static_cast<long long>(std::llround(local_b.y * 1e6));
        if (ax == bx && ay == by) return;
        if (bx < ax || (bx == ax && by < ay)) {
            std::swap(ax, bx);
            std::swap(ay, by);
        }
        if (seen.insert(SegKey{ax, ay, bx, by}).second) {
            segs.push_back({global_a, global_b});
        }
    };

    for (const auto& tri : triangles_) {
        if (tri.is_boundary || tri.area <= 0.0) continue;
        const double v0 = (use_design ? tri.p0.design_z : tri.p0.z) - level;
        const double v1 = (use_design ? tri.p1.design_z : tri.p1.z) - level;
        const double v2 = (use_design ? tri.p2.design_z : tri.p2.z) - level;
        const XY lp0{tri.p0.x - origin_.x, tri.p0.y - origin_.y};
        const XY lp1{tri.p1.x - origin_.x, tri.p1.y - origin_.y};
        const XY lp2{tri.p2.x - origin_.x, tri.p2.y - origin_.y};
        XY c0{0.0, 0.0}, c1{0.0, 0.0};
        if (!triangle_level_crossing(lp0, lp1, lp2, v0, v1, v2, c0, c1)) continue;
        if (!tri.is_clipped) {
            try_emit(c0, c1, to_global(c0), to_global(c1));
        } else {
            for (const auto& s : clip_local_to_region(tri.id, c0, c1)) {
                try_emit(
                    {s.first.x - origin_.x, s.first.y - origin_.y},
                    {s.second.x - origin_.x, s.second.y - origin_.y},
                    s.first, s.second);
            }
        }
    }
    return segs;
}

} // namespace tin
