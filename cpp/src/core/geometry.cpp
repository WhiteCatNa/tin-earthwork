#include "core/geometry.hpp"
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <utility>

namespace tin {

namespace {

inline bool is_finite_xy(const XY& p) noexcept {
    return std::isfinite(p.x) && std::isfinite(p.y);
}

struct DD {
    double hi;
    double lo;
};

inline DD two_sum(double a, double b) noexcept {
    const double s = a + b;
    const double bb = s - a;
    const double e = (a - (s - bb)) + (b - bb);
    return {s, e};
}

inline DD two_diff(double a, double b) noexcept {
    const double s = a - b;
    const double bb = s - a;
    const double e = (a - (s - bb)) - (b + bb);
    return {s, e};
}

inline DD two_prod(double a, double b) noexcept {
    const double p = a * b;
    const double e = std::fma(a, b, -p);
    return {p, e};
}

inline DD dd_add(DD a, DD b) noexcept {
    DD s = two_sum(a.hi, b.hi);
    const DD t = two_sum(a.lo, b.lo);
    s.lo += t.hi;
    s = two_sum(s.hi, s.lo);
    s.lo += t.lo;
    return two_sum(s.hi, s.lo);
}

inline DD dd_sub(DD a, DD b) noexcept {
    return dd_add(a, {-b.hi, -b.lo});
}

inline DD dd_mul(DD a, DD b) noexcept {
    DD p = two_prod(a.hi, b.hi);
    p.lo += a.hi * b.lo + a.lo * b.hi;
    return two_sum(p.hi, p.lo);
}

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

// 端点对称且防溢出的线性插值交点：保证 (a, b) 与 (b, a) 及符号翻转下位级完全一致，
// 既消除凹多边形桥边往返误差，又保留 CGCS2000 大坐标下近端点 53-bit 精度
inline XY intersect_edge_symmetric(const XY& a, const XY& b, double sa, double sb) noexcept {
    const double aa = std::abs(sa);
    const double ab = std::abs(sb);
    auto safe_frac = [](double num, double other) noexcept -> double {
        const double sum = num + other;
        if (std::isfinite(sum) && sum > 0.0) {
            return std::clamp(num / sum, 0.0, 0.5);
        }
        const double hn = 0.5 * num;
        const double ho = 0.5 * other;
        const double hs = hn + ho;
        return (std::isfinite(hs) && hs > 0.0) ? std::clamp(hn / hs, 0.0, 0.5) : 0.5;
    };
    if (aa < ab) {
        const double t = safe_frac(aa, ab);
        return {a.x + t * (b.x - a.x), a.y + t * (b.y - a.y)};
    }
    if (ab < aa) {
        const double t = safe_frac(ab, aa);
        return {b.x + t * (a.x - b.x), b.y + t * (a.y - b.y)};
    }
    const bool a_first = (a.x < b.x) || (a.x == b.x && a.y <= b.y);
    const XY& p0 = a_first ? a : b;
    const XY& p1 = a_first ? b : a;
    return {p0.x + 0.5 * (p1.x - p0.x), p0.y + 0.5 * (p1.y - p0.y)};
}

// 自适应 Shewchuk 滤波 + Double-Double (~106-bit) 精确求号，避免 CGCS2000 7-8 位大坐标近共线符号翻转
double orient2d_adaptive(const XY& p, const XY& q, const XY& r) noexcept {
    if (!is_finite_xy(p) || !is_finite_xy(q) || !is_finite_xy(r)) {
        return 0.0;
    }
    const double det_l = (q.x - p.x) * (r.y - p.y);
    const double det_r = (q.y - p.y) * (r.x - p.x);
    const double det = det_l - det_r;
    if (!std::isfinite(det)) {
        return 0.0;
    }

    double detsum = 0.0;
    if (det_l > 0.0) {
        if (det_r <= 0.0) return det;
        detsum = det_l + det_r;
    } else if (det_l < 0.0) {
        if (det_r >= 0.0) return det;
        detsum = -det_l - det_r;
    } else {
        return det;
    }

    constexpr double kErrBoundA = 3.3306690738754716e-16; // (3 + 16*eps)*eps
    if (std::abs(det) >= kErrBoundA * detsum) {
        return det;
    }

    const DD d1x = two_diff(q.x, p.x);
    const DD d1y = two_diff(q.y, p.y);
    const DD d2x = two_diff(r.x, p.x);
    const DD d2y = two_diff(r.y, p.y);
    const DD res = dd_sub(dd_mul(d1x, d2y), dd_mul(d1y, d2x));
    const double exact = (res.hi != 0.0) ? res.hi : res.lo;
    return std::isfinite(exact) ? exact : 0.0;
}

inline int orient_sign(const XY& p, const XY& q, const XY& r) noexcept {
    const double v = orient2d_adaptive(p, q, r);
    if (v > 0.0) return 1;
    if (v < 0.0) return -1;
    return 0;
}

inline int clamp_cell(double v, int max_idx) noexcept {
    if (!(v > 0.0)) return 0; // 同时防御 NaN 与 <= 0
    const double hi = static_cast<double>(max_idx);
    if (v >= hi) return max_idx;
    return static_cast<int>(std::floor(v));
}

enum class ClipStatus {
    AllIn,
    AllOut,
    Clipped
};

// 按有向边 s -> e 左侧半平面 (ex*(y - s.y) - ey*(x - s.x) >= 0) 裁剪，相对坐标消除 CGCS2000 大数抵消
ClipStatus clip_ring_edge(const std::vector<XY>& in, const XY& s, const XY& e, std::vector<XY>& out) {
    const size_t n = in.size();
    if (n < 3 || !is_finite_xy(s) || !is_finite_xy(e)) {
        out.clear();
        return ClipStatus::AllOut;
    }
    const double ex = e.x - s.x;
    const double ey = e.y - s.y;

    constexpr size_t kStackCap = 256;
    double side_stack[kStackCap];
    std::vector<double> side_heap;
    double* side = side_stack;
    if (n > kStackCap) {
        side_heap.resize(n);
        side = side_heap.data();
    }

    bool all_in = true;
    bool any_in = false;
    for (size_t i = 0; i < n; ++i) {
        if (!is_finite_xy(in[i])) {
            out.clear();
            return ClipStatus::AllOut;
        }
        const double dl = ex * (in[i].y - s.y);
        const double dr = ey * (in[i].x - s.x);
        double sv = dl - dr;
        if (!std::isfinite(sv)) {
            out.clear();
            return ClipStatus::AllOut;
        }
        const double detsum = std::abs(dl) + std::abs(dr);
        if (detsum > 0.0 && std::abs(sv) < 3.3306690738754716e-16 * detsum) {
            sv = orient2d_adaptive(s, e, in[i]);
        }
        side[i] = sv;
        const bool ins = (sv >= 0.0);
        all_in = all_in && ins;
        any_in = any_in || ins;
    }
    if (all_in) return ClipStatus::AllIn;
    if (!any_in) {
        out.clear();
        return ClipStatus::AllOut;
    }

    out.clear();
    if (out.capacity() < n + 4) {
        out.reserve(n + 4);
    }
    auto push_unique = [&](const XY& pt) {
        if (out.empty() || out.back() != pt) {
            out.push_back(pt);
        }
    };
    for (size_t i = 0; i < n; ++i) {
        const size_t j = (i + 1 == n) ? 0 : (i + 1);
        const double si = side[i];
        const double sj = side[j];
        const bool in_i = (si >= 0.0);
        const bool in_j = (sj >= 0.0);
        if (in_i) {
            push_unique(in[i]);
        }
        if (in_i != in_j && si != 0.0 && sj != 0.0) {
            push_unique(intersect_edge_symmetric(in[i], in[j], si, sj));
        }
    }
    while (out.size() >= 2 && out.front() == out.back()) {
        out.pop_back();
    }
    if (out.size() < 3) {
        out.clear();
        return ClipStatus::AllOut;
    }
    return ClipStatus::Clipped;
}

} // namespace

double signed_area(const std::vector<XY>& ring) {
    const size_t n = ring.size();
    if (n < 3) return 0.0;
    const double x0 = ring[0].x;
    const double y0 = ring[0].y;
    if (!std::isfinite(x0) || !std::isfinite(y0)) return 0.0;
    NeumaierSum acc;
    for (size_t i = 1; i + 1 < n; ++i) {
        const double xi = ring[i].x - x0;
        const double yi = ring[i].y - y0;
        const double xj = ring[i + 1].x - x0;
        const double yj = ring[i + 1].y - y0;
        const double cross = xi * yj - xj * yi;
        if (!std::isfinite(cross)) return 0.0;
        acc.add(cross);
    }
    const double total = acc.value();
    return std::isfinite(total) ? (total * 0.5) : 0.0;
}

std::vector<XY> normalize_ring(const std::vector<XY>& points) {
    std::vector<XY> cleaned;
    cleaned.reserve(points.size());
    for (const auto& pt : points) {
        if (!is_finite_xy(pt)) continue;
        if (cleaned.empty() || cleaned.back() != pt) {
            cleaned.push_back(pt);
        }
    }
    while (cleaned.size() >= 2 && cleaned.front() == cleaned.back()) {
        cleaned.pop_back();
    }
    if (signed_area(cleaned) < 0.0) {
        std::reverse(cleaned.begin(), cleaned.end());
    }
    return cleaned;
}

bool segments_cross(const XY& a, const XY& b, const XY& c, const XY& d) {
    if (!is_finite_xy(a) || !is_finite_xy(b) || !is_finite_xy(c) || !is_finite_xy(d)) {
        return false;
    }
    if (std::max(a.x, b.x) < std::min(c.x, d.x) ||
        std::max(c.x, d.x) < std::min(a.x, b.x) ||
        std::max(a.y, b.y) < std::min(c.y, d.y) ||
        std::max(c.y, d.y) < std::min(a.y, b.y)) {
        return false;
    }
    const int o1 = orient_sign(a, b, c);
    const int o2 = orient_sign(a, b, d);
    if (o1 * o2 >= 0) return false;
    const int o3 = orient_sign(c, d, a);
    const int o4 = orient_sign(c, d, b);
    return (o3 * o4 < 0);
}

bool ring_self_intersects(const std::vector<XY>& ring) {
    const size_t n = ring.size();
    if (n < 4) return false;
    for (size_t i = 0; i + 2 < n; ++i) {
        const XY& a = ring[i];
        const XY& b = ring[i + 1];
        if (!is_finite_xy(a) || !is_finite_xy(b)) continue;
        const double ab_xmin = std::min(a.x, b.x);
        const double ab_xmax = std::max(a.x, b.x);
        const double ab_ymin = std::min(a.y, b.y);
        const double ab_ymax = std::max(a.y, b.y);
        const size_t j_end = (i == 0) ? (n - 1) : n;
        for (size_t j = i + 2; j < j_end; ++j) {
            const XY& c = ring[j];
            const XY& d = ring[(j + 1 == n) ? 0 : (j + 1)];
            if (std::max(c.x, d.x) < ab_xmin || std::min(c.x, d.x) > ab_xmax ||
                std::max(c.y, d.y) < ab_ymin || std::min(c.y, d.y) > ab_ymax) {
                continue;
            }
            if (segments_cross(a, b, c, d)) {
                return true;
            }
        }
    }
    return false;
}

bool point_in_ring(const XY& pt, const std::vector<XY>& ring) {
    const size_t n = ring.size();
    if (n < 3 || !is_finite_xy(pt)) return false;
    bool inside = false;
    for (size_t i = 0; i < n; ++i) {
        const XY& a = ring[i];
        const XY& b = ring[(i + 1 == n) ? 0 : (i + 1)];
        if (!std::isfinite(a.y) || !std::isfinite(b.y) || a.y == b.y) continue;
        const bool a_low = (a.y < b.y);
        const XY& lo = a_low ? a : b;
        const XY& hi = a_low ? b : a;
        if (pt.y >= lo.y && pt.y < hi.y) {
            if (!std::isfinite(lo.x) || !std::isfinite(hi.x)) continue;
            const double x_min = (lo.x < hi.x) ? lo.x : hi.x;
            const double x_max = (lo.x < hi.x) ? hi.x : lo.x;
            if (pt.x >= x_max) continue;
            if (pt.x < x_min) {
                inside = !inside;
                continue;
            }
            // 无除法自适应 Shewchuk 方向测试：上行边 lo->hi 左侧即射线向右严格穿越
            if (orient2d_adaptive(lo, hi, pt) > 0.0) {
                inside = !inside;
            }
        }
    }
    return inside;
}

std::vector<bool> points_in_ring(const std::vector<XY>& pts, const std::vector<XY>& ring) {
    std::vector<bool> out(pts.size(), false);
    const size_t nr = ring.size();
    if (pts.empty() || nr < 3) return out;

    struct RayEdge {
        XY lo;
        XY hi;
        double xmin;
        double xmax;
    };
    std::vector<RayEdge> edges;
    edges.reserve(nr);

    double rxmin = std::numeric_limits<double>::infinity();
    double rxmax = -std::numeric_limits<double>::infinity();
    double rymin = std::numeric_limits<double>::infinity();
    double rymax = -std::numeric_limits<double>::infinity();
    for (size_t i = 0; i < nr; ++i) {
        const XY& a = ring[i];
        const XY& b = ring[(i + 1 == nr) ? 0 : (i + 1)];
        if (is_finite_xy(a)) {
            if (a.x < rxmin) rxmin = a.x;
            if (a.x > rxmax) rxmax = a.x;
            if (a.y < rymin) rymin = a.y;
            if (a.y > rymax) rymax = a.y;
        }
        if (!is_finite_xy(a) || !is_finite_xy(b) || a.y == b.y) continue;
        const bool a_low = (a.y < b.y);
        const XY& lo = a_low ? a : b;
        const XY& hi = a_low ? b : a;
        edges.push_back({lo, hi, std::min(lo.x, hi.x), std::max(lo.x, hi.x)});
    }
    if (edges.empty()) return out;

    for (size_t i = 0; i < pts.size(); ++i) {
        const XY& pt = pts[i];
        if (!is_finite_xy(pt) || pt.x < rxmin || pt.x > rxmax || pt.y < rymin || pt.y > rymax) {
            continue;
        }
        bool inside = false;
        for (const auto& ed : edges) {
            if (pt.y >= ed.lo.y && pt.y < ed.hi.y) {
                if (pt.x >= ed.xmax) continue;
                if (pt.x < ed.xmin || orient2d_adaptive(ed.lo, ed.hi, pt) > 0.0) {
                    inside = !inside;
                }
            }
        }
        out[i] = inside;
    }
    return out;
}

std::vector<XY> clip_ring_halfplane(const std::vector<XY>& poly, double a, double b, double c) {
    const size_t n = poly.size();
    if (n == 0 || !std::isfinite(a) || !std::isfinite(b) || !std::isfinite(c)) return {};

    constexpr size_t kStackCap = 256;
    double side_stack[kStackCap];
    std::vector<double> side_heap;
    double* side = side_stack;
    if (n > kStackCap) {
        side_heap.resize(n);
        side = side_heap.data();
    }

    bool all_in = true;
    bool any_in = false;
    for (size_t i = 0; i < n; ++i) {
        if (!is_finite_xy(poly[i])) return {};
        const double pa = poly[i].x * a;
        const double pb = poly[i].y * b;
        double sv = (pa + pb) + c;
        if (!std::isfinite(sv)) return {};
        const double mag = std::abs(pa) + std::abs(pb) + std::abs(c);
        if (mag > 0.0 && std::abs(sv) < 1e-12 * mag) {
            const DD exact = dd_add(dd_add(two_prod(poly[i].x, a), two_prod(poly[i].y, b)), {c, 0.0});
            sv = (exact.hi != 0.0) ? exact.hi : exact.lo;
            if (!std::isfinite(sv)) return {};
        }
        side[i] = sv;
        const bool ins = (sv >= 0.0);
        all_in = all_in && ins;
        any_in = any_in || ins;
    }
    if (all_in) return poly;
    if (!any_in) return {};

    std::vector<XY> out;
    out.reserve(n + 4);
    auto push_unique = [&](const XY& pt) {
        if (out.empty() || out.back() != pt) {
            out.push_back(pt);
        }
    };
    for (size_t i = 0; i < n; ++i) {
        const size_t j = (i + 1 == n) ? 0 : (i + 1);
        const double si = side[i];
        const double sj = side[j];
        const bool in_i = (si >= 0.0);
        const bool in_j = (sj >= 0.0);
        if (in_i) {
            push_unique(poly[i]);
        }
        if (in_i != in_j && si != 0.0 && sj != 0.0) {
            push_unique(intersect_edge_symmetric(poly[i], poly[j], si, sj));
        }
    }
    while (out.size() >= 2 && out.front() == out.back()) {
        out.pop_back();
    }
    return out;
}

std::vector<XY> clip_ring_to_triangle(const std::vector<XY>& ring, const XY& p0, const XY& p1, const XY& p2) {
    if (ring.size() < 3) return {};
    XY q0 = p0, q1 = p1, q2 = p2;
    const double orient = orient2d_adaptive(q0, q1, q2);
    if (orient == 0.0) return {};
    if (orient < 0.0) {
        std::swap(q1, q2);
    }

    const XY tri[3] = {q0, q1, q2};
    bool using_ring = true;
    std::vector<XY> buf_a;
    std::vector<XY> buf_b;
    std::vector<XY>* cur_buf = nullptr;
    std::vector<XY>* next_buf = &buf_a;
    for (int i = 0; i < 3; ++i) {
        const XY& s = tri[i];
        const XY& e = tri[(i + 1 == 3) ? 0 : (i + 1)];
        const std::vector<XY>& src = using_ring ? ring : *cur_buf;
        const ClipStatus st = clip_ring_edge(src, s, e, *next_buf);
        if (st == ClipStatus::AllOut) return {};
        if (st == ClipStatus::Clipped) {
            using_ring = false;
            cur_buf = next_buf;
            next_buf = (next_buf == &buf_a) ? &buf_b : &buf_a;
        }
    }
    return using_ring ? ring : std::move(*cur_buf);
}

std::vector<XY> clip_convex_polygons(const std::vector<XY>& subject, const std::vector<XY>& clipper) {
    if (subject.size() < 3 || clipper.size() < 3) return {};
    std::vector<XY> clip = normalize_ring(clipper);
    std::vector<XY> poly = normalize_ring(subject);
    if (clip.size() < 3 || poly.size() < 3) return {};

    std::vector<XY> buf;
    const size_t n = clip.size();
    for (size_t i = 0; i < n; ++i) {
        const XY& s = clip[i];
        const XY& e = clip[(i + 1 == n) ? 0 : (i + 1)];
        const ClipStatus st = clip_ring_edge(poly, s, e, buf);
        if (st == ClipStatus::AllOut) return {};
        if (st == ClipStatus::Clipped) {
            poly.swap(buf);
        }
    }
    return poly;
}

std::pair<std::vector<XY>, std::vector<double>> clip_by_sign(
    const std::vector<XY>& poly, const std::vector<double>& values, bool positive) {
    const size_t n = std::min(poly.size(), values.size());
    if (n == 0) return {};

    bool all_in = true;
    bool any_in = false;
    for (size_t i = 0; i < n; ++i) {
        const double vi = values[i];
        if (!is_finite_xy(poly[i]) || !std::isfinite(vi)) return {};
        const bool ins = positive ? (vi >= 0.0) : (vi <= 0.0);
        all_in = all_in && ins;
        any_in = any_in || ins;
    }
    if (!any_in) return {};
    if (all_in) {
        return {
            std::vector<XY>(poly.begin(), poly.begin() + static_cast<std::ptrdiff_t>(n)),
            std::vector<double>(values.begin(), values.begin() + static_cast<std::ptrdiff_t>(n))
        };
    }

    std::vector<XY> out_pts;
    std::vector<double> out_vals;
    out_pts.reserve(n + 2);
    out_vals.reserve(n + 2);

    for (size_t i = 0; i < n; ++i) {
        const size_t j = (i + 1 == n) ? 0 : (i + 1);
        const double vi = values[i];
        const double vj = values[j];
        const bool in_i = positive ? (vi >= 0.0) : (vi <= 0.0);
        const bool in_j = positive ? (vj >= 0.0) : (vj <= 0.0);
        if (in_i) {
            out_pts.push_back(poly[i]);
            out_vals.push_back(vi);
        }
        if (in_i != in_j && vi != 0.0 && vj != 0.0) {
            out_pts.push_back(intersect_edge_symmetric(poly[i], poly[j], vi, vj));
            out_vals.push_back(0.0);
        }
    }
    return {std::move(out_pts), std::move(out_vals)};
}

std::pair<double, double> polygon_integral(const std::vector<XY>& poly, const std::vector<double>& values) {
    const size_t n = std::min(poly.size(), values.size());
    if (n < 3) return {0.0, 0.0};
    const double x0 = poly[0].x, y0 = poly[0].y, v0 = values[0];
    if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(v0)) {
        return {0.0, 0.0};
    }
    NeumaierSum twice_area;
    NeumaierSum six_integral;
    for (size_t i = 1; i + 1 < n; ++i) {
        const double x1 = poly[i].x - x0, y1 = poly[i].y - y0;
        const double x2 = poly[i + 1].x - x0, y2 = poly[i + 1].y - y0;
        const double cross = x1 * y2 - x2 * y1;
        const double term = cross * (v0 + values[i] + values[i + 1]);
        if (!std::isfinite(cross) || !std::isfinite(term)) {
            return {0.0, 0.0};
        }
        twice_area.add(cross);
        six_integral.add(term);
    }
    const double a2 = twice_area.value();
    const double i6 = six_integral.value();
    if (!std::isfinite(a2) || !std::isfinite(i6)) {
        return {0.0, 0.0};
    }
    const double area = a2 * 0.5;
    const double integral = i6 / 6.0;
    if (area < 0.0) return {-area, -integral};
    return {area, integral};
}

std::optional<std::tuple<double, double, double>> linear_plane(
    const XY& p0, const XY& p1, const XY& p2, double v0, double v1, double v2, double eps) {
    if (!is_finite_xy(p0) || !is_finite_xy(p1) || !is_finite_xy(p2) ||
        !std::isfinite(v0) || !std::isfinite(v1) || !std::isfinite(v2) || !std::isfinite(eps)) {
        return std::nullopt;
    }
    const double x1 = p1.x - p0.x, y1 = p1.y - p0.y;
    const double x2 = p2.x - p0.x, y2 = p2.y - p0.y;
    const double dl = x1 * y2;
    const double dr = x2 * y1;
    double det = dl - dr;
    const double detsum = std::abs(dl) + std::abs(dr);
    if (detsum > 0.0 && std::abs(det) < 3.3306690738754716e-16 * detsum) {
        det = orient2d_adaptive(p0, p1, p2);
    }
    const double eps_safe = std::max(eps, 0.0);
    if (!std::isfinite(det) || std::abs(det) <= eps_safe) return std::nullopt;
    const double a = ((v1 - v0) * y2 - (v2 - v0) * y1) / det;
    const double b = ((v2 - v0) * x1 - (v1 - v0) * x2) / det;
    const DD c_dd = dd_sub({v0, 0.0}, dd_add(two_prod(a, p0.x), two_prod(b, p0.y)));
    const double c = c_dd.hi + c_dd.lo;
    if (!std::isfinite(a) || !std::isfinite(b) || !std::isfinite(c)) return std::nullopt;
    return std::make_tuple(a, b, c);
}

std::vector<XY> zero_crossing_points(const std::vector<XY>& poly, const std::vector<double>& values) {
    std::vector<XY> points;
    const size_t n = std::min(poly.size(), values.size());
    if (n == 0) return points;
    points.reserve(2);
    for (size_t i = 0; i < n; ++i) {
        const size_t j = (i + 1 == n) ? 0 : (i + 1);
        const double vi = values[i];
        const double vj = values[j];
        if (!std::isfinite(vi) || !std::isfinite(vj) ||
            !is_finite_xy(poly[i]) || !is_finite_xy(poly[j])) {
            continue;
        }
        XY cand;
        if (vi == 0.0) {
            cand = poly[i];
        } else if ((vi > 0.0 && vj < 0.0) || (vi < 0.0 && vj > 0.0)) {
            cand = intersect_edge_symmetric(poly[i], poly[j], vi, vj);
        } else {
            continue;
        }
        bool dup = false;
        for (const auto& existing : points) {
            if (existing == cand) {
                dup = true;
                break;
            }
        }
        if (!dup) points.push_back(cand);
    }
    return points;
}

std::vector<Segment> clip_segment_to_ring(const XY& start, const XY& end, const std::vector<XY>& ring, bool inside) {
    if (!is_finite_xy(start) || !is_finite_xy(end)) return {};
    if (ring.size() < 3) return inside ? std::vector<Segment>{} : std::vector<Segment>{{start, end}};
    const double dx = end.x - start.x;
    const double dy = end.y - start.y;
    const double seg_len = std::hypot(dx, dy);
    if (!std::isfinite(seg_len) || seg_len <= 0.0) return {};

    const double pad = 1e-9 * std::max(seg_len, 1.0);
    const double sxmin = std::min(start.x, end.x) - pad;
    const double sxmax = std::max(start.x, end.x) + pad;
    const double symin = std::min(start.y, end.y) - pad;
    const double symax = std::max(start.y, end.y) + pad;

    std::vector<double> params;
    params.reserve(8);
    params.push_back(0.0);
    params.push_back(1.0);
    const size_t n = ring.size();
    for (size_t i = 0; i < n; ++i) {
        const XY& a = ring[i];
        const XY& b = ring[(i + 1 == n) ? 0 : (i + 1)];
        if (!is_finite_xy(a) || !is_finite_xy(b)) continue;
        if (std::max(a.x, b.x) < sxmin || std::min(a.x, b.x) > sxmax ||
            std::max(a.y, b.y) < symin || std::min(a.y, b.y) > symax) {
            continue;
        }
        const double ex = b.x - a.x;
        const double ey = b.y - a.y;
        const double edge_len = std::hypot(ex, ey);
        if (!std::isfinite(edge_len) || edge_len <= 0.0) continue;
        const double denom = dx * ey - dy * ex;
        if (std::abs(denom) <= 1e-15 * seg_len * edge_len) continue;
        const double diff_x = a.x - start.x;
        const double diff_y = a.y - start.y;
        const double t = (diff_x * ey - diff_y * ex) / denom;
        const double u = (diff_x * dy - diff_y * dx) / denom;
        if (t > 1e-12 && t < 1.0 - 1e-12 && u >= -1e-12 && u <= 1.0 + 1e-12) {
            params.push_back(t);
        }
    }
    std::sort(params.begin(), params.end());
    size_t unique_count = 1;
    for (size_t i = 1; i < params.size(); ++i) {
        if (params[i] - params[unique_count - 1] > 1e-12) {
            params[unique_count++] = params[i];
        }
    }
    params.resize(unique_count);
    if (params.back() < 1.0) {
        params.back() = 1.0;
    }

    std::vector<Segment> pieces;
    pieces.reserve(4);
    for (size_t i = 0; i + 1 < params.size(); ++i) {
        const double t0 = params[i], t1 = params[i + 1];
        if (t1 - t0 <= 1e-12) continue;
        const double tm = 0.5 * (t0 + t1);
        const XY mid{start.x + dx * tm, start.y + dy * tm};
        if (point_in_ring(mid, ring) != inside) continue;
        const Segment piece{
            {start.x + dx * t0, start.y + dy * t0},
            {start.x + dx * t1, start.y + dy * t1}
        };
        if (!pieces.empty() && pieces.back().second == piece.first) {
            pieces.back().second = piece.second;
        } else {
            pieces.push_back(piece);
        }
    }
    return pieces;
}

bool triangle_touches_ring(const XY& p0, const XY& p1, const XY& p2, const std::vector<XY>& ring, double eps) {
    if (ring.size() < 2 || !is_finite_xy(p0) || !is_finite_xy(p1) || !is_finite_xy(p2)) return false;
    const double tol = (std::isfinite(eps) && eps > 0.0) ? eps : 0.0;
    const double txmin = std::min(p0.x, std::min(p1.x, p2.x)) - tol;
    const double txmax = std::max(p0.x, std::max(p1.x, p2.x)) + tol;
    const double tymin = std::min(p0.y, std::min(p1.y, p2.y)) - tol;
    const double tymax = std::max(p0.y, std::max(p1.y, p2.y)) + tol;

    // 惰性计算三角形三条边的归一化法向：仅在有边界边通过 AABB 与线段轴检测时才执行 3 次 hypot/除法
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

    const size_t n = ring.size();
    for (size_t k = 0; k < n; ++k) {
        const XY& s = ring[k];
        const XY& e = ring[(k + 1 == n) ? 0 : (k + 1)];
        if (!is_finite_xy(s) || !is_finite_xy(e)) continue;
        if (std::max(s.x, e.x) < txmin || std::min(s.x, e.x) > txmax ||
            std::max(s.y, e.y) < tymin || std::min(s.y, e.y) > tymax) {
            continue;
        }
        // 分离轴测试（线段相对坐标法向 + 切向，消除大坐标抵消）
        const double dir_x = e.x - s.x;
        const double dir_y = e.y - s.y;
        const double len = std::hypot(dir_x, dir_y);
        if (len > 0.0 && std::isfinite(len)) {
            const double inv_len = 1.0 / len;
            const double ux = dir_x * inv_len;
            const double uy = dir_y * inv_len;
            const double nx = -uy;
            const double ny = ux;

            const double r0x = p0.x - s.x, r0y = p0.y - s.y;
            const double r1x = p1.x - s.x, r1y = p1.y - s.y;
            const double r2x = p2.x - s.x, r2y = p2.y - s.y;

            // 法向轴：线段投影为 [0, 0]
            const double np0 = r0x * nx + r0y * ny;
            const double np1 = r1x * nx + r1y * ny;
            const double np2 = r2x * nx + r2y * ny;
            if (std::max(np0, std::max(np1, np2)) < -tol ||
                std::min(np0, std::min(np1, np2)) > tol) {
                continue;
            }

            // 切向轴：线段投影为 [0, len]
            const double up0 = r0x * ux + r0y * uy;
            const double up1 = r1x * ux + r1y * uy;
            const double up2 = r2x * ux + r2y * uy;
            if (std::max(up0, std::max(up1, up2)) < -tol ||
                std::min(up0, std::min(up1, up2)) > len + tol) {
                continue;
            }
        }

        ensure_tri_axes();
        bool hit = true;
        for (int i = 0; i < 3; ++i) {
            const auto& ax = tri_axes[i];
            if (!ax.valid) continue;
            const double sp0 = (s.x - ax.origin.x) * ax.nx + (s.y - ax.origin.y) * ax.ny;
            const double sp1 = (e.x - ax.origin.x) * ax.nx + (e.y - ax.origin.y) * ax.ny;
            const double smin = (sp0 < sp1) ? sp0 : sp1;
            const double smax = (sp0 < sp1) ? sp1 : sp0;
            if (ax.tmax < smin - tol || ax.tmin > smax + tol) {
                hit = false;
                break;
            }
        }
        if (hit) return true;
    }
    return false;
}

void TriangleSpatialIndex::build(const CalculationResult& result, int target_grid_dim) {
    owner_ = &result;
    valid_count_ = 0;
    cell_offsets_.clear();
    cell_items_.clear();

    auto is_valid_tri = [](const Triangle& t) noexcept {
        return !t.is_boundary && std::isfinite(t.area) && t.area > 1e-12 &&
               std::isfinite(t.p0.x) && std::isfinite(t.p0.y) &&
               std::isfinite(t.p1.x) && std::isfinite(t.p1.y) &&
               std::isfinite(t.p2.x) && std::isfinite(t.p2.y);
    };

    xmin_ = std::numeric_limits<double>::infinity();
    ymin_ = std::numeric_limits<double>::infinity();
    xmax_ = -std::numeric_limits<double>::infinity();
    ymax_ = -std::numeric_limits<double>::infinity();
    for (const auto& t : result.triangles) {
        if (!is_valid_tri(t)) continue;
        ++valid_count_;
        xmin_ = std::min(xmin_, std::min(t.p0.x, std::min(t.p1.x, t.p2.x)));
        xmax_ = std::max(xmax_, std::max(t.p0.x, std::max(t.p1.x, t.p2.x)));
        ymin_ = std::min(ymin_, std::min(t.p0.y, std::min(t.p1.y, t.p2.y)));
        ymax_ = std::max(ymax_, std::max(t.p0.y, std::max(t.p1.y, t.p2.y)));
    }
    if (valid_count_ == 0) return;

    const double span_x = std::max(xmax_ - xmin_, 1e-6);
    const double span_y = std::max(ymax_ - ymin_, 1e-6);
    const int dim = (target_grid_dim > 0)
                        ? std::clamp(target_grid_dim, 4, 256)
                        : std::clamp(static_cast<int>(std::sqrt(static_cast<double>(valid_count_)) * 0.85), 16, 256);
    nx_ = dim;
    ny_ = dim;
    inv_dx_ = static_cast<double>(nx_) / span_x;
    inv_dy_ = static_cast<double>(ny_) / span_y;

    const size_t num_cells = static_cast<size_t>(nx_) * static_cast<size_t>(ny_);
    std::vector<int> counts(num_cells, 0);

    auto cell_bounds = [&](const Triangle& t, int& c0, int& r0, int& c1, int& r1) {
        const double bx0 = std::min(t.p0.x, std::min(t.p1.x, t.p2.x));
        const double bx1 = std::max(t.p0.x, std::max(t.p1.x, t.p2.x));
        const double by0 = std::min(t.p0.y, std::min(t.p1.y, t.p2.y));
        const double by1 = std::max(t.p0.y, std::max(t.p1.y, t.p2.y));
        c0 = clamp_cell((bx0 - xmin_) * inv_dx_, nx_ - 1);
        c1 = clamp_cell((bx1 - xmin_) * inv_dx_, nx_ - 1);
        r0 = clamp_cell((by0 - ymin_) * inv_dy_, ny_ - 1);
        r1 = clamp_cell((by1 - ymin_) * inv_dy_, ny_ - 1);
    };

    const size_t nx_sz = static_cast<size_t>(nx_);
    for (size_t idx = 0; idx < result.triangles.size(); ++idx) {
        const auto& t = result.triangles[idx];
        if (!is_valid_tri(t)) continue;
        int c0 = 0, r0 = 0, c1 = 0, r1 = 0;
        cell_bounds(t, c0, r0, c1, r1);
        for (int r = r0; r <= r1; ++r) {
            const size_t row_off = static_cast<size_t>(r) * nx_sz;
            for (int c = c0; c <= c1; ++c) {
                counts[row_off + static_cast<size_t>(c)] += 1;
            }
        }
    }

    cell_offsets_.assign(num_cells + 1, 0);
    for (size_t i = 0; i < num_cells; ++i) {
        cell_offsets_[i + 1] = cell_offsets_[i] + counts[i];
    }
    cell_items_.assign(static_cast<size_t>(cell_offsets_.back()), -1);
    std::vector<int> cursor = cell_offsets_;

    for (size_t idx = 0; idx < result.triangles.size(); ++idx) {
        const auto& t = result.triangles[idx];
        if (!is_valid_tri(t)) continue;
        int c0 = 0, r0 = 0, c1 = 0, r1 = 0;
        cell_bounds(t, c0, r0, c1, r1);
        const int tri_idx = static_cast<int>(idx);
        for (int r = r0; r <= r1; ++r) {
            const size_t row_off = static_cast<size_t>(r) * nx_sz;
            for (int c = c0; c <= c1; ++c) {
                const size_t cell = row_off + static_cast<size_t>(c);
                cell_items_[static_cast<size_t>(cursor[cell]++)] = tri_idx;
            }
        }
    }
}

std::optional<TriangleHit> TriangleSpatialIndex::locate(double x, double y) const {
    if (!owner_ || valid_count_ == 0 || !std::isfinite(x) || !std::isfinite(y)) return std::nullopt;
    if ((x - xmin_) < -1e-5 || (x - xmax_) > 1e-5 || (y - ymin_) < -1e-5 || (y - ymax_) > 1e-5) {
        return std::nullopt;
    }
    const int cx = clamp_cell((x - xmin_) * inv_dx_, nx_ - 1);
    const int cy = clamp_cell((y - ymin_) * inv_dy_, ny_ - 1);
    const size_t cell = static_cast<size_t>(cy) * static_cast<size_t>(nx_) + static_cast<size_t>(cx);
    const int start = cell_offsets_[cell];
    const int end = cell_offsets_[cell + 1];

    const auto& tris = owner_->triangles;
    auto build_hit = [&](int tri_idx, const Triangle& t, double u, double v, double w, double inv_denom) -> TriangleHit {
        TriangleHit hit;
        hit.tri_index = tri_idx;
        hit.u = u;
        hit.v = v;
        hit.w = w;
        hit.nat_z = u * t.p0.z + v * t.p1.z + w * t.p2.z;
        hit.des_z = u * t.p0.design_z + v * t.p1.design_z + w * t.p2.design_z;

        const double dx1 = t.p1.x - t.p0.x, dy1 = t.p1.y - t.p0.y, dz1 = t.p1.z - t.p0.z;
        const double dx2 = t.p2.x - t.p0.x, dy2 = t.p2.y - t.p0.y, dz2 = t.p2.z - t.p0.z;
        const double gx = (dz1 * dy2 - dz2 * dy1) * inv_denom;
        const double gy = (dx1 * dz2 - dx2 * dz1) * inv_denom;
        hit.slope_pct = std::hypot(gx, gy) * 100.0;
        if (gx == 0.0 && gy == 0.0) {
            hit.aspect_deg = 0.0;
        } else {
            hit.aspect_deg = std::atan2(-gx, -gy) * (180.0 / 3.14159265358979323846);
            if (hit.aspect_deg < 0.0) hit.aspect_deg += 360.0;
        }
        return hit;
    };

    int best_fb_idx = -1;
    double best_fb_min_bary = -1.0;
    double best_fb_u = 0.0, best_fb_v = 0.0, best_fb_w = 0.0, best_fb_inv = 0.0;

    for (int k = start; k < end; ++k) {
        const int tri_idx = cell_items_[static_cast<size_t>(k)];
        const auto& t = tris[static_cast<size_t>(tri_idx)];
        const double p0x = t.p0.x, p1x = t.p1.x, p2x = t.p2.x;
        const double xmin_t = std::min(p0x, std::min(p1x, p2x));
        const double xmax_t = std::max(p0x, std::max(p1x, p2x));
        if ((x - xmin_t) < -1e-6 || (x - xmax_t) > 1e-6) continue;
        const double p0y = t.p0.y, p1y = t.p1.y, p2y = t.p2.y;
        const double ymin_t = std::min(p0y, std::min(p1y, p2y));
        const double ymax_t = std::max(p0y, std::max(p1y, p2y));
        if ((y - ymin_t) < -1e-6 || (y - ymax_t) > 1e-6) continue;

        const double dy12 = p1y - p2y;
        const double dx21 = p2x - p1x;
        const double dx02 = p0x - p2x;
        const double dy02 = p0y - p2y;
        const double t1 = dy12 * dx02;
        const double t2 = dx21 * dy02;
        double denom = t1 + t2;
        const double detsum = std::abs(t1) + std::abs(t2);
        if (detsum > 0.0 && std::abs(denom) < 3.3306690738754716e-16 * detsum) {
            denom = orient2d_adaptive({p0x, p0y}, {p1x, p1y}, {p2x, p2y});
        }
        if (!std::isfinite(denom) || std::abs(denom) <= 1e-18) continue;

        const double inv_denom = 1.0 / denom;
        const double qx = x - p2x;
        const double qy = y - p2y;
        const double u = (dy12 * qx + dx21 * qy) * inv_denom;
        if (u < -1e-4) continue;
        const double v = (-dy02 * qx + dx02 * qy) * inv_denom;
        if (v < -1e-4) continue;
        const double w = 1.0 - u - v;
        if (w < -1e-4) continue;

        const double min_bary = std::min(u, std::min(v, w));
        if (min_bary >= 0.0) {
            return build_hit(tri_idx, t, u, v, w, inv_denom);
        }
        if (min_bary > best_fb_min_bary) {
            best_fb_min_bary = min_bary;
            best_fb_idx = tri_idx;
            best_fb_u = u;
            best_fb_v = v;
            best_fb_w = w;
            best_fb_inv = inv_denom;
        }
    }
    if (best_fb_idx >= 0) {
        return build_hit(
            best_fb_idx, tris[static_cast<size_t>(best_fb_idx)],
            best_fb_u, best_fb_v, best_fb_w, best_fb_inv);
    }
    return std::nullopt;
}

void PointSpatialIndex::build(const std::vector<SurveyPoint>& pts, int target_grid_dim) {
    owner_ = &pts;
    count_ = 0;
    cell_offsets_.clear();
    cell_items_.clear();
    if (pts.empty()) return;

    xmin_ = std::numeric_limits<double>::infinity();
    ymin_ = std::numeric_limits<double>::infinity();
    xmax_ = -std::numeric_limits<double>::infinity();
    ymax_ = -std::numeric_limits<double>::infinity();
    for (const auto& p : pts) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        ++count_;
        if (p.x < xmin_) xmin_ = p.x;
        if (p.x > xmax_) xmax_ = p.x;
        if (p.y < ymin_) ymin_ = p.y;
        if (p.y > ymax_) ymax_ = p.y;
    }
    if (count_ == 0) return;

    const int dim = (target_grid_dim > 0)
                        ? std::clamp(target_grid_dim, 8, 256)
                        : std::clamp(static_cast<int>(std::sqrt(static_cast<double>(count_) * 0.5)), 8, 256);
    nx_ = dim;
    ny_ = dim;
    const double dx = std::max(xmax_ - xmin_, 1e-3);
    const double dy = std::max(ymax_ - ymin_, 1e-3);
    inv_dx_ = static_cast<double>(nx_) / dx;
    inv_dy_ = static_cast<double>(ny_) / dy;

    const size_t nx_sz = static_cast<size_t>(nx_);
    const size_t num_cells = nx_sz * static_cast<size_t>(ny_);
    std::vector<int> counts(num_cells, 0);
    for (size_t i = 0; i < pts.size(); ++i) {
        if (!std::isfinite(pts[i].x) || !std::isfinite(pts[i].y)) continue;
        const int cx = clamp_cell((pts[i].x - xmin_) * inv_dx_, nx_ - 1);
        const int cy = clamp_cell((pts[i].y - ymin_) * inv_dy_, ny_ - 1);
        ++counts[static_cast<size_t>(cy) * nx_sz + static_cast<size_t>(cx)];
    }

    cell_offsets_.assign(num_cells + 1, 0);
    for (size_t i = 0; i < num_cells; ++i) {
        cell_offsets_[i + 1] = cell_offsets_[i] + counts[i];
    }
    cell_items_.assign(static_cast<size_t>(cell_offsets_.back()), -1);
    std::vector<int> cursor = cell_offsets_;

    for (size_t i = 0; i < pts.size(); ++i) {
        if (!std::isfinite(pts[i].x) || !std::isfinite(pts[i].y)) continue;
        const int cx = clamp_cell((pts[i].x - xmin_) * inv_dx_, nx_ - 1);
        const int cy = clamp_cell((pts[i].y - ymin_) * inv_dy_, ny_ - 1);
        const size_t cell = static_cast<size_t>(cy) * nx_sz + static_cast<size_t>(cx);
        cell_items_[static_cast<size_t>(cursor[cell]++)] = static_cast<int>(i);
    }
}

std::optional<int> PointSpatialIndex::nearest_within(double x, double y, double radius_m) const {
    if (!owner_ || count_ == 0 ||
        !std::isfinite(x) || !std::isfinite(y) || !std::isfinite(radius_m) || radius_m <= 0.0) {
        return std::nullopt;
    }
    if ((x - xmin_) < -radius_m || (x - xmax_) > radius_m ||
        (y - ymin_) < -radius_m || (y - ymax_) > radius_m) {
        return std::nullopt;
    }

    const double lx = x - xmin_;
    const double ly = y - ymin_;
    const int c0 = clamp_cell((lx - radius_m) * inv_dx_, nx_ - 1);
    const int c1 = clamp_cell((lx + radius_m) * inv_dx_, nx_ - 1);
    const int r0 = clamp_cell((ly - radius_m) * inv_dy_, ny_ - 1);
    const int r1 = clamp_cell((ly + radius_m) * inv_dy_, ny_ - 1);

    const auto& pts = *owner_;
    const size_t nx_sz = static_cast<size_t>(nx_);
    double best_d2 = radius_m * radius_m;
    int best_idx = -1;

    for (int r = r0; r <= r1; ++r) {
        const size_t row_off = static_cast<size_t>(r) * nx_sz;
        for (int c = c0; c <= c1; ++c) {
            const size_t cell = row_off + static_cast<size_t>(c);
            const int start = cell_offsets_[cell];
            const int end = cell_offsets_[cell + 1];
            for (int k = start; k < end; ++k) {
                const int pi = cell_items_[static_cast<size_t>(k)];
                const double dx = pts[static_cast<size_t>(pi)].x - x;
                const double dy = pts[static_cast<size_t>(pi)].y - y;
                const double d2 = dx * dx + dy * dy;
                if (d2 < best_d2 || (d2 == best_d2 && best_idx >= 0 && pi < best_idx)) {
                    best_d2 = d2;
                    best_idx = pi;
                }
            }
        }
    }
    return (best_idx >= 0) ? std::optional<int>(best_idx) : std::nullopt;
}

} // namespace tin
