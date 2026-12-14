#include "ui/cad_canvas.hpp"
#include "core/geometry.hpp"
#include "ui/theme.hpp"
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>

namespace tin::ui {

namespace {

constexpr double kMinScale = 1e-5;      // 1 px = 100 km（覆盖百公里至万公里级廊道全景）
constexpr double kMaxScale = 1e6;       // 1 px = 1 μm（覆盖微米级局部精细检视）
constexpr double kMaxWorldCoord = 1e12; // 相机中心护栏，防止极端拖拽/缩放溢出至 Inf
constexpr double kMaxScreenCoord = 1e7; // float32 屏幕投影护栏，阻断 Inf/NaN 进入 ImDrawList

inline float safe_screen_float(double v, float fallback = 0.0f) noexcept {
    if (!std::isfinite(v)) return fallback;
    if (v > kMaxScreenCoord) return static_cast<float>(kMaxScreenCoord);
    if (v < -kMaxScreenCoord) return static_cast<float>(-kMaxScreenCoord);
    return static_cast<float>(v);
}

inline double clamp_world_center(double v, double fallback = 0.0) noexcept {
    if (!std::isfinite(v)) return fallback;
    return std::clamp(v, -kMaxWorldCoord, kMaxWorldCoord);
}

ImU32 blend_over_opaque(ImU32 fg, ImU32 bg) noexcept {
    const uint32_t fa = (fg >> IM_COL32_A_SHIFT) & 0xFFu;
    const uint32_t ia = 255u - fa;
    const uint32_t fr = (fg >> IM_COL32_R_SHIFT) & 0xFFu;
    const uint32_t fg_c = (fg >> IM_COL32_G_SHIFT) & 0xFFu;
    const uint32_t fb = (fg >> IM_COL32_B_SHIFT) & 0xFFu;
    const uint32_t br = (bg >> IM_COL32_R_SHIFT) & 0xFFu;
    const uint32_t bg_c = (bg >> IM_COL32_G_SHIFT) & 0xFFu;
    const uint32_t bb = (bg >> IM_COL32_B_SHIFT) & 0xFFu;
    const uint32_t r = (fr * fa + br * ia + 127u) / 255u;
    const uint32_t g = (fg_c * fa + bg_c * ia + 127u) / 255u;
    const uint32_t b = (fb * fa + bb * ia + 127u) / 255u;
    return IM_COL32(r, g, b, 255);
}

uint64_t hash_double_bits(double v) {
    if (v == 0.0) v = 0.0; // 规范化 -0.0
    uint64_t bits = 0;
    static_assert(sizeof(bits) == sizeof(v));
    std::memcpy(&bits, &v, sizeof(bits));
    return bits;
}

uint64_t hash_combine(uint64_t h, uint64_t v) {
    return h ^ (v + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2));
}

uint64_t compute_points_signature(const std::vector<SurveyPoint>& pts) {
    uint64_t h = static_cast<uint64_t>(pts.size());
    h = hash_combine(h, static_cast<uint64_t>(reinterpret_cast<uintptr_t>(pts.data())));
    const size_t n = pts.size();
    if (n > 0) {
        const size_t samples = std::min<size_t>(n, 8);
        for (size_t s = 0; s < samples; ++s) {
            const size_t idx = (samples == 1) ? 0 : (s * (n - 1)) / (samples - 1);
            const auto& p = pts[idx];
            h = hash_combine(h, hash_double_bits(p.x));
            h = hash_combine(h, hash_double_bits(p.y));
            h = hash_combine(h, hash_double_bits(p.z));
        }
    }
    return h;
}

uint64_t compute_result_signature(const CalculationResult& res) {
    uint64_t h = static_cast<uint64_t>(res.triangles.size());
    h = hash_combine(h, static_cast<uint64_t>(reinterpret_cast<uintptr_t>(&res)));
    h = hash_combine(h, static_cast<uint64_t>(reinterpret_cast<uintptr_t>(res.triangles.data())));
    h = hash_combine(h, hash_double_bits(res.elapsed_ms));
    h = hash_combine(h, hash_double_bits(res.total_cut));
    h = hash_combine(h, hash_double_bits(res.total_fill));
    h = hash_combine(h, hash_double_bits(res.design_min));
    h = hash_combine(h, hash_double_bits(res.design_max));
    const size_t n = res.triangles.size();
    if (n > 0) {
        const size_t samples = std::min<size_t>(n, 8);
        for (size_t s = 0; s < samples; ++s) {
            const size_t idx = (samples == 1) ? 0 : (s * (n - 1)) / (samples - 1);
            const auto& t = res.triangles[idx];
            h = hash_combine(h, hash_double_bits(t.p0.x));
            h = hash_combine(h, hash_double_bits(t.p0.y));
            h = hash_combine(h, hash_double_bits(t.p0.z));
            h = hash_combine(h, hash_double_bits(t.p1.x));
            h = hash_combine(h, hash_double_bits(t.p2.y));
            h = hash_combine(h, hash_double_bits(t.p0.design_z));
            h = hash_combine(h, hash_double_bits(t.volume));
        }
    }
    return h;
}

uint64_t compute_poly_signature(const std::vector<XY>& pts) {
    uint64_t h = static_cast<uint64_t>(pts.size());
    for (const auto& p : pts) {
        h = hash_combine(h, hash_double_bits(p.x));
        h = hash_combine(h, hash_double_bits(p.y));
    }
    return h;
}

// 原点平移鞋带公式：在 CGCS2000 7~8 位大坐标下保持双精度完整有效位
double signed_area_shifted(const std::vector<XY>& ring) {
    const size_t n = ring.size();
    if (n < 3) return 0.0;
    const double ox = ring[0].x;
    const double oy = ring[0].y;
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) {
        const size_t j = (i + 1) % n;
        const double x0 = ring[i].x - ox;
        const double y0 = ring[i].y - oy;
        const double x1 = ring[j].x - ox;
        const double y1 = ring[j].y - oy;
        sum += x0 * y1 - x1 * y0;
    }
    return sum * 0.5;
}

// Liang-Barsky 2D 线段裁剪（世界坐标 double 精度），同时返回归一化起点参数 t0 以维持虚线相位连续
bool clip_segment_aabb(double x0, double y0, double x1, double y1,
                       double xmin, double ymin, double xmax, double ymax,
                       double& cx0, double& cy0, double& cx1, double& cy1,
                       double* out_t0 = nullptr) {
    if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(x1) || !std::isfinite(y1)) {
        return false;
    }
    if ((x0 < xmin && x1 < xmin) || (x0 > xmax && x1 > xmax) ||
        (y0 < ymin && y1 < ymin) || (y0 > ymax && y1 > ymax)) {
        return false;
    }
    if (x0 >= xmin && x0 <= xmax && x1 >= xmin && x1 <= xmax &&
        y0 >= ymin && y0 <= ymax && y1 >= ymin && y1 <= ymax) {
        cx0 = x0;
        cy0 = y0;
        cx1 = x1;
        cy1 = y1;
        if (out_t0) *out_t0 = 0.0;
        return true;
    }

    const double dx = x1 - x0;
    const double dy = y1 - y0;
    if (!std::isfinite(dx) || !std::isfinite(dy)) return false;
    double t0 = 0.0;
    double t1 = 1.0;
    auto clip_edge = [&](double p, double q) -> bool {
        if (p == 0.0) return q >= 0.0;
        const double r = q / p;
        if (!std::isfinite(r)) return false;
        if (p < 0.0) {
            if (r > t1) return false;
            if (r > t0) t0 = r;
        } else {
            if (r < t0) return false;
            if (r < t1) t1 = r;
        }
        return true;
    };

    if (!clip_edge(-dx, x0 - xmin)) return false;
    if (!clip_edge( dx, xmax - x0)) return false;
    if (!clip_edge(-dy, y0 - ymin)) return false;
    if (!clip_edge( dy, ymax - y0)) return false;
    if (t1 < t0) return false;

    cx0 = x0 + t0 * dx;
    cy0 = y0 + t0 * dy;
    cx1 = x0 + t1 * dx;
    cy1 = y0 + t1 * dy;
    if (!std::isfinite(cx0) || !std::isfinite(cy0) || !std::isfinite(cx1) || !std::isfinite(cy1)) {
        return false;
    }
    if (out_t0) *out_t0 = t0;
    return true;
}

// Sutherland-Hodgman 多边形视口裁剪（世界坐标 double 精度，复用外部缓冲零堆分配）
void clip_polygon_aabb(std::vector<XY>& poly, std::vector<XY>& scratch,
                       double xmin, double ymin, double xmax, double ymax) {
    if (poly.size() < 3 || !std::isfinite(xmin) || !std::isfinite(ymin) ||
        !std::isfinite(xmax) || !std::isfinite(ymax)) {
        poly.clear();
        return;
    }
    auto clip_plane = [&](auto inside_fn, auto intersect_fn) {
        scratch.clear();
        const size_t n = poly.size();
        if (n == 0) return;
        XY prev = poly.back();
        if (!std::isfinite(prev.x) || !std::isfinite(prev.y)) {
            poly.clear();
            return;
        }
        bool prev_in = inside_fn(prev);
        for (size_t i = 0; i < n; ++i) {
            const XY cur = poly[i];
            if (!std::isfinite(cur.x) || !std::isfinite(cur.y)) {
                poly.clear();
                return;
            }
            const bool cur_in = inside_fn(cur);
            if (cur_in) {
                if (!prev_in) scratch.push_back(intersect_fn(prev, cur));
                scratch.push_back(cur);
            } else if (prev_in) {
                scratch.push_back(intersect_fn(prev, cur));
            }
            prev = cur;
            prev_in = cur_in;
        }
        poly.swap(scratch);
    };

    auto safe_t = [](double num, double den) noexcept -> double {
        if (!std::isfinite(num) || !std::isfinite(den) || std::abs(den) <= 1e-18) return 0.0;
        const double r = num / den;
        return std::isfinite(r) ? std::clamp(r, 0.0, 1.0) : 0.0;
    };

    clip_plane(
        [xmin](const XY& p) { return p.x >= xmin; },
        [xmin, &safe_t](const XY& a, const XY& b) {
            const double t = safe_t(xmin - a.x, b.x - a.x);
            return XY{xmin, a.y + t * (b.y - a.y)};
        });
    if (poly.size() < 3) { poly.clear(); return; }

    clip_plane(
        [xmax](const XY& p) { return p.x <= xmax; },
        [xmax, &safe_t](const XY& a, const XY& b) {
            const double t = safe_t(xmax - a.x, b.x - a.x);
            return XY{xmax, a.y + t * (b.y - a.y)};
        });
    if (poly.size() < 3) { poly.clear(); return; }

    clip_plane(
        [ymin](const XY& p) { return p.y >= ymin; },
        [ymin, &safe_t](const XY& a, const XY& b) {
            const double t = safe_t(ymin - a.y, b.y - a.y);
            return XY{a.x + t * (b.x - a.x), ymin};
        });
    if (poly.size() < 3) { poly.clear(); return; }

    clip_plane(
        [ymax](const XY& p) { return p.y <= ymax; },
        [ymax, &safe_t](const XY& a, const XY& b) {
            const double t = safe_t(ymax - a.y, b.y - a.y);
            return XY{a.x + t * (b.x - a.x), ymax};
        });
    if (poly.size() < 3) poly.clear();
}

// 颜色映射：terrain 风格高程散点（蓝 -> 青绿 -> 黄 -> 褐白）
ImU32 elevation_ramp_color(double t, bool dark_mode) {
    if (!std::isfinite(t)) t = 0.0;
    t = std::clamp(t, 0.0, 1.0);
    unsigned char r = 0, g = 0, b = 0;
    if (t < 0.25) {
        double u = t / 0.25;
        r = static_cast<unsigned char>(50 + u * 10);
        g = static_cast<unsigned char>(120 + u * 90);
        b = static_cast<unsigned char>(235 - u * 45);
    } else if (t < 0.5) {
        double u = (t - 0.25) / 0.25;
        r = static_cast<unsigned char>(60 + u * 140);
        g = static_cast<unsigned char>(210 + u * 20);
        b = static_cast<unsigned char>(190 - u * 110);
    } else if (t < 0.75) {
        double u = (t - 0.5) / 0.25;
        r = static_cast<unsigned char>(200 + u * 35);
        g = static_cast<unsigned char>(230 - u * 75);
        b = static_cast<unsigned char>(80 - u * 20);
    } else {
        double u = (t - 0.75) / 0.25;
        r = static_cast<unsigned char>(235 + (dark_mode ? 20 : -30) * u);
        g = static_cast<unsigned char>(155 + (dark_mode ? 90 : -35) * u);
        b = static_cast<unsigned char>(60 + (dark_mode ? 180 : 20) * u);
    }
    return IM_COL32(r, g, b, 240);
}

ImU32 depth_heatmap_color(double dz, double max_abs, bool dark_mode) {
    if (!std::isfinite(dz)) dz = 0.0;
    double s = std::clamp(dz / std::max(max_abs, 0.5), -1.0, 1.0);
    unsigned char alpha = dark_mode ? 155 : 175;
    if (s >= 0.0) {
        double u = s;
        unsigned char r = static_cast<unsigned char>(165 + 48 * u);
        unsigned char g = static_cast<unsigned char>(160 - 95 * u);
        unsigned char b = static_cast<unsigned char>(138 - 78 * u);
        return IM_COL32(r, g, b, alpha);
    }
    double u = -s;
    unsigned char r = static_cast<unsigned char>(140 - 92 * u);
    unsigned char g = static_cast<unsigned char>(165 - 40 * u);
    unsigned char b = static_cast<unsigned char>(158 + 38 * u);
    return IM_COL32(r, g, b, alpha);
}

ImU32 slope_band_color(double slope_pct, bool dark_mode) {
    if (!std::isfinite(slope_pct) || slope_pct < 0.0) slope_pct = 0.0;
    unsigned char a = dark_mode ? 145 : 165;
    if (slope_pct < 3.0)  return IM_COL32(0x4E, 0x7A, 0x8F, a); // 平缓 <3%
    if (slope_pct < 8.0)  return IM_COL32(0x4F, 0x8F, 0x72, a); // 缓坡 3-8%
    if (slope_pct < 15.0) return IM_COL32(0xB8, 0x98, 0x42, a); // 中坡 8-15%
    if (slope_pct < 25.0) return IM_COL32(0xC9, 0x73, 0x3D, a); // 陡坡 15-25%
    return IM_COL32(0xB8, 0x46, 0x42, a);                       // 极陡 >25%
}

// 稳健耳切法支持任意凸/凹多边形填充（去重/共线清理/顶点数上限/顶点预算守卫，彻底消除 int 溢出 UB 与 O(N^3) 卡死）
void draw_polygon_filled(ImDrawList* dl, const std::vector<ImVec2>& src_pts,
                         std::vector<ImVec2>& pts, ImU32 color, int max_vtx) {
    if (src_pts.size() < 3 || dl->VtxBuffer.Size + 6 > max_vtx) return;
    if (src_pts.size() == 3) {
        if (!std::isfinite(src_pts[0].x) || !std::isfinite(src_pts[0].y) ||
            !std::isfinite(src_pts[1].x) || !std::isfinite(src_pts[1].y) ||
            !std::isfinite(src_pts[2].x) || !std::isfinite(src_pts[2].y)) {
            return;
        }
        dl->AddTriangleFilled(src_pts[0], src_pts[1], src_pts[2], color);
        return;
    }

    // 1. 屏幕空间相邻顶点去重 + 超大环等距抽稀（上限 512 顶点，防 O(N^3) 卡顿与顶点爆炸）
    pts.clear();
    const size_t src_n = src_pts.size();
    const size_t stride = (src_n > 512) ? ((src_n + 511) / 512) : 1;
    pts.reserve(std::min<size_t>(src_n, 512));
    for (size_t i = 0; i < src_n; i += stride) {
        const ImVec2 p = src_pts[i];
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) return;
        if (!pts.empty()) {
            const double dx = static_cast<double>(p.x) - static_cast<double>(pts.back().x);
            const double dy = static_cast<double>(p.y) - static_cast<double>(pts.back().y);
            if (dx * dx + dy * dy < 0.0625) continue; // < 0.25 px
        }
        pts.push_back(p);
    }
    while (pts.size() >= 2) {
        const double dx = static_cast<double>(pts.back().x) - static_cast<double>(pts.front().x);
        const double dy = static_cast<double>(pts.back().y) - static_cast<double>(pts.front().y);
        if (dx * dx + dy * dy < 0.0625) {
            pts.pop_back();
        } else {
            break;
        }
    }
    if (pts.size() < 3) return;
    if (pts.size() == 3) {
        dl->AddTriangleFilled(pts[0], pts[1], pts[2], color);
        return;
    }

    // 2. 计算屏幕坐标系有向面积（相对 pts[0] 平移消除浮点抵消）
    const double ox = static_cast<double>(pts[0].x);
    const double oy = static_cast<double>(pts[0].y);
    double area = 0.0;
    for (size_t i = 0; i < pts.size(); ++i) {
        const size_t j = (i + 1) % pts.size();
        const double x0 = static_cast<double>(pts[i].x) - ox;
        const double y0 = static_cast<double>(pts[i].y) - oy;
        const double x1 = static_cast<double>(pts[j].x) - ox;
        const double y1 = static_cast<double>(pts[j].y) - oy;
        area += x0 * y1 - x1 * y0;
    }
    if (!std::isfinite(area) || std::abs(area) < 0.05) return;
    if (area < 0.0) std::reverse(pts.begin(), pts.end());

    auto cross2 = [](const ImVec2& a, const ImVec2& b, const ImVec2& c) -> double {
        return (static_cast<double>(b.x) - static_cast<double>(a.x)) *
                   (static_cast<double>(c.y) - static_cast<double>(a.y)) -
               (static_cast<double>(b.y) - static_cast<double>(a.y)) *
                   (static_cast<double>(c.x) - static_cast<double>(a.x));
    };

    // 3. 剥离纯共线冗余顶点（解决 Sutherland-Hodgman 裁剪边共线点阻塞耳切的问题）
    for (size_t pass = 0; pass < 2 && pts.size() > 3; ++pass) {
        bool removed_any = false;
        size_t i = 0;
        while (i < pts.size() && pts.size() > 3) {
            const size_t n = pts.size();
            const ImVec2& a = pts[(i + n - 1) % n];
            const ImVec2& b = pts[i];
            const ImVec2& c = pts[(i + 1) % n];
            const double cr = cross2(a, b, c);
            const double dot = (static_cast<double>(b.x) - static_cast<double>(a.x)) *
                                   (static_cast<double>(c.x) - static_cast<double>(b.x)) +
                               (static_cast<double>(b.y) - static_cast<double>(a.y)) *
                                   (static_cast<double>(c.y) - static_cast<double>(b.y));
            if (std::abs(cr) <= 1e-4 && dot >= 0.0) {
                pts.erase(pts.begin() + static_cast<std::ptrdiff_t>(i));
                removed_any = true;
            } else {
                ++i;
            }
        }
        if (!removed_any) break;
    }
    if (pts.size() < 3) return;
    if (pts.size() == 3) {
        if (dl->VtxBuffer.Size + 6 <= max_vtx) {
            dl->AddTriangleFilled(pts[0], pts[1], pts[2], color);
        }
        return;
    }

    auto same_pt = [](const ImVec2& u, const ImVec2& v) -> bool {
        const double dx = static_cast<double>(u.x) - static_cast<double>(v.x);
        const double dy = static_cast<double>(u.y) - static_cast<double>(v.y);
        return dx * dx + dy * dy <= 1e-6;
    };
    auto in_tri = [&](const ImVec2& p, const ImVec2& a, const ImVec2& b, const ImVec2& c) -> bool {
        // 忽略与耳顶点重合的桥接点（防止凹多边形裁剪产生重合顶点导致耳切提前中止）
        if (same_pt(p, a) || same_pt(p, b) || same_pt(p, c)) return false;
        const double px = static_cast<double>(p.x), py = static_cast<double>(p.y);
        const double ax = static_cast<double>(a.x), ay = static_cast<double>(a.y);
        const double bx = static_cast<double>(b.x), by = static_cast<double>(b.y);
        const double cx = static_cast<double>(c.x), cy = static_cast<double>(c.y);
        const double c1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax);
        const double c2 = (cx - bx) * (py - by) - (cy - by) * (px - bx);
        const double c3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx);
        return c1 >= -1e-4 && c2 >= -1e-4 && c3 >= -1e-4;
    };

    size_t guard = pts.size() * 2 + 16;
    while (pts.size() > 3 && guard-- > 0) {
        if (dl->VtxBuffer.Size + 6 > max_vtx) return;
        bool clipped = false;
        const size_t n = pts.size();
        for (size_t i = 0; i < n; ++i) {
            const size_t prev = (i + n - 1) % n;
            const size_t next = (i + 1) % n;
            if (cross2(pts[prev], pts[i], pts[next]) <= 1e-4) continue;
            bool has_inside = false;
            for (size_t k = 0; k < n; ++k) {
                if (k == prev || k == i || k == next) continue;
                if (in_tri(pts[k], pts[prev], pts[i], pts[next])) {
                    has_inside = true;
                    break;
                }
            }
            if (!has_inside) {
                dl->AddTriangleFilled(pts[prev], pts[i], pts[next], color);
                pts.erase(pts.begin() + static_cast<std::ptrdiff_t>(i));
                clipped = true;
                break;
            }
        }
        if (!clipped) break;
    }
    if (pts.size() == 3 && dl->VtxBuffer.Size + 6 <= max_vtx) {
        dl->AddTriangleFilled(pts[0], pts[1], pts[2], color);
    }
}

void draw_dashed_line_clipped(ImDrawList* dl, ImVec2 a, ImVec2 b, ImU32 color, float thickness,
                              float dash = 7.0f, float gap = 5.0f, double phase_px = 0.0,
                              int max_vtx = std::numeric_limits<int>::max()) {
    if (!std::isfinite(a.x) || !std::isfinite(a.y) || !std::isfinite(b.x) || !std::isfinite(b.y)) {
        return;
    }
    if (dl->VtxBuffer.Size + 8 > max_vtx) return;
    if (dash <= 0.5f) dash = 1.0f;
    if (gap < 0.0f) gap = 0.0f;
    const double dx = static_cast<double>(b.x) - static_cast<double>(a.x);
    const double dy = static_cast<double>(b.y) - static_cast<double>(a.y);
    const double len = std::hypot(dx, dy);
    if (!std::isfinite(len) || len < 1.0) return;

    const double ux = dx / len;
    const double uy = dy / len;
    const double dash_d = static_cast<double>(dash);
    const double period = dash_d + static_cast<double>(gap);
    double phase = std::isfinite(phase_px) ? std::fmod(phase_px, period) : 0.0;
    if (phase < 0.0) phase += period;

    double cur = 0.0;
    if (phase > 0.0) {
        if (phase < dash_d && dl->VtxBuffer.Size + 8 <= max_vtx) {
            const double nxt = std::min(len, dash_d - phase);
            dl->AddLine(a,
                        ImVec2(static_cast<float>(static_cast<double>(a.x) + ux * nxt),
                               static_cast<float>(static_cast<double>(a.y) + uy * nxt)),
                        color, thickness);
        }
        cur = period - phase;
    }

    int guard = 1024;
    while (cur < len && guard-- > 0 && dl->VtxBuffer.Size + 8 <= max_vtx) {
        const double nxt = std::min(len, cur + dash_d);
        dl->AddLine(ImVec2(static_cast<float>(static_cast<double>(a.x) + ux * cur),
                           static_cast<float>(static_cast<double>(a.y) + uy * cur)),
                    ImVec2(static_cast<float>(static_cast<double>(a.x) + ux * nxt),
                           static_cast<float>(static_cast<double>(a.y) + uy * nxt)),
                    color, thickness);
        cur += period;
    }
}

bool point_in_tri_xy(double x, double y, const Triangle& tri) {
    if (!std::isfinite(x) || !std::isfinite(y)) return false;
    const auto &p0 = tri.p0, &p1 = tri.p1, &p2 = tri.p2;
    const double d = (p1.y - p2.y) * (p0.x - p2.x) + (p2.x - p1.x) * (p0.y - p2.y);
    if (!std::isfinite(d) || std::abs(d) < 1e-15) return false;
    const double a = ((p1.y - p2.y) * (x - p2.x) + (p2.x - p1.x) * (y - p2.y)) / d;
    const double b = ((p2.y - p0.y) * (x - p2.x) + (p0.x - p2.x) * (y - p2.y)) / d;
    const double c = 1.0 - a - b;
    constexpr double kEps = -1e-9;
    return std::isfinite(a) && std::isfinite(b) && a >= kEps && b >= kEps && c >= kEps;
}

} // namespace

double CadCanvas::safe_scale() const {
    return (std::isfinite(px_per_m_) && px_per_m_ >= kMinScale)
               ? std::min(px_per_m_, kMaxScale)
               : kMinScale;
}

ImVec2 CadCanvas::world_to_screen(double wx, double wy, const ImVec2& origin, const ImVec2& size) const {
    const double scale = safe_scale();
    const double ox = static_cast<double>(origin.x) + static_cast<double>(size.x) * 0.5;
    const double oy = static_cast<double>(origin.y) + static_cast<double>(size.y) * 0.5;
    const double sx = ox + (wx - center_x_) * scale;
    const double sy = oy - (wy - center_y_) * scale;
    return ImVec2(safe_screen_float(sx, static_cast<float>(ox)),
                  safe_screen_float(sy, static_cast<float>(oy)));
}

XY CadCanvas::screen_to_world(const ImVec2& sp, const ImVec2& origin, const ImVec2& size) const {
    const double scale = safe_scale();
    const double ox = static_cast<double>(origin.x) + static_cast<double>(size.x) * 0.5;
    const double oy = static_cast<double>(origin.y) + static_cast<double>(size.y) * 0.5;
    const double spx = std::isfinite(sp.x) ? static_cast<double>(sp.x) : ox;
    const double spy = std::isfinite(sp.y) ? static_cast<double>(sp.y) : oy;
    const double wx = center_x_ + (spx - ox) / scale;
    const double wy = center_y_ - (spy - oy) / scale;
    return XY{wx, wy};
}

XY CadCanvas::world_to_screen_exact(double wx, double wy) const {
    const double scale = safe_scale();
    const double ox = static_cast<double>(last_view_origin_.x) + static_cast<double>(last_view_size_.x) * 0.5;
    const double oy = static_cast<double>(last_view_origin_.y) + static_cast<double>(last_view_size_.y) * 0.5;
    return XY{ox + (wx - center_x_) * scale, oy - (wy - center_y_) * scale};
}

XY CadCanvas::screen_to_world_exact(double sx, double sy) const {
    const double scale = safe_scale();
    const double ox = static_cast<double>(last_view_origin_.x) + static_cast<double>(last_view_size_.x) * 0.5;
    const double oy = static_cast<double>(last_view_origin_.y) + static_cast<double>(last_view_size_.y) * 0.5;
    return XY{center_x_ + (sx - ox) / scale, center_y_ - (sy - oy) / scale};
}

ImVec2 CadCanvas::world_to_screen_pos(double wx, double wy) const {
    return world_to_screen(wx, wy, last_view_origin_, last_view_size_);
}

XY CadCanvas::screen_to_world_pos(const ImVec2& sp) const {
    return screen_to_world(sp, last_view_origin_, last_view_size_);
}

double CadCanvas::nice_step(double target_world) const {
    if (target_world <= 0.0 || !std::isfinite(target_world)) return 10.0;
    const double p = std::pow(10.0, std::floor(std::log10(target_world)));
    if (!std::isfinite(p) || p <= 0.0) return 10.0;
    const double norm = target_world / p;
    if (norm < 1.5) return 1.0 * p;
    if (norm < 3.5) return 2.0 * p;
    if (norm < 7.5) return 5.0 * p;
    return 10.0 * p;
}

void CadCanvas::fit_view(const std::vector<SurveyPoint>& points,
                         const std::vector<XY>& boundary,
                         const ImVec2& view_size) {
    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    bool any = false;
    for (const auto& p : points) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        xmin = std::min(xmin, p.x);
        xmax = std::max(xmax, p.x);
        ymin = std::min(ymin, p.y);
        ymax = std::max(ymax, p.y);
        any = true;
    }
    for (const auto& b : boundary) {
        if (!std::isfinite(b.x) || !std::isfinite(b.y)) continue;
        xmin = std::min(xmin, b.x);
        xmax = std::max(xmax, b.x);
        ymin = std::min(ymin, b.y);
        ymax = std::max(ymax, b.y);
        any = true;
    }
    if (!any) {
        center_x_ = 50.0;
        center_y_ = 50.0;
        px_per_m_ = 4.0;
        view_initialized_ = true;
        pending_fit_ = false;
        return;
    }
    const double raw_dx = xmax - xmin;
    const double raw_dy = ymax - ymin;
    if (!std::isfinite(raw_dx) || !std::isfinite(raw_dy)) {
        center_x_ = clamp_world_center(0.5 * xmin + 0.5 * xmax, 50.0);
        center_y_ = clamp_world_center(0.5 * ymin + 0.5 * ymax, 50.0);
        px_per_m_ = kMinScale;
        view_initialized_ = true;
        pending_fit_ = false;
        return;
    }
    center_x_ = clamp_world_center(xmin + 0.5 * raw_dx, 50.0);
    center_y_ = clamp_world_center(ymin + 0.5 * raw_dy, 50.0);
    const double max_raw_span = std::max(raw_dx, raw_dy);
    const double min_span = (max_raw_span > 1e-6 && max_raw_span < 1.0) ? 1e-5 : 1.0;
    const double dx = std::max(raw_dx, min_span);
    const double dy = std::max(raw_dy, min_span);
    const double vw = (std::isfinite(view_size.x) && view_size.x > 40.0f) ? static_cast<double>(view_size.x) : 900.0;
    const double vh = (std::isfinite(view_size.y) && view_size.y > 40.0f) ? static_cast<double>(view_size.y) : 650.0;
    // 窄长铁路站场自适应留白与铺满系数，提升长轴方向屏幕利用率
    const double aspect = std::max(dx, dy) / std::min(dx, dy);
    const double pad_x = (dx > dy * 2.5) ? 36.0 : 56.0;
    const double pad_y = (dy > dx * 2.5) ? 36.0 : 56.0;
    const double fill_ratio = (aspect >= 3.0) ? 0.93 : 0.90;
    const double avail_w = std::max(vw - pad_x, 80.0);
    const double avail_h = std::max(vh - pad_y, 80.0);
    px_per_m_ = std::min(avail_w / dx, avail_h / dy) * fill_ratio;
    if (!std::isfinite(px_per_m_)) px_per_m_ = 4.0;
    px_per_m_ = std::clamp(px_per_m_, kMinScale, kMaxScale);
    view_initialized_ = true;
    pending_fit_ = false;
}

void CadCanvas::focus_triangle(const Triangle& tri) {
    if (!std::isfinite(tri.p0.x) || !std::isfinite(tri.p0.y) ||
        !std::isfinite(tri.p1.x) || !std::isfinite(tri.p1.y) ||
        !std::isfinite(tri.p2.x) || !std::isfinite(tri.p2.y)) {
        return;
    }
    // 相对 p0 求质心，避免 7~8 位大坐标求和精度损失与差分溢出
    const double cx = tri.p0.x + ((tri.p1.x - tri.p0.x) + (tri.p2.x - tri.p0.x)) / 3.0;
    const double cy = tri.p0.y + ((tri.p1.y - tri.p0.y) + (tri.p2.y - tri.p0.y)) / 3.0;
    if (!std::isfinite(cx) || !std::isfinite(cy)) return;
    center_x_ = clamp_world_center(cx, center_x_);
    center_y_ = clamp_world_center(cy, center_y_);
    view_initialized_ = true;
}

void CadCanvas::focus_point(double x, double y, double target_span_m) {
    if (!std::isfinite(x) || !std::isfinite(y)) return;
    center_x_ = clamp_world_center(x, center_x_);
    center_y_ = clamp_world_center(y, center_y_);
    const double span = (std::isfinite(target_span_m) && target_span_m > 0.0)
                            ? std::max(target_span_m, 1e-4)
                            : 45.0;
    const double ref_px = has_view_size_
                              ? std::max(240.0, static_cast<double>(std::min(last_view_size_.x, last_view_size_.y)) * 0.72)
                              : 600.0;
    px_per_m_ = std::clamp(std::max(safe_scale(), ref_px / span), kMinScale, kMaxScale);
    view_initialized_ = true;
    pending_fit_ = false;
}

std::optional<SurveyPoint> CadCanvas::find_snap_point(
    const ImVec2& mouse, const std::vector<SurveyPoint>& pts,
    const ImVec2& origin, const ImVec2& size, float radius_px) const {
    if (!osnap_enabled || pts.empty() || !std::isfinite(radius_px) || radius_px <= 0.0f) {
        return std::nullopt;
    }
    const XY mw = screen_to_world(mouse, origin, size);
    if (!std::isfinite(mw.x) || !std::isfinite(mw.y)) return std::nullopt;
    const double rad_m = static_cast<double>(radius_px) / safe_scale();
    if (!std::isfinite(rad_m) || rad_m <= 0.0) return std::nullopt;
    // 用 indexed_pts_count_（原始 vector 长度）替代 pt_index_.point_count()（剔除 NaN 后计数），防止含单个 NaN 点时退化为全量线性扫描
    if (!pt_index_.empty() &&
        indexed_pts_ptr_ == pts.data() &&
        indexed_pts_count_ == pts.size() &&
        indexed_pts_sig_ == compute_points_signature(pts)) {
        if (auto idx = pt_index_.nearest_within(mw.x, mw.y, rad_m)) {
            if (*idx >= 0 && static_cast<size_t>(*idx) < pts.size()) {
                return pts[static_cast<size_t>(*idx)];
            }
        }
        return std::nullopt;
    }
    // 退化线性回退路径：AABB 预筛 + hypot 防极端缩放 rad_m^2 上下溢，同时消除 CGCS2000 float 截断误差
    double best_d = rad_m;
    std::optional<SurveyPoint> best;
    for (const auto& p : pts) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        const double dx = p.x - mw.x;
        if (std::abs(dx) > best_d) continue;
        const double dy = p.y - mw.y;
        if (std::abs(dy) > best_d) continue;
        const double d = std::hypot(dx, dy);
        if (std::isfinite(d) && d < best_d) {
            best_d = d;
            best = p;
        }
    }
    return best;
}

void CadCanvas::clear_draft() {
    draft_.clear();
    measure_pts_.clear();
    profile_first_.reset();
    dragging_draft_idx_ = -1;
    draft_drag_moved_ = false;
}

void CadCanvas::commit_draft(const CadCanvasCallbacks& callbacks) {
    if (draft_.empty()) return;
    std::vector<XY> cleaned;
    cleaned.reserve(draft_.size());
    for (const auto& p : draft_) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        if (!cleaned.empty() &&
            std::hypot(p.x - cleaned.back().x, p.y - cleaned.back().y) <= 1e-9) {
            continue;
        }
        cleaned.push_back(p);
    }
    const bool is_ring = (tool == CadToolMode::DrawBoundary || tool == CadToolMode::DrawHole);
    if (is_ring) {
        while (cleaned.size() >= 2 &&
               std::hypot(cleaned.back().x - cleaned.front().x,
                          cleaned.back().y - cleaned.front().y) <= 1e-9) {
            cleaned.pop_back();
        }
    }
    const size_t min_pts = is_ring ? 3u : ((tool == CadToolMode::DrawBreakline) ? 2u : 1u);
    if (cleaned.size() < min_pts) {
        // 顶点数不足时保留当前草稿不丢弃，并提示用户继续点选或右键撤销
        if (callbacks.on_status_hint) {
            callbacks.on_status_hint(
                is_ring ? "闭合区域至少需要 3 个不重合顶点，请继续左键选点（双击末点或点击首点闭合）"
                        : "特征线至少需要 2 个不重合顶点，请继续左键选点（双击末点结束）");
        }
        return;
    }
    dragging_draft_idx_ = -1;
    draft_drag_moved_ = false;
    if (callbacks.on_draft_committed) {
        callbacks.on_draft_committed(cleaned, tool);
    }
    draft_.clear();
}

void CadCanvas::render(const ProjectData& project,
                       const CalculationResult* result,
                       const std::optional<Segment>& profile_line,
                       int& selected_tri_id,
                       const CadCanvasCallbacks& callbacks,
                       const HaulPlanResult* haul,
                       const SlopeGradingResult* slope,
                       const SiteHealthReport* health,
                       const UncertaintyReport* uncertainty,
                       const SteppedPlatformResult* stepped,
                       const MultiBenchResult* multi_bench,
                       const CorridorResult* corridor,
                       const PitResult* pit,
                       const RunoffAnalysisResult* runoff_res,
                       const PipeTrenchResult* trench,
                       const StockpileResult* stockpile,
                       const ViewshedResult* viewshed,
                       const FloodSimResult* flood) {

    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0.0f, 0.0f));
    ImGui::BeginChild("CadViewportHost", ImVec2(-1, -1), true,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);
    ImGui::PopStyleVar();

    ImVec2 avail = ImGui::GetContentRegionAvail();
    if (avail.x < 40.0f || avail.y < 40.0f) {
        panning_ = false;
        pan_moved_ = false;
        pan_button_ = -1;
        box_dragging_ = false;
        dragging_draft_idx_ = -1;
        draft_drag_moved_ = false;
        hover_valid_ = false;
        last_stats_ = RenderStats{};
        ImGui::EndChild();
        return;
    }

    // 外部直接切换 tool 时同步清理上一工具的瞬态交互状态，消除跨工具残留草稿/拖拽/剖面起点
    if (tool != prev_tool_) {
        box_dragging_ = false;
        box_eval_valid_ = false;
        dragging_draft_idx_ = -1;
        draft_drag_moved_ = false;
        profile_first_.reset();
        if (prev_tool_ == CadToolMode::MeasureDist || prev_tool_ == CadToolMode::MeasureArea) {
            measure_pts_.clear();
        }
        if (prev_tool_ == CadToolMode::DrawBoundary ||
            prev_tool_ == CadToolMode::DrawHole ||
            prev_tool_ == CadToolMode::DrawBreakline) {
            draft_.clear();
        }
        if (panning_ && pan_button_ != ImGuiMouseButton_Middle) {
            panning_ = false;
            pan_moved_ = false;
            pan_button_ = -1;
        }
        prev_tool_ = tool;
    }

    ImVec2 canvas_p0 = ImGui::GetCursorScreenPos();
    ImVec2 canvas_p1 = ImVec2(canvas_p0.x + avail.x, canvas_p0.y + avail.y);

    // 预留左侧与顶部 CAD 坐标标尺条（严格按逻辑字体像素自适应 1x / 1.25x / 1.5x DPI 与 CGCS2000 7~8 位大坐标）
    // 首帧按与 fit_view 完全同源的中心 y 估值，保证首帧与次帧标尺宽度 100% 比特一致、零首帧视口偏移
    double ref_y_ruler = std::isfinite(center_y_) ? center_y_ : 0.0;
    if (!view_initialized_ || pending_fit_) {
        double ymin = std::numeric_limits<double>::max();
        double ymax = std::numeric_limits<double>::lowest();
        bool any_y = false;
        for (const auto& p : project.points) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            ymin = std::min(ymin, p.y);
            ymax = std::max(ymax, p.y);
            any_y = true;
        }
        for (const auto& b : project.boundary) {
            if (!std::isfinite(b.x) || !std::isfinite(b.y)) continue;
            ymin = std::min(ymin, b.y);
            ymax = std::max(ymax, b.y);
            any_y = true;
        }
        ref_y_ruler = any_y ? (ymin + 0.5 * (ymax - ymin)) : 50.0;
    }
    const double max_abs_y = std::abs(ref_y_ruler);
    const char* sample_y_lbl = (max_abs_y >= 1e7) ? "38500000"
                             : (max_abs_y >= 1e6) ? "3500000"
                             : (max_abs_y >= 1e5) ? "500000"
                                                  : "10000";
    const float min_ruler_l = (max_abs_y >= 1e6) ? 80.0f : ((max_abs_y >= 1e5) ? 72.0f : 56.0f);
    const float ruler_l = std::ceil(std::max(min_ruler_l, ImGui::CalcTextSize(sample_y_lbl).x + 14.0f));
    const float ruler_t = std::ceil(std::max(22.0f, ImGui::GetTextLineHeight() + 6.0f));
    // 严格保持在 ImGui 逻辑坐标系（与 io.MousePos 同源，绝不混用 DisplayFramebufferScale）并整数对齐防非整数 DPI 亚像素漂移
    ImVec2 view_origin = ImVec2(std::floor(canvas_p0.x + ruler_l), std::floor(canvas_p0.y + ruler_t));
    ImVec2 view_size = ImVec2(std::max(20.0f, std::floor(canvas_p1.x - view_origin.x)),
                              std::max(20.0f, std::floor(canvas_p1.y - view_origin.y)));
    ImVec2 view_end = ImVec2(view_origin.x + view_size.x, view_origin.y + view_size.y);
    last_view_origin_ = view_origin;
    last_view_size_ = view_size;
    has_view_size_ = true;

    if ((!view_initialized_ || pending_fit_) && (!project.points.empty() || !project.boundary.empty())) {
        fit_view(project.points, project.boundary, view_size);
    }

    ImGui::InvisibleButton("##cad_canvas_interact", avail,
                           ImGuiButtonFlags_MouseButtonLeft | ImGuiButtonFlags_MouseButtonRight |
                           ImGuiButtonFlags_MouseButtonMiddle);
    if (result != nullptr && !result->triangles.empty()) {
        const uint64_t tri_sig = compute_result_signature(*result);
        if (indexed_result_ != result ||
            indexed_tri_count_ != result->triangles.size() ||
            indexed_elapsed_ms_ != result->elapsed_ms ||
            indexed_tri_sig_ != tri_sig) {
            tri_index_.build(*result);
            indexed_result_ = result;
            indexed_tri_count_ = result->triangles.size();
            indexed_elapsed_ms_ = result->elapsed_ms;
            indexed_tri_sig_ = tri_sig;

            // 缓存三角网高程与挖填深极值（避免每帧遍历与 SurveyPoint 拷贝）
            double z_lo = std::numeric_limits<double>::max();
            double z_hi = std::numeric_limits<double>::lowest();
            double max_dz = 0.5;
            for (const auto& tri : result->triangles) {
                if (tri.is_boundary || tri.area <= 1e-12) continue;
                const SurveyPoint* vps[3] = {&tri.p0, &tri.p1, &tri.p2};
                for (const SurveyPoint* vp : vps) {
                    if (std::isfinite(vp->z)) {
                        z_lo = std::min(z_lo, vp->z);
                        z_hi = std::max(z_hi, vp->z);
                        if (std::isfinite(vp->design_z)) {
                            max_dz = std::max(max_dz, std::abs(vp->z - vp->design_z));
                        }
                    }
                }
            }
            if (z_hi < z_lo) {
                z_lo = 0.0;
                z_hi = 1.0;
            }
            cached_tri_z_lo_ = z_lo;
            cached_tri_z_hi_ = z_hi;
            cached_tri_max_dz_ = max_dz;
        }
    } else if (indexed_result_ != nullptr || !tri_index_.empty()) {
        // 同步清空空间索引，彻底阻断旧 CalculationResult 释放/置空后的悬空指针越界读
        tri_index_ = TriangleSpatialIndex{};
        indexed_result_ = nullptr;
        indexed_tri_count_ = 0;
        indexed_elapsed_ms_ = -1.0;
        indexed_tri_sig_ = 0;
        cached_tri_z_lo_ = 0.0;
        cached_tri_z_hi_ = 1.0;
        cached_tri_max_dz_ = 0.5;
        cached_measure_tri_sig_ = 0;
    }
    if (!project.points.empty()) {
        const uint64_t pts_sig = compute_points_signature(project.points);
        if (indexed_pts_ptr_ != project.points.data() ||
            indexed_pts_count_ != project.points.size() ||
            indexed_pts_sig_ != pts_sig) {
            pt_index_.build(project.points);
            indexed_pts_ptr_ = project.points.data();
            indexed_pts_count_ = project.points.size();
            indexed_pts_sig_ = pts_sig;

            double zmin = std::numeric_limits<double>::max();
            double zmax = std::numeric_limits<double>::lowest();
            double xmin_p = std::numeric_limits<double>::max();
            double xmax_p = std::numeric_limits<double>::lowest();
            double ymin_p = std::numeric_limits<double>::max();
            double ymax_p = std::numeric_limits<double>::lowest();
            bool any_xy = false;
            for (const auto& p : project.points) {
                if (std::isfinite(p.x) && std::isfinite(p.y)) {
                    xmin_p = std::min(xmin_p, p.x);
                    xmax_p = std::max(xmax_p, p.x);
                    ymin_p = std::min(ymin_p, p.y);
                    ymax_p = std::max(ymax_p, p.y);
                    any_xy = true;
                }
                if (std::isfinite(p.z)) {
                    zmin = std::min(zmin, p.z);
                    zmax = std::max(zmax, p.z);
                }
            }
            if (zmax < zmin) {
                zmin = 0.0;
                zmax = 1.0;
            }
            cached_pts_zmin_ = zmin;
            cached_pts_zmax_ = zmax;
            cached_pts_xmin_ = any_xy ? xmin_p : 0.0;
            cached_pts_xmax_ = any_xy ? xmax_p : 0.0;
            cached_pts_ymin_ = any_xy ? ymin_p : 0.0;
            cached_pts_ymax_ = any_xy ? ymax_p : 0.0;
            cached_pts_xy_valid_ = any_xy;
        }
    } else if (indexed_pts_count_ != 0 || !pt_index_.empty()) {
        pt_index_ = PointSpatialIndex{};
        indexed_pts_ptr_ = nullptr;
        indexed_pts_count_ = 0;
        indexed_pts_sig_ = 0;
        cached_pts_zmin_ = 0.0;
        cached_pts_zmax_ = 1.0;
        cached_pts_xmin_ = 0.0;
        cached_pts_xmax_ = 0.0;
        cached_pts_ymin_ = 0.0;
        cached_pts_ymax_ = 0.0;
        cached_pts_xy_valid_ = false;
    }
    bool hovered = ImGui::IsItemHovered();
    ImGuiIO& io = ImGui::GetIO();
    ImVec2 mouse = io.MousePos;

    auto mouse_pos_valid = [](const ImVec2& sp) noexcept -> bool {
        return ImGui::IsMousePosValid(&sp) &&
               std::isfinite(sp.x) && std::isfinite(sp.y) &&
               std::abs(sp.x) < 1e7f && std::abs(sp.y) < 1e7f;
    };
    auto in_viewport_px = [&](const ImVec2& sp) noexcept -> bool {
        return mouse_pos_valid(sp) &&
               sp.x >= view_origin.x && sp.x <= view_end.x &&
               sp.y >= view_origin.y && sp.y <= view_end.y;
    };

    const double view_cx_pre = static_cast<double>(view_origin.x) + static_cast<double>(view_size.x) * 0.5;
    const double view_cy_pre = static_cast<double>(view_origin.y) + static_cast<double>(view_size.y) * 0.5;
    const bool is_draw_tool = (tool == CadToolMode::DrawBoundary ||
                               tool == CadToolMode::DrawHole ||
                               tool == CadToolMode::DrawBreakline);
    const bool esc_pressed = !io.WantTextInput && ImGui::IsKeyPressed(ImGuiKey_Escape);

    // 计算当前高亮/捕捉点与鼠标交互（逻辑坐标全边界校核，确保 5 档 DPI 中心与边缘点击拾取精确）
    std::optional<SurveyPoint> snapped;
    bool select_dbl_clicked = false;
    if (hovered && in_viewport_px(mouse)) {
        hover_valid_ = true;
        hover_world_ = screen_to_world(mouse, view_origin, view_size);
        snapped = find_snap_point(mouse, project.points, view_origin, view_size);
        if (snapped.has_value()) {
            hover_world_ = XY{snapped->x, snapped->y};
        }

        // 滚轮以鼠标位置为中心无级缩放：采用纯增量公式消除 CGCS2000 (3.8e7) 相减抵消，撞极值时零漂移
        if (io.MouseWheel != 0.0f && std::isfinite(io.MouseWheel)) {
            const double old_scale = safe_scale();
            const double wheel = std::clamp(static_cast<double>(io.MouseWheel), -20.0, 20.0);
            const double factor = std::pow(1.18, wheel);
            const double new_scale = std::clamp(old_scale * factor, kMinScale, kMaxScale);
            px_per_m_ = new_scale;
            if (new_scale != old_scale) {
                const double inv_delta = (1.0 / old_scale) - (1.0 / new_scale);
                center_x_ = clamp_world_center(
                    center_x_ + (static_cast<double>(mouse.x) - view_cx_pre) * inv_delta, center_x_);
                center_y_ = clamp_world_center(
                    center_y_ - (static_cast<double>(mouse.y) - view_cy_pre) * inv_delta, center_y_);
                if (panning_) {
                    pan_start_cx_ = center_x_;
                    pan_start_cy_ = center_y_;
                    pan_start_mouse_ = mouse;
                }
                hover_world_ = screen_to_world(mouse, view_origin, view_size);
                snapped = find_snap_point(mouse, project.points, view_origin, view_size);
                if (snapped.has_value()) {
                    hover_world_ = XY{snapped->x, snapped->y};
                }
            }
        }

        // 双击左键在 Select 模式下复位视图（同时阻断同帧触发 pan/误选三角形）
        if (tool == CadToolMode::Select && ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
            fit_view(project.points, project.boundary, view_size);
            panning_ = false;
            pan_moved_ = false;
            pan_button_ = -1;
            select_dbl_clicked = true;
        }

        // 平移检测：仅在未处于拖拽/双击复位态时启动，避免多键同按劫持 pan_button_
        if (!select_dbl_clicked && !panning_ && !box_dragging_ && dragging_draft_idx_ < 0) {
            int clicked_pan_btn = -1;
            if (ImGui::IsMouseClicked(ImGuiMouseButton_Middle)) {
                clicked_pan_btn = ImGuiMouseButton_Middle;
            } else if (tool == CadToolMode::Select && ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
                clicked_pan_btn = ImGuiMouseButton_Left;
            } else if (tool == CadToolMode::Select && ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
                clicked_pan_btn = ImGuiMouseButton_Right;
            }
            if (clicked_pan_btn >= 0) {
                panning_ = true;
                pan_moved_ = false;
                pan_button_ = clicked_pan_btn;
                pan_start_mouse_ = mouse;
                pan_start_cx_ = center_x_;
                pan_start_cy_ = center_y_;
            }
        }
    } else {
        hover_valid_ = false;
    }

    if (panning_) {
        if (esc_pressed) {
            center_x_ = clamp_world_center(pan_start_cx_, center_x_);
            center_y_ = clamp_world_center(pan_start_cy_, center_y_);
            panning_ = false;
            pan_moved_ = false;
            pan_button_ = -1;
        } else {
            const bool down = (pan_button_ >= 0) ? ImGui::IsMouseDown(pan_button_) : false;
            if (down) {
                if (mouse_pos_valid(mouse)) {
                    const double dx = static_cast<double>(mouse.x) - static_cast<double>(pan_start_mouse_.x);
                    const double dy = static_cast<double>(mouse.y) - static_cast<double>(pan_start_mouse_.y);
                    if (std::hypot(dx, dy) > 4.0) pan_moved_ = true;
                    if (pan_moved_) {
                        const double inv_scale = 1.0 / safe_scale();
                        center_x_ = clamp_world_center(pan_start_cx_ - dx * inv_scale, pan_start_cx_);
                        center_y_ = clamp_world_center(pan_start_cy_ + dy * inv_scale, pan_start_cy_);
                    }
                }
            } else {
                // 仅左键未拖动且确由释放触发（排除失焦中断）时视为点选三角形，使用按下时刻逻辑坐标防微抖偏移
                if (!pan_moved_ && pan_button_ == ImGuiMouseButton_Left &&
                    ImGui::IsMouseReleased(ImGuiMouseButton_Left) &&
                    tool == CadToolMode::Select && in_viewport_px(pan_start_mouse_) &&
                    result != nullptr && !tri_index_.empty()) {
                    XY click_w = screen_to_world(pan_start_mouse_, view_origin, view_size);
                    if (auto hit = tri_index_.locate(click_w.x, click_w.y)) {
                        if (hit->tri_index >= 0 && static_cast<size_t>(hit->tri_index) < result->triangles.size()) {
                            const auto& tri = result->triangles[static_cast<size_t>(hit->tri_index)];
                            selected_tri_id = tri.id;
                            if (callbacks.on_triangle_selected) {
                                callbacks.on_triangle_selected(tri.id);
                            }
                        }
                    }
                }
                panning_ = false;
                pan_moved_ = false;
                pan_button_ = -1;
            }
        }
    }

    // 活跃草稿顶点拖拽状态机（全 double 精度 + OSNAP + 右键/ESC 撤销回滚 + 首点轻点闭合）
    if (dragging_draft_idx_ >= 0) {
        if (!is_draw_tool || static_cast<size_t>(dragging_draft_idx_) >= draft_.size()) {
            dragging_draft_idx_ = -1;
            draft_drag_moved_ = false;
        } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Right) || esc_pressed) {
            draft_[static_cast<size_t>(dragging_draft_idx_)] = draft_drag_orig_;
            dragging_draft_idx_ = -1;
            draft_drag_moved_ = false;
            if (callbacks.on_status_hint) {
                callbacks.on_status_hint("已取消顶点拖拽并恢复原位置");
            }
        } else if (ImGui::IsMouseDown(ImGuiMouseButton_Left)) {
            if (mouse_pos_valid(mouse)) {
                const double dx = static_cast<double>(mouse.x) - static_cast<double>(draft_drag_start_mouse_.x);
                const double dy = static_cast<double>(mouse.y) - static_cast<double>(draft_drag_start_mouse_.y);
                if (std::hypot(dx, dy) > 4.0) draft_drag_moved_ = true;
                if (draft_drag_moved_) {
                    const XY new_pt = (hovered && in_viewport_px(mouse) && snapped.has_value())
                                          ? XY{snapped->x, snapped->y}
                                          : screen_to_world(mouse, view_origin, view_size);
                    if (std::isfinite(new_pt.x) && std::isfinite(new_pt.y)) {
                        draft_[static_cast<size_t>(dragging_draft_idx_)] = new_pt;
                    }
                }
            }
        } else {
            const int drag_idx = dragging_draft_idx_;
            const bool moved = draft_drag_moved_;
            dragging_draft_idx_ = -1;
            draft_drag_moved_ = false;
            if (moved) {
                if (callbacks.on_status_hint) {
                    char msg[96];
                    std::snprintf(msg, sizeof(msg), "已调整草稿顶点 #%d", drag_idx + 1);
                    callbacks.on_status_hint(msg);
                }
            } else if (ImGui::IsMouseReleased(ImGuiMouseButton_Left) &&
                       drag_idx == 0 && draft_.size() >= 3 && tool != CadToolMode::DrawBreakline) {
                commit_draft(callbacks);
            }
        }
    }

    // 命中测试当前悬停的草稿夹点（用于顶点拖拽与首点闭合高亮）
    int hovered_draft_idx = -1;
    if (hovered && in_viewport_px(mouse) && is_draw_tool && !draft_.empty() && !panning_) {
        const double cur_scale = safe_scale();
        double best_px = 7.5;
        for (size_t i = 0; i < draft_.size(); ++i) {
            const double sx = view_cx_pre + (draft_[i].x - center_x_) * cur_scale;
            const double sy = view_cy_pre - (draft_[i].y - center_y_) * cur_scale;
            const double d = std::hypot(static_cast<double>(mouse.x) - sx,
                                        static_cast<double>(mouse.y) - sy);
            if (std::isfinite(d) && d <= best_px) {
                best_px = d;
                hovered_draft_idx = static_cast<int>(i);
            }
        }
    }

    // 绘图/剖面拾取/量测/框选/点查左右键事件（与中键平移和顶点拖拽互斥）
    if (hovered && in_viewport_px(mouse) && tool != CadToolMode::Select &&
        !panning_ && dragging_draft_idx_ < 0) {
        if (tool == CadToolMode::BoxQuery) {
            if (ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
                const XY start_w = screen_to_world(mouse, view_origin, view_size);
                if (std::isfinite(start_w.x) && std::isfinite(start_w.y)) {
                    box_dragging_ = true;
                    box_start_world_ = start_w;
                    box_cur_world_ = start_w;
                    box_eval_valid_ = false;
                    if (result != nullptr && result->triangles.size() <= 50000) {
                        box_query_result = compute_region_earthwork(
                            *result, box_start_world_.x, box_start_world_.y,
                            box_start_world_.x, box_start_world_.y);
                        box_last_eval_world_ = start_w;
                        box_eval_valid_ = true;
                    } else {
                        box_query_result.reset();
                    }
                }
            } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
                box_dragging_ = false;
                box_eval_valid_ = false;
                box_query_result.reset();
                if (callbacks.on_status_hint) {
                    callbacks.on_status_hint("已清除框选区域");
                }
            }
        } else if (is_draw_tool) {
            if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
                dragging_draft_idx_ = -1;
                draft_drag_moved_ = false;
                if (hovered_draft_idx < 0) {
                    const XY pt = snapped.has_value()
                                      ? XY{snapped->x, snapped->y}
                                      : screen_to_world(mouse, view_origin, view_size);
                    if (std::isfinite(pt.x) && std::isfinite(pt.y)) {
                        bool append_pt = draft_.empty();
                        if (!draft_.empty()) {
                            const double cur_scale = safe_scale();
                            const double sx = view_cx_pre + (draft_.back().x - center_x_) * cur_scale;
                            const double sy = view_cy_pre - (draft_.back().y - center_y_) * cur_scale;
                            const double px_dist = std::hypot(static_cast<double>(mouse.x) - sx,
                                                              static_cast<double>(mouse.y) - sy);
                            const double w_dist = std::hypot(pt.x - draft_.back().x, pt.y - draft_.back().y);
                            append_pt = (px_dist > 6.0 && w_dist > 1e-9);
                        }
                        if (append_pt) draft_.push_back(pt);
                    }
                }
                commit_draft(callbacks);
            } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
                if (hovered_draft_idx >= 0) {
                    dragging_draft_idx_ = hovered_draft_idx;
                    draft_drag_moved_ = false;
                    draft_drag_start_mouse_ = mouse;
                    draft_drag_orig_ = draft_[static_cast<size_t>(hovered_draft_idx)];
                } else {
                    const XY pt = snapped.has_value()
                                      ? XY{snapped->x, snapped->y}
                                      : screen_to_world(mouse, view_origin, view_size);
                    if (std::isfinite(pt.x) && std::isfinite(pt.y)) {
                        const bool dup = !draft_.empty() &&
                                         std::hypot(pt.x - draft_.back().x, pt.y - draft_.back().y) <= 1e-9;
                        if (!dup) {
                            draft_.push_back(pt);
                        }
                    }
                }
            } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
                if (!draft_.empty()) {
                    draft_.pop_back();
                    if (callbacks.on_status_hint) {
                        char msg[96];
                        std::snprintf(msg, sizeof(msg), "已撤销上一顶点（剩余 %zu 点）", draft_.size());
                        callbacks.on_status_hint(msg);
                    }
                }
            }
        } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Left)) {
            const XY pt = snapped.has_value()
                              ? XY{snapped->x, snapped->y}
                              : screen_to_world(mouse, view_origin, view_size);
            if (std::isfinite(pt.x) && std::isfinite(pt.y)) {
                if (tool == CadToolMode::QueryPoint) {
                    if (!ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left) &&
                        result != nullptr && !tri_index_.empty()) {
                        if (auto hit = tri_index_.locate(pt.x, pt.y)) {
                            query_pins.push_back(ElevationPin{pt, hit->nat_z, hit->des_z, hit->slope_pct});
                            if (callbacks.on_status_hint) {
                                char msg[160];
                                std::snprintf(msg, sizeof(msg), "点查高程: Z=%.2fm, 设计=%.2fm (%+.2fm)",
                                              hit->nat_z, hit->des_z, hit->nat_z - hit->des_z);
                                callbacks.on_status_hint(msg);
                            }
                        }
                    }
                } else if (tool == CadToolMode::PickProfile) {
                    if (!profile_first_.has_value()) {
                        profile_first_ = pt;
                        if (callbacks.on_status_hint) {
                            callbacks.on_status_hint("剖面拾取: 已定点 A，请左键点击终点 A'");
                        }
                    } else {
                        const XY a = *profile_first_;
                        if (std::hypot(pt.x - a.x, pt.y - a.y) > 1e-6) {
                            profile_first_.reset();
                            if (callbacks.on_profile_picked) {
                                callbacks.on_profile_picked(a, pt);
                            }
                        } else if (callbacks.on_status_hint) {
                            callbacks.on_status_hint("剖面终点与起点 A 重合，请另选终点 A'");
                        }
                    }
                } else if (tool == CadToolMode::MeasureDist || tool == CadToolMode::MeasureArea) {
                    bool skip_dup = false;
                    if (!measure_pts_.empty()) {
                        const double w_dist = std::hypot(pt.x - measure_pts_.back().x,
                                                         pt.y - measure_pts_.back().y);
                        if (w_dist <= 1e-9) {
                            skip_dup = true;
                        } else if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
                            const double cur_scale = safe_scale();
                            const double sx = view_cx_pre + (measure_pts_.back().x - center_x_) * cur_scale;
                            const double sy = view_cy_pre - (measure_pts_.back().y - center_y_) * cur_scale;
                            if (std::hypot(static_cast<double>(mouse.x) - sx,
                                           static_cast<double>(mouse.y) - sy) <= 6.0) {
                                skip_dup = true;
                            }
                        }
                    }
                    if (!skip_dup) {
                        measure_pts_.push_back(pt);
                    }
                    if (callbacks.on_status_hint) {
                        callbacks.on_status_hint(
                            (tool == CadToolMode::MeasureDist)
                                ? "测距模式: 左键续点，右键撤销/清空"
                                : "测面积模式: 左键加顶点（≥3点自动统计闭合面积与区域方量），右键清空");
                    }
                }
            }
        } else if (ImGui::IsMouseClicked(ImGuiMouseButton_Right)) {
            if (tool == CadToolMode::QueryPoint) {
                if (!query_pins.empty()) query_pins.pop_back();
            } else if (tool == CadToolMode::PickProfile) {
                if (profile_first_.has_value()) {
                    profile_first_.reset();
                    if (callbacks.on_status_hint) {
                        callbacks.on_status_hint("已取消剖面起点 A");
                    }
                }
            } else if (tool == CadToolMode::MeasureDist || tool == CadToolMode::MeasureArea) {
                if (!measure_pts_.empty()) measure_pts_.pop_back();
            }
        }
    }
    if (box_dragging_) {
        if (tool != CadToolMode::BoxQuery || ImGui::IsMouseClicked(ImGuiMouseButton_Right) || esc_pressed) {
            box_dragging_ = false;
            box_eval_valid_ = false;
            box_query_result.reset();
            if (callbacks.on_status_hint) {
                callbacks.on_status_hint("已取消框选算量");
            }
        } else {
            if (mouse_pos_valid(mouse)) {
                const XY cur_w = screen_to_world(mouse, view_origin, view_size);
                if (std::isfinite(cur_w.x) && std::isfinite(cur_w.y)) {
                    box_cur_world_ = cur_w;
                }
            }
            const bool released = !ImGui::IsMouseDown(ImGuiMouseButton_Left);
            const bool allow_live_eval = (result != nullptr && result->triangles.size() <= 50000);
            const bool moved_since_eval = !box_eval_valid_ || (box_cur_world_ != box_last_eval_world_);
            if (result != nullptr && ((allow_live_eval && moved_since_eval) || (released && moved_since_eval))) {
                box_query_result = compute_region_earthwork(
                    *result, box_start_world_.x, box_start_world_.y,
                    box_cur_world_.x, box_cur_world_.y);
                box_last_eval_world_ = box_cur_world_;
                box_eval_valid_ = true;
            }
            if (released) {
                box_dragging_ = false;
                if (box_query_result && callbacks.on_status_hint) {
                    char msg[192];
                    std::snprintf(msg, sizeof(msg),
                                  "框选算量: 面积 %.1f m² | 挖 %.1f m³ | 填 %.1f m³ | 净方 %+.1f m³",
                                  box_query_result->area, box_query_result->cut_volume,
                                  box_query_result->fill_volume, box_query_result->net_volume);
                    callbacks.on_status_hint(msg);
                }
            }
        }
    }

    ImDrawList* dl = ImGui::GetWindowDrawList();

    // 统一铁路工程双主题色表（Deep Slate Dark #0F141B vs Daylight Studio Light #EBF0F6）
    const ThemePalette& pal = theme_palette(dark_mode);
    ImU32 bg_col = pal.canvas_bg_u32;
    ImU32 ruler_bg = pal.surface_bg_u32;
    ImU32 ruler_txt = pal.text_secondary_u32;
    ImU32 grid_col = dark_mode ? col32(0x1B, 0x25, 0x33) : col32(0xD5, 0xDF, 0xEC);
    ImU32 tin_col = dark_mode ? col32(0x4E, 0x62, 0x7A, 132) : col32(0x94, 0xA3, 0xB8, 160);
    ImU32 cut_fill_col = dark_mode ? col32(0xEF, 0x53, 0x50, 122) : col32(0xDC, 0x26, 0x26, 136);
    ImU32 fill_fill_col = dark_mode ? col32(0x29, 0xB6, 0xF6, 118) : col32(0x02, 0x84, 0xC7, 134);
    ImU32 zero_col = dark_mode ? col32(0xF5, 0x9E, 0x0B, 252) : col32(0xD9, 0x77, 0x06, 252);
    ImU32 c_minor_col = dark_mode ? col32(0x94, 0x75, 0x45, 185) : col32(0xA3, 0x72, 0x2F, 165);
    ImU32 c_major_col = dark_mode ? col32(0xE0, 0xA8, 0x45, 235) : col32(0x85, 0x51, 0x10, 235);
    ImU32 grid_line_col = dark_mode ? col32(0x3B, 0x82, 0xF6, 155) : col32(0x1D, 0x4E, 0xD8, 165);
    ImU32 grid_txt_col = dark_mode ? col32(0xBD, 0xDA, 0xF8, 235) : col32(0x1E, 0x40, 0xAF, 240);
    ImU32 bnd_col = pal.accent_u32;
    ImU32 hole_col = pal.cut_u32;
    ImU32 bl_col = dark_mode ? col32(0x60, 0xA5, 0xFA, 240) : col32(0x25, 0x63, 0xEB, 240);
    ImU32 pt_label_col = dark_mode ? col32(0xE2, 0xD4, 0x9C, 228) : col32(0x1E, 0x29, 0x3B, 230);
    ImU32 prof_col = pal.warning_u32;
    ImU32 sel_col = dark_mode ? col32(0xF5, 0x9E, 0x0B, 255) : col32(0xEA, 0x58, 0x0C, 255);

    // 帧级 ImDrawList 顶点预算保护：
    // - 当 16-bit 索引且未启用 AllowVtxOffset（如无头测试/GLES）时，硬限 60k（严防 65536 断言/回绕崩溃）
    // - 当启用 AllowVtxOffset 或 32-bit 索引时，硬限 360k 防止百万三角网/五十万测点单帧千万顶点卡死
    const bool vtx_offset_ok = (sizeof(ImDrawIdx) >= 4) ||
                               ((dl->Flags & ImDrawListFlags_AllowVtxOffset) != 0);
    const int vtx_start = dl->VtxBuffer.Size;
    const int hard_vtx_cap = vtx_offset_ok ? 360000 : 60000;
    const int hud_reserve_vtx = vtx_offset_ok ? 12000 : 6000;
    const int geom_vtx_cap = std::max(vtx_start, hard_vtx_cap - hud_reserve_vtx);
    const int overlay_vtx_cap = std::max(geom_vtx_cap, hard_vtx_cap - 2500);
    const int hud_vtx_cap = vtx_offset_ok ? (hard_vtx_cap + 16000) : 64000;
    bool vtx_budget_clamped = false;
    bool tri_lod_active = false;
    bool point_lod_active = false;

    auto can_emit = [&](int est_vtx, int cap) noexcept -> bool {
        if (dl->VtxBuffer.Size + est_vtx <= cap) return true;
        vtx_budget_clamped = true;
        return false;
    };

    // 填充视口与标尺底色
    dl->AddRectFilled(view_origin, view_end, bg_col);
    dl->AddRectFilled(canvas_p0, ImVec2(canvas_p1.x, view_origin.y), ruler_bg);
    dl->AddRectFilled(canvas_p0, ImVec2(view_origin.x, canvas_p1.y), ruler_bg);

    // 裁剪主图形区
    dl->PushClipRect(view_origin, view_end, true);

    const double scale = safe_scale();
    const double view_cx = static_cast<double>(view_origin.x) + static_cast<double>(view_size.x) * 0.5;
    const double view_cy = static_cast<double>(view_origin.y) + static_cast<double>(view_size.y) * 0.5;
    auto w2s = [&](double wx, double wy) -> ImVec2 {
        return ImVec2(safe_screen_float(view_cx + (wx - center_x_) * scale, static_cast<float>(view_cx)),
                      safe_screen_float(view_cy - (wy - center_y_) * scale, static_cast<float>(view_cy)));
    };

    XY w_min = screen_to_world(ImVec2(view_origin.x, view_end.y), view_origin, view_size);
    XY w_max = screen_to_world(ImVec2(view_end.x, view_origin.y), view_origin, view_size);
    const double clip_pad_w = 8.0 / scale;
    const double clip_xmin = w_min.x - clip_pad_w;
    const double clip_xmax = w_max.x + clip_pad_w;
    const double clip_ymin = w_min.y - clip_pad_w;
    const double clip_ymax = w_max.y + clip_pad_w;
    const double far_tri_pad_w = 4096.0 / scale;
    const double far_poly_pad_w = 4096.0 / scale;

    auto pt_in_view = [&](double wx, double wy, double extra_px = 16.0) -> bool {
        if (!std::isfinite(wx) || !std::isfinite(wy)) return false;
        const double m = extra_px / scale;
        return wx >= w_min.x - m && wx <= w_max.x + m && wy >= w_min.y - m && wy <= w_max.y + m;
    };
    auto draw_line_world = [&](double x0, double y0, double x1, double y1, ImU32 col, float thickness,
                               int max_vtx = -1) {
        const int cap = (max_vtx >= 0) ? max_vtx : geom_vtx_cap;
        if (!can_emit(8, cap)) return;
        double cx0 = 0.0, cy0 = 0.0, cx1 = 0.0, cy1 = 0.0;
        if (!clip_segment_aabb(x0, y0, x1, y1, clip_xmin, clip_ymin, clip_xmax, clip_ymax, cx0, cy0, cx1, cy1)) {
            return;
        }
        dl->AddLine(w2s(cx0, cy0), w2s(cx1, cy1), col, thickness);
    };
    auto draw_dashed_world = [&](double x0, double y0, double x1, double y1, ImU32 col, float thickness,
                                 float dash = 7.0f, float gap = 5.0f, int max_vtx = -1) {
        const int cap = (max_vtx >= 0) ? max_vtx : geom_vtx_cap;
        if (!can_emit(8, cap)) return;
        double cx0 = 0.0, cy0 = 0.0, cx1 = 0.0, cy1 = 0.0, t0 = 0.0;
        if (!clip_segment_aabb(x0, y0, x1, y1, clip_xmin, clip_ymin, clip_xmax, clip_ymax, cx0, cy0, cx1, cy1, &t0)) {
            return;
        }
        const double seg_len = std::hypot(x1 - x0, y1 - y0);
        const double phase_px = (t0 > 0.0 && std::isfinite(seg_len)) ? (t0 * seg_len * scale) : 0.0;
        draw_dashed_line_clipped(dl, w2s(cx0, cy0), w2s(cx1, cy1), col, thickness, dash, gap, phase_px, cap);
    };
    auto draw_tri_filled_world = [&](double x0, double y0, double x1, double y1, double x2, double y2,
                                     ImU32 col, int max_vtx = -1) {
        const int cap = (max_vtx >= 0) ? max_vtx : geom_vtx_cap;
        if (!can_emit(6, cap)) return;
        if (!std::isfinite(x0) || !std::isfinite(y0) ||
            !std::isfinite(x1) || !std::isfinite(y1) ||
            !std::isfinite(x2) || !std::isfinite(y2)) {
            return;
        }
        const double tx0 = std::min({x0, x1, x2});
        const double tx1 = std::max({x0, x1, x2});
        const double ty0 = std::min({y0, y1, y2});
        const double ty1 = std::max({y0, y1, y2});
        if (tx1 < clip_xmin || tx0 > clip_xmax || ty1 < clip_ymin || ty0 > clip_ymax) return;
        if (tx0 >= w_min.x - far_tri_pad_w && tx1 <= w_max.x + far_tri_pad_w &&
            ty0 >= w_min.y - far_tri_pad_w && ty1 <= w_max.y + far_tri_pad_w) {
            dl->AddTriangleFilled(w2s(x0, y0), w2s(x1, y1), w2s(x2, y2), col);
            return;
        }
        clip_scratch_a_.clear();
        clip_scratch_a_.push_back(XY{x0, y0});
        clip_scratch_a_.push_back(XY{x1, y1});
        clip_scratch_a_.push_back(XY{x2, y2});
        clip_polygon_aabb(clip_scratch_a_, clip_scratch_b_, clip_xmin, clip_ymin, clip_xmax, clip_ymax);
        if (clip_scratch_a_.size() < 3) return;
        const ImVec2 s0 = w2s(clip_scratch_a_[0].x, clip_scratch_a_[0].y);
        for (size_t i = 1; i + 1 < clip_scratch_a_.size(); ++i) {
            if (!can_emit(6, cap)) break;
            dl->AddTriangleFilled(s0,
                                  w2s(clip_scratch_a_[i].x, clip_scratch_a_[i].y),
                                  w2s(clip_scratch_a_[i + 1].x, clip_scratch_a_[i + 1].y),
                                  col);
        }
    };
    auto draw_tri_outline_world = [&](double x0, double y0, double x1, double y1, double x2, double y2,
                                      ImU32 col, float thickness, int max_vtx = -1) {
        const int cap = (max_vtx >= 0) ? max_vtx : geom_vtx_cap;
        if (!can_emit(16, cap)) return;
        if (!std::isfinite(x0) || !std::isfinite(y0) ||
            !std::isfinite(x1) || !std::isfinite(y1) ||
            !std::isfinite(x2) || !std::isfinite(y2)) {
            return;
        }
        const double tx0 = std::min({x0, x1, x2});
        const double tx1 = std::max({x0, x1, x2});
        const double ty0 = std::min({y0, y1, y2});
        const double ty1 = std::max({y0, y1, y2});
        if (tx1 < clip_xmin || tx0 > clip_xmax || ty1 < clip_ymin || ty0 > clip_ymax) return;
        if (tx0 >= w_min.x - far_tri_pad_w && tx1 <= w_max.x + far_tri_pad_w &&
            ty0 >= w_min.y - far_tri_pad_w && ty1 <= w_max.y + far_tri_pad_w) {
            dl->AddTriangle(w2s(x0, y0), w2s(x1, y1), w2s(x2, y2), col, thickness);
            return;
        }
        draw_line_world(x0, y0, x1, y1, col, thickness, cap);
        draw_line_world(x1, y1, x2, y2, col, thickness, cap);
        draw_line_world(x2, y2, x0, y0, col, thickness, cap);
    };
    auto draw_world_poly_filled = [&](const std::vector<XY>& wpoly, ImU32 col, int max_vtx = -1) {
        const int cap = (max_vtx >= 0) ? max_vtx : geom_vtx_cap;
        if (wpoly.size() < 3 || !can_emit(6, cap)) return;
        double px0 = std::numeric_limits<double>::max();
        double px1 = std::numeric_limits<double>::lowest();
        double py0 = std::numeric_limits<double>::max();
        double py1 = std::numeric_limits<double>::lowest();
        for (const auto& p : wpoly) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) return;
            px0 = std::min(px0, p.x);
            px1 = std::max(px1, p.x);
            py0 = std::min(py0, p.y);
            py1 = std::max(py1, p.y);
        }
        if (px1 < clip_xmin || px0 > clip_xmax || py1 < clip_ymin || py0 > clip_ymax) return;
        const std::vector<XY>* src = &wpoly;
        if (px0 < w_min.x - far_poly_pad_w || px1 > w_max.x + far_poly_pad_w ||
            py0 < w_min.y - far_poly_pad_w || py1 > w_max.y + far_poly_pad_w) {
            clip_scratch_a_.assign(wpoly.begin(), wpoly.end());
            clip_polygon_aabb(clip_scratch_a_, clip_scratch_b_, clip_xmin, clip_ymin, clip_xmax, clip_ymax);
            if (clip_scratch_a_.size() < 3) return;
            src = &clip_scratch_a_;
        }
        poly_scratch_.clear();
        poly_scratch_.reserve(src->size());
        for (const auto& p : *src) {
            poly_scratch_.push_back(w2s(p.x, p.y));
        }
        draw_polygon_filled(dl, poly_scratch_, ear_scratch_, col, cap);
    };

    // 背景网格与坐标标尺步长（整数索引迭代 + CGCS2000 极端微米缩放 double 分辨率下限保护）
    double gstep = nice_step(95.0 / scale);
    const double span_x = w_max.x - w_min.x;
    const double span_y = w_max.y - w_min.y;
    const double max_span = std::max(span_x, span_y);
    if (std::isfinite(max_span) && max_span > 0.0 && max_span / gstep > 200.0) {
        gstep = nice_step(max_span / 80.0);
    }
    const double coord_mag = std::max(std::abs(center_x_), std::abs(center_y_));
    const double min_rep_step = std::max(1e-9, coord_mag * 1e-13);
    if (std::isfinite(min_rep_step) && gstep < min_rep_step) {
        gstep = nice_step(min_rep_step);
    }
    const bool grid_valid = std::isfinite(w_min.x) && std::isfinite(w_max.x) &&
                            std::isfinite(w_min.y) && std::isfinite(w_max.y) &&
                            std::isfinite(gstep) && gstep > 0.0;
    int64_t ix0 = 0, ix1 = -1, iy0 = 0, iy1 = -1;
    if (grid_valid) {
        const double fx0 = std::floor(w_min.x / gstep);
        const double fx1 = std::ceil(w_max.x / gstep);
        const double fy0 = std::floor(w_min.y / gstep);
        const double fy1 = std::ceil(w_max.y / gstep);
        if (std::abs(fx0) < 4e15 && std::abs(fx1) < 4e15 && (fx1 - fx0) <= 256.0) {
            ix0 = static_cast<int64_t>(fx0);
            ix1 = static_cast<int64_t>(fx1);
        }
        if (std::abs(fy0) < 4e15 && std::abs(fy1) < 4e15 && (fy1 - fy0) <= 256.0) {
            iy0 = static_cast<int64_t>(fy0);
            iy1 = static_cast<int64_t>(fy1);
        }
    }

    for (int64_t ix = ix0; ix <= ix1; ++ix) {
        if (!can_emit(8, geom_vtx_cap)) break;
        const double x = static_cast<double>(ix) * gstep;
        const float sx = safe_screen_float(view_cx + (x - center_x_) * scale, view_origin.x - 10.0f);
        if (sx >= view_origin.x - 1.0f && sx <= view_end.x + 1.0f) {
            dl->AddLine(ImVec2(sx, view_origin.y), ImVec2(sx, view_end.y), grid_col, 1.0f);
        }
    }
    for (int64_t iy = iy0; iy <= iy1; ++iy) {
        if (!can_emit(8, geom_vtx_cap)) break;
        const double y = static_cast<double>(iy) * gstep;
        const float sy = safe_screen_float(view_cy - (y - center_y_) * scale, view_origin.y - 10.0f);
        if (sy >= view_origin.y - 1.0f && sy <= view_end.y + 1.0f) {
            dl->AddLine(ImVec2(view_origin.x, sy), ImVec2(view_end.x, sy), grid_col, 1.0f);
        }
    }

    // 视锥世界坐标 AABB 快速剔除（严格校验有限性，阻断 NaN 穿透）
    auto tri_in_view = [&](const Triangle& t) -> bool {
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) {
            return false;
        }
        const double tx0 = std::min({t.p0.x, t.p1.x, t.p2.x});
        const double tx1 = std::max({t.p0.x, t.p1.x, t.p2.x});
        if (tx1 < clip_xmin || tx0 > clip_xmax) return false;
        const double ty0 = std::min({t.p0.y, t.p1.y, t.p2.y});
        const double ty1 = std::max({t.p0.y, t.p1.y, t.p2.y});
        return ty1 >= clip_ymin && ty0 <= clip_ymax;
    };

    // 下游图层顶点配额预留：确保大场景下各专题图层均衡渲染、永不互相饿死
    const int total_geom_budget = std::max(0, geom_vtx_cap - vtx_start);
    const bool has_tris = (result != nullptr && !result->triangles.empty());
    const bool need_tin = has_tris && layers.tin;
    const bool need_contours = (result != nullptr && layers.contours && result->contours.has_value() &&
                                (!result->contours->minor_segments.empty() || !result->contours->major_segments.empty()));
    const bool need_grid = (result != nullptr && layers.grid && result->grid_check.has_value() &&
                            !result->grid_check->cells.empty());
    const bool need_zero = has_tris && layers.zero_contour;
    const bool need_points = layers.points && !project.points.empty();
    const bool need_flood = (has_tris && layers.flood && flood != nullptr &&
                             flood->flooded_area_m2 > 0.0 && std::isfinite(flood->water_level_m));

    const int res_tin = need_tin ? (total_geom_budget * 18 / 100) : 0;
    const int res_contours = need_contours ? (total_geom_budget * 4 / 100) : 0;
    const int res_grid = need_grid ? (total_geom_budget * 2 / 100) : 0;
    const int res_zero = need_zero ? (total_geom_budget * 3 / 100) : 0;
    const int res_points = need_points ? (total_geom_budget * 14 / 100) : 0;
    const int res_flood = need_flood ? (total_geom_budget * 6 / 100) : 0;
    const int res_vectors = total_geom_budget * 6 / 100;

    // 单遍视口三角面片收集：局部放大时仅遍历视口内索引，全景百万面片无缝切入屏幕瓦片 RLE LOD
    size_t visible_tri_count = 0;
    bool vis_tri_complete = false;
    const int cut_fill_cap = std::max(
        dl->VtxBuffer.Size,
        geom_vtx_cap - (res_tin + res_contours + res_grid + res_zero + res_points + res_flood + res_vectors));
    const size_t direct_tri_limit = static_cast<size_t>(std::max(64, (cut_fill_cap - dl->VtxBuffer.Size) / 6));
    const bool need_any_tri_layer = has_tris && (layers.cut_fill || layers.tin || layers.zero_contour || need_flood);
    if (need_any_tri_layer) {
        vis_tri_scratch_.clear();
        const size_t total_tris = result->triangles.size();
        const size_t collect_cap = std::min<size_t>(total_tris, std::max<size_t>(direct_tri_limit, 4096));
        if (vis_tri_scratch_.capacity() < collect_cap) {
            vis_tri_scratch_.reserve(std::min<size_t>(collect_cap, 32768));
        }
        vis_tri_complete = true;
        for (size_t idx = 0; idx < total_tris; ++idx) {
            const auto& tri = result->triangles[idx];
            if (tri.is_boundary || !tri_in_view(tri)) continue;
            ++visible_tri_count;
            if (vis_tri_scratch_.size() < collect_cap) {
                vis_tri_scratch_.push_back(idx);
            } else {
                vis_tri_complete = false;
            }
        }
    }

    // 屏幕瓦片 + 行内同色游程合并 (Horizontal RLE) LOD 渲染器：
    // 将 50 万~百万面片全景压缩为数千个 4 顶点实心矩形，零空洞且杜绝单帧千万顶点爆炸
    auto render_tri_tile_lod = [&](int layer_cap, auto color_for_tri) {
        const float tile_px = vtx_offset_ok ? 4.0f : 6.0f;
        const int cols = std::clamp(static_cast<int>(std::ceil(view_size.x / tile_px)), 1, 512);
        const int rows = std::clamp(static_cast<int>(std::ceil(view_size.y / tile_px)), 1, 512);
        const size_t total_cells = static_cast<size_t>(cols) * static_cast<size_t>(rows);
        tile_grid_scratch_.assign(total_cells, 0u);
        const double inv_tile = 1.0 / static_cast<double>(tile_px);
        const int direct_large_cap = dl->VtxBuffer.Size + std::max(0, (layer_cap - dl->VtxBuffer.Size) / 3);

        for (const auto& tri : result->triangles) {
            if (tri.is_boundary || !tri_in_view(tri)) continue;
            const ImU32 tcol = color_for_tri(tri);
            if (tcol == 0u) continue;
            const double tx0 = std::min({tri.p0.x, tri.p1.x, tri.p2.x});
            const double tx1 = std::max({tri.p0.x, tri.p1.x, tri.p2.x});
            const double ty0 = std::min({tri.p0.y, tri.p1.y, tri.p2.y});
            const double ty1 = std::max({tri.p0.y, tri.p1.y, tri.p2.y});
            const double sx0 = view_cx + (tx0 - center_x_) * scale;
            const double sx1 = view_cx + (tx1 - center_x_) * scale;
            const double sy0 = view_cy - (ty1 - center_y_) * scale;
            const double sy1 = view_cy - (ty0 - center_y_) * scale;
            if (!std::isfinite(sx0) || !std::isfinite(sx1) || !std::isfinite(sy0) || !std::isfinite(sy1)) {
                continue;
            }
            if (std::max(sx1 - sx0, sy1 - sy0) > static_cast<double>(tile_px) * 4.0) {
                if (dl->VtxBuffer.Size + 6 <= direct_large_cap) {
                    draw_tri_filled_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y, tcol, direct_large_cap);
                } else {
                    const double dx_c = ((tri.p0.x - center_x_) + (tri.p1.x - center_x_) + (tri.p2.x - center_x_)) / 3.0;
                    const double dy_c = ((tri.p0.y - center_y_) + (tri.p1.y - center_y_) + (tri.p2.y - center_y_)) / 3.0;
                    const double cx = view_cx + dx_c * scale;
                    const double cy = view_cy - dy_c * scale;
                    if (std::isfinite(cx) && std::isfinite(cy) &&
                        cx >= static_cast<double>(view_origin.x) && cx <= static_cast<double>(view_end.x) &&
                        cy >= static_cast<double>(view_origin.y) && cy <= static_cast<double>(view_end.y)) {
                        const int cc = std::clamp(static_cast<int>(std::floor((cx - static_cast<double>(view_origin.x)) * inv_tile)), 0, cols - 1);
                        const int rr = std::clamp(static_cast<int>(std::floor((cy - static_cast<double>(view_origin.y)) * inv_tile)), 0, rows - 1);
                        tile_grid_scratch_[static_cast<size_t>(rr) * static_cast<size_t>(cols) + static_cast<size_t>(cc)] = tcol;
                    }
                }
                continue;
            }
            const int c0 = std::clamp(static_cast<int>(std::floor((sx0 - static_cast<double>(view_origin.x)) * inv_tile)), 0, cols - 1);
            const int c1 = std::clamp(static_cast<int>(std::floor((sx1 - static_cast<double>(view_origin.x)) * inv_tile)), 0, cols - 1);
            const int r0 = std::clamp(static_cast<int>(std::floor((sy0 - static_cast<double>(view_origin.y)) * inv_tile)), 0, rows - 1);
            const int r1 = std::clamp(static_cast<int>(std::floor((sy1 - static_cast<double>(view_origin.y)) * inv_tile)), 0, rows - 1);
            for (int r = r0; r <= r1; ++r) {
                const size_t row_off = static_cast<size_t>(r) * static_cast<size_t>(cols);
                for (int c = c0; c <= c1; ++c) {
                    tile_grid_scratch_[row_off + static_cast<size_t>(c)] = tcol;
                }
            }
        }
        for (int r = 0; r < rows; ++r) {
            const size_t row_off = static_cast<size_t>(r) * static_cast<size_t>(cols);
            const float y0 = view_origin.y + static_cast<float>(r) * tile_px;
            const float y1 = std::min(view_end.y, y0 + tile_px);
            int c = 0;
            while (c < cols) {
                const ImU32 col = tile_grid_scratch_[row_off + static_cast<size_t>(c)];
                if (col == 0u) {
                    ++c;
                    continue;
                }
                int c_end = c + 1;
                while (c_end < cols && tile_grid_scratch_[row_off + static_cast<size_t>(c_end)] == col) {
                    ++c_end;
                }
                if (!can_emit(4, layer_cap)) return;
                const float x0 = view_origin.x + static_cast<float>(c) * tile_px;
                const float x1 = std::min(view_end.x, view_origin.x + static_cast<float>(c_end) * tile_px);
                dl->AddRectFilled(ImVec2(x0, y0), ImVec2(x1, y1), col);
                c = c_end;
            }
        }
    };

    // 1. 专题底图填色（挖填分区 / 深度热力 / 高程设色 / 坡度分级 / 光伏适建）
    if (has_tris && layers.cut_fill && visible_tri_count > 0) {
        const double z_lo = cached_tri_z_lo_;
        const double max_dz = cached_tri_max_dz_;
        const double z_span = std::max(cached_tri_z_hi_ - z_lo, 1e-3);

        auto shade_tri_color = [&](const Triangle& tri, bool quantize_for_rle) -> ImU32 {
            if (shading_mode == MapShadingMode::CutFill) {
                return (tri.volume >= 0.0) ? cut_fill_col : fill_fill_col;
            }
            if (shading_mode == MapShadingMode::DepthHeatmap) {
                double mean_dz = ((tri.p0.z - tri.p0.design_z) +
                                  (tri.p1.z - tri.p1.design_z) +
                                  (tri.p2.z - tri.p2.design_z)) / 3.0;
                if (quantize_for_rle && std::isfinite(mean_dz)) {
                    const double denom = std::max(max_dz, 0.5);
                    const double q = std::round(std::clamp(mean_dz / denom, -1.0, 1.0) * 16.0) / 16.0;
                    mean_dz = q * denom;
                }
                return depth_heatmap_color(mean_dz, max_dz, dark_mode);
            }
            if (shading_mode == MapShadingMode::ElevationHypso) {
                const double mean_z = tri.p0.z + ((tri.p1.z - tri.p0.z) + (tri.p2.z - tri.p0.z)) / 3.0;
                double t = (mean_z - z_lo) / z_span;
                if (quantize_for_rle && std::isfinite(t)) {
                    t = std::round(std::clamp(t, 0.0, 1.0) * 31.0) / 31.0;
                }
                const ImU32 base_c = elevation_ramp_color(t, dark_mode);
                return (base_c & 0x00FFFFFFU) | (static_cast<ImU32>(dark_mode ? 135 : 155) << 24);
            }
            if (shading_mode == MapShadingMode::SolarSuitability) {
                const double ux = tri.p1.x - tri.p0.x, uy = tri.p1.y - tri.p0.y, uz = tri.p1.z - tri.p0.z;
                const double vx = tri.p2.x - tri.p0.x, vy = tri.p2.y - tri.p0.y, vz = tri.p2.z - tri.p0.z;
                double nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
                if (nz < 0.0) { nx = -nx; ny = -ny; nz = -nz; }
                const double nlen = std::hypot(nx, ny, nz);
                double slope_deg = 0.0;
                double south_align = 1.0;
                if (std::isfinite(nlen) && nlen > 1e-18) {
                    nx /= nlen; ny /= nlen; nz /= nlen;
                    slope_deg = std::acos(std::clamp(nz, -1.0, 1.0)) * 57.2957795;
                    south_align = -ny / std::max(1e-6, std::hypot(nx, ny));
                }
                if (slope_deg <= 10.0 && (slope_deg <= 3.0 || south_align >= -0.35)) {
                    return col32(0x16, 0xA3, 0x4A, dark_mode ? 115 : 135);
                }
                if (slope_deg <= 15.0) {
                    return col32(0x84, 0xCC, 0x16, dark_mode ? 105 : 125);
                }
                if (slope_deg <= 25.0) {
                    return col32(0xEA, 0xB3, 0x08, dark_mode ? 105 : 125);
                }
                return col32(0xEF, 0x44, 0x44, dark_mode ? 95 : 115);
            }
            const double dx1 = tri.p1.x - tri.p0.x, dy1 = tri.p1.y - tri.p0.y, dz1 = tri.p1.z - tri.p0.z;
            const double dx2 = tri.p2.x - tri.p0.x, dy2 = tri.p2.y - tri.p0.y, dz2 = tri.p2.z - tri.p0.z;
            const double denom = dx1 * dy2 - dx2 * dy1;
            double spct = 0.0;
            if (std::isfinite(denom) && std::abs(denom) > 1e-18) {
                const double gx = (dz1 * dy2 - dz2 * dy1) / denom;
                const double gy = (dx1 * dz2 - dx2 * dz1) / denom;
                spct = std::hypot(gx, gy) * 100.0;
            }
            return slope_band_color(spct, dark_mode);
        };

        if (vis_tri_complete && visible_tri_count <= direct_tri_limit) {
            for (size_t idx : vis_tri_scratch_) {
                if (!can_emit(6, cut_fill_cap)) break;
                const auto& tri = result->triangles[idx];
                if (shading_mode == MapShadingMode::CutFill) {
                    if (!tri.cut_polygon.empty() || !tri.fill_polygon.empty()) {
                        const double tx0 = std::min({tri.p0.x, tri.p1.x, tri.p2.x});
                        const double tx1 = std::max({tri.p0.x, tri.p1.x, tri.p2.x});
                        const double ty0 = std::min({tri.p0.y, tri.p1.y, tri.p2.y});
                        const double ty1 = std::max({tri.p0.y, tri.p1.y, tri.p2.y});
                        if (std::max(tx1 - tx0, ty1 - ty0) * scale < 3.5) {
                            draw_tri_filled_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y,
                                                  tri.volume >= 0.0 ? cut_fill_col : fill_fill_col, cut_fill_cap);
                        } else {
                            if (tri.cut_polygon.size() >= 3) {
                                draw_world_poly_filled(tri.cut_polygon, cut_fill_col, cut_fill_cap);
                            }
                            if (tri.fill_polygon.size() >= 3) {
                                draw_world_poly_filled(tri.fill_polygon, fill_fill_col, cut_fill_cap);
                            }
                        }
                    } else {
                        draw_tri_filled_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y,
                                              tri.volume >= 0.0 ? cut_fill_col : fill_fill_col, cut_fill_cap);
                    }
                } else {
                    const ImU32 tcol = shade_tri_color(tri, false);
                    draw_tri_filled_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y, tcol, cut_fill_cap);
                }
            }
        } else {
            tri_lod_active = true;
            render_tri_tile_lod(cut_fill_cap, [&](const Triangle& tri) -> ImU32 {
                return shade_tri_color(tri, true);
            });
        }
    }

    // 1b. 挖空区底色遮罩（预混单遍绘制，减少 50% 耳切与顶点消耗）
    if (layers.holes && !project.holes.empty()) {
        const ImU32 hole_fill_col = blend_over_opaque(col32(0xF0, 0x5A, 0x50, 36), bg_col);
        const int hole_cap = std::max(
            dl->VtxBuffer.Size,
            geom_vtx_cap - (res_tin + res_contours + res_grid + res_zero + res_points + res_flood));
        for (const auto& hole : project.holes) {
            if (hole.size() < 3 || !can_emit(6, hole_cap)) continue;
            draw_world_poly_filled(hole, hole_fill_col, hole_cap);
        }
    }

    // 2. TIN 三角网（亚像素自动剔除 + 预算步进抽稀）
    if (need_tin && visible_tri_count > 0) {
        const int tin_cap = std::max(
            dl->VtxBuffer.Size,
            geom_vtx_cap - (res_contours + res_grid + res_zero + res_points + res_flood + res_vectors));
        const int tin_vtx_avail = std::max(0, tin_cap - dl->VtxBuffer.Size);
        const size_t max_tin_tris = static_cast<size_t>(std::max(1, tin_vtx_avail / 12));
        const double min_wire_px = (visible_tri_count > max_tin_tris) ? 3.0 : 0.0;
        if (vis_tri_complete) {
            const size_t stride = (vis_tri_scratch_.size() > max_tin_tris)
                                      ? ((vis_tri_scratch_.size() + max_tin_tris - 1) / max_tin_tris)
                                      : 1;
            if (stride > 1) tri_lod_active = true;
            for (size_t i = 0; i < vis_tri_scratch_.size(); i += stride) {
                if (!can_emit(16, tin_cap)) break;
                const auto& tri = result->triangles[vis_tri_scratch_[i]];
                if (min_wire_px > 0.0) {
                    const double tw = std::max({tri.p0.x, tri.p1.x, tri.p2.x}) - std::min({tri.p0.x, tri.p1.x, tri.p2.x});
                    const double th = std::max({tri.p0.y, tri.p1.y, tri.p2.y}) - std::min({tri.p0.y, tri.p1.y, tri.p2.y});
                    if (std::max(tw, th) * scale < min_wire_px) continue;
                }
                draw_tri_outline_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y, tin_col, 1.0f, tin_cap);
            }
        } else {
            tri_lod_active = true;
            const size_t stride = std::max<size_t>(1, (visible_tri_count + max_tin_tris - 1) / max_tin_tris);
            size_t vis_seen = 0;
            for (const auto& tri : result->triangles) {
                if (tri.is_boundary || !tri_in_view(tri)) continue;
                if ((vis_seen++ % stride) != 0) continue;
                const double tw = std::max({tri.p0.x, tri.p1.x, tri.p2.x}) - std::min({tri.p0.x, tri.p1.x, tri.p2.x});
                const double th = std::max({tri.p0.y, tri.p1.y, tri.p2.y}) - std::min({tri.p0.y, tri.p1.y, tri.p2.y});
                if (std::max(tw, th) * scale < 3.0) continue;
                if (!can_emit(16, tin_cap)) break;
                draw_tri_outline_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y, tin_col, 1.0f, tin_cap);
            }
        }
    }

    // 3. 等高线 (DGX)：优先保障计曲线并按预算步进抽稀 + 注记上限保护
    if (need_contours) {
        const auto& cs = *result->contours;
        const int cont_cap = std::max(
            dl->VtxBuffer.Size,
            geom_vtx_cap - (res_grid + res_zero + res_points + res_flood + res_vectors));
        const int cont_avail = std::max(0, cont_cap - dl->VtxBuffer.Size);
        const int minor_cap = dl->VtxBuffer.Size + cont_avail / 2;
        const size_t max_minor_segs = static_cast<size_t>(std::max(1, (minor_cap - dl->VtxBuffer.Size) / 8));
        const size_t minor_stride = (cs.minor_segments.size() > max_minor_segs * 2)
                                        ? ((cs.minor_segments.size() + max_minor_segs - 1) / max_minor_segs)
                                        : 1;
        for (size_t i = 0; i < cs.minor_segments.size(); i += minor_stride) {
            if (!can_emit(8, minor_cap)) break;
            const auto& seg = cs.minor_segments[i];
            draw_line_world(seg.first.x, seg.first.y, seg.second.x, seg.second.y, c_minor_col, 1.0f, minor_cap);
        }
        const size_t max_major_segs = static_cast<size_t>(std::max(1, (cont_cap - dl->VtxBuffer.Size) / 8));
        const size_t major_stride = (cs.major_segments.size() > max_major_segs * 2)
                                        ? ((cs.major_segments.size() + max_major_segs - 1) / max_major_segs)
                                        : 1;
        for (size_t i = 0; i < cs.major_segments.size(); i += major_stride) {
            if (!can_emit(8, cont_cap)) break;
            const auto& seg = cs.major_segments[i];
            draw_line_world(seg.first.x, seg.first.y, seg.second.x, seg.second.y, c_major_col, 1.7f, cont_cap);
        }
        // 计曲线中段标高注记（仅视口内绘制 + 数量上限防文字顶点爆炸）
        if (scale > 1.2 && can_emit(64, cont_cap)) {
            int drawn_clbls = 0;
            for (const auto& line : cs.lines) {
                if (drawn_clbls >= 80 || !can_emit(48, cont_cap)) break;
                if (!line.major || line.polyline.size() < 4 || !std::isfinite(line.level)) continue;
                const XY& mid = line.polyline[line.polyline.size() / 2];
                if (!pt_in_view(mid.x, mid.y, 24.0)) continue;
                ImVec2 mp = w2s(mid.x, mid.y);
                char buf[48];
                std::snprintf(buf, sizeof(buf), "%.1f", line.level);
                dl->AddText(ImVec2(mp.x + 2.0f, mp.y - 7.0f), c_major_col, buf);
                ++drawn_clbls;
            }
        }
    }

    // 4. 方格网 (FGW)
    if (need_grid) {
        const auto& grid = *result->grid_check;
        const int grid_cap = std::max(
            dl->VtxBuffer.Size,
            geom_vtx_cap - (res_zero + res_points + res_flood + res_vectors));
        const double cell_px_d = std::isfinite(grid.spacing) ? (grid.spacing * scale) : 0.0;
        const float cell_px = static_cast<float>(std::clamp(cell_px_d, 0.0, 1e6));
        if (cell_px >= 2.5f) {
            const size_t max_cells = static_cast<size_t>(std::max(1, (grid_cap - dl->VtxBuffer.Size) / 16));
            const size_t cell_stride = (grid.cells.size() > max_cells * 2)
                                           ? ((grid.cells.size() + max_cells - 1) / max_cells)
                                           : 1;
            for (size_t i = 0; i < grid.cells.size(); i += cell_stride) {
                if (!can_emit(16, grid_cap)) break;
                const auto& cell = grid.cells[i];
                if (!std::isfinite(cell.x0) || !std::isfinite(cell.x1) ||
                    !std::isfinite(cell.y0) || !std::isfinite(cell.y1)) {
                    continue;
                }
                if (cell.x1 < clip_xmin || cell.x0 > clip_xmax || cell.y1 < clip_ymin || cell.y0 > clip_ymax) {
                    continue;
                }
                const double rx0 = std::max(cell.x0, clip_xmin);
                const double rx1 = std::min(cell.x1, clip_xmax);
                const double ry0 = std::max(cell.y0, clip_ymin);
                const double ry1 = std::min(cell.y1, clip_ymax);
                ImVec2 p0 = w2s(rx0, ry1);
                ImVec2 p1 = w2s(rx1, ry0);
                dl->AddRect(p0, p1, grid_line_col, 0.0f, 0, 1.1f);
                if (cell_px >= 78.0f && grid.cells.size() <= 400 && can_emit(80, grid_cap)) {
                    const double cx = cell.x0 + 0.5 * (cell.x1 - cell.x0);
                    const double cy = cell.y0 + 0.5 * (cell.y1 - cell.y0);
                    if (!pt_in_view(cx, cy, 48.0)) continue;
                    char buf[64];
                    std::snprintf(buf, sizeof(buf), "+%.0f/-%.0f", cell.cut, cell.fill);
                    ImVec2 tsz = ImGui::CalcTextSize(buf);
                    if (tsz.x < cell_px - 6.0f) {
                        ImVec2 cp = w2s(cx, cy);
                        ImVec2 tp(cp.x - tsz.x * 0.5f, cp.y - tsz.y * 0.5f);
                        dl->AddRectFilled(
                            ImVec2(tp.x - 3.0f, tp.y - 1.0f),
                            ImVec2(tp.x + tsz.x + 3.0f, tp.y + tsz.y + 1.0f),
                            dark_mode ? col32(0x0B, 0x0F, 0x16, 175) : col32(0xFF, 0xFF, 0xFF, 195),
                            2.0f);
                        dl->AddText(tp, grid_txt_col, buf);
                    }
                }
            }
            if (cell_px >= 86.0f && grid.corners.size() <= 600) {
                for (const auto& corner : grid.corners) {
                    if (!can_emit(48, grid_cap)) break;
                    if (!corner.valid() || corner.extrapolated) continue;
                    if (!pt_in_view(corner.x, corner.y, 24.0)) continue;
                    ImVec2 cp = w2s(corner.x, corner.y);
                    char buf[48];
                    std::snprintf(buf, sizeof(buf), "%+.2f", corner.height());
                    ImU32 hcol = corner.height() >= 0.0 ? col32(0xFF, 0x9C, 0x94, 220) : col32(0x6E, 0xE7, 0xDC, 220);
                    dl->AddText(ImVec2(cp.x + 3.0f, cp.y - 13.0f), hcol, buf);
                }
            }
        }
    }

    // 5. 零填挖线
    if (need_zero && visible_tri_count > 0) {
        const int zero_cap = std::max(
            dl->VtxBuffer.Size,
            geom_vtx_cap - (res_points + res_flood + res_vectors));
        if (vis_tri_complete) {
            for (size_t idx : vis_tri_scratch_) {
                if (!can_emit(8, zero_cap)) break;
                const auto& tri = result->triangles[idx];
                if (tri.zero_segments.empty()) continue;
                for (const auto& seg : tri.zero_segments) {
                    draw_line_world(seg.first.x, seg.first.y, seg.second.x, seg.second.y, zero_col, 2.2f, zero_cap);
                }
            }
        } else {
            const size_t max_zero = static_cast<size_t>(std::max(1, (zero_cap - dl->VtxBuffer.Size) / 8));
            const size_t stride = std::max<size_t>(1, visible_tri_count / std::max<size_t>(1, max_zero * 4));
            size_t vis_seen = 0;
            for (const auto& tri : result->triangles) {
                if (tri.is_boundary || tri.zero_segments.empty() || !tri_in_view(tri)) continue;
                if ((vis_seen++ % stride) != 0) continue;
                if (!can_emit(8, zero_cap)) break;
                for (const auto& seg : tri.zero_segments) {
                    draw_line_world(seg.first.x, seg.first.y, seg.second.x, seg.second.y, zero_col, 2.2f, zero_cap);
                }
            }
        }
    }

    // 6. 测点散点与高程注记（三档自适应 LOD：稀疏抗锯齿圆 -> 中密度双层框点 -> 10万-50万点屏幕占格抽稀）
    size_t visible_pt_count = 0;
    if (need_points) {
        const int pts_cap = std::max(dl->VtxBuffer.Size, geom_vtx_cap - (res_flood + res_vectors));
        const int pts_budget = std::max(0, pts_cap - dl->VtxBuffer.Size);
        const double zmin = cached_pts_zmin_;
        const double zspan = std::max(cached_pts_zmax_ - zmin, 1e-6);
        const double pt_margin_w = 10.0 / scale;
        const ImU32 pt_outline = dark_mode ? col32(0x0E, 0x12, 0x17) : col32(0xFF, 0xFF, 0xFF);

        // 扁平屏幕栅格抽稀（复用缓冲零堆分配），避免密集测点注记重叠成团
        int label_cols = 0;
        int label_rows = 0;
        int drawn_pt_labels = 0;
        const int max_pt_labels = vtx_offset_ok ? 240 : 80;
        if (layers.point_labels) {
            label_cols = std::clamp(static_cast<int>(std::ceil(view_size.x / 68.0f)) + 2, 1, 256);
            label_rows = std::clamp(static_cast<int>(std::ceil(view_size.y / 22.0f)) + 2, 1, 256);
            label_grid_scratch_.assign(static_cast<size_t>(label_cols) * static_cast<size_t>(label_rows), 0u);
        }

        auto try_draw_pt_label = [&](const ImVec2& sp, double pz) {
            if (!layers.point_labels || !std::isfinite(pz) || drawn_pt_labels >= max_pt_labels) return;
            if (!can_emit(48, pts_cap)) return;
            const int lx = static_cast<int>(std::floor((sp.x - view_origin.x) / 68.0f));
            const int ly = static_cast<int>(std::floor((sp.y - view_origin.y) / 22.0f));
            if (lx >= 0 && lx < label_cols && ly >= 0 && ly < label_rows) {
                uint8_t& cell = label_grid_scratch_[static_cast<size_t>(ly) * static_cast<size_t>(label_cols) +
                                                    static_cast<size_t>(lx)];
                if (cell == 0u) {
                    cell = 1u;
                    char buf[48];
                    std::snprintf(buf, sizeof(buf), "%.2f", pz);
                    dl->AddText(ImVec2(sp.x + 5.0f, sp.y - 7.0f), pt_label_col, buf);
                    ++drawn_pt_labels;
                }
            }
        };

        vis_pt_scratch_.clear();
        const size_t pt_collect_cap = std::min<size_t>(project.points.size(), vtx_offset_ok ? 12000u : 2500u);
        if (vis_pt_scratch_.capacity() < pt_collect_cap) {
            vis_pt_scratch_.reserve(pt_collect_cap);
        }
        bool vis_pt_complete = true;
        for (size_t i = 0; i < project.points.size(); ++i) {
            const auto& p = project.points[i];
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            if (p.x < w_min.x - pt_margin_w || p.x > w_max.x + pt_margin_w ||
                p.y < w_min.y - pt_margin_w || p.y > w_max.y + pt_margin_w) {
                continue;
            }
            ++visible_pt_count;
            if (vis_pt_scratch_.size() < pt_collect_cap) {
                vis_pt_scratch_.push_back(i);
            } else {
                vis_pt_complete = false;
            }
        }

        if (vis_pt_complete && visible_pt_count > 0 &&
            visible_pt_count * 40 <= static_cast<size_t>(pts_budget)) {
            // Tier 1：稀疏视口全精度抗锯齿圆点
            for (size_t idx : vis_pt_scratch_) {
                if (!can_emit(40, pts_cap)) break;
                const auto& p = project.points[idx];
                const ImVec2 sp = w2s(p.x, p.y);
                const double t = std::isfinite(p.z) ? ((p.z - zmin) / zspan) : 0.0;
                const ImU32 pcol = elevation_ramp_color(t, dark_mode);
                dl->AddCircleFilled(sp, 3.2f, pcol, 8);
                dl->AddCircle(sp, 3.4f, pt_outline, 8, 0.8f);
                try_draw_pt_label(sp, p.z);
            }
        } else if (vis_pt_complete && visible_pt_count > 0 &&
                   visible_pt_count * 8 <= static_cast<size_t>(pts_budget)) {
            // Tier 2：中密度双层锐利 CAD 点标（8 顶点/点，1000 点仅占 8k 顶点）
            for (size_t idx : vis_pt_scratch_) {
                if (!can_emit(8, pts_cap)) break;
                const auto& p = project.points[idx];
                const ImVec2 sp = w2s(p.x, p.y);
                const double t = std::isfinite(p.z) ? ((p.z - zmin) / zspan) : 0.0;
                const ImU32 pcol = elevation_ramp_color(t, dark_mode);
                dl->AddRectFilled(ImVec2(sp.x - 2.6f, sp.y - 2.6f), ImVec2(sp.x + 2.6f, sp.y + 2.6f), pt_outline);
                dl->AddRectFilled(ImVec2(sp.x - 1.8f, sp.y - 1.8f), ImVec2(sp.x + 1.8f, sp.y + 1.8f), pcol);
                try_draw_pt_label(sp, p.z);
            }
        } else if (visible_pt_count > 0 && pts_budget >= 64) {
            // Tier 3：10万~50万测点自适应屏幕占格抽稀，数学保证 max_cells * 4 <= pts_budget 且全场均匀无偏
            point_lod_active = true;
            const int max_dots = std::max(64, pts_budget / 4);
            const float area_px = std::max(1.0f, view_size.x * view_size.y);
            const float occ_px = std::max(3.0f, std::ceil(std::sqrt(area_px / static_cast<float>(max_dots))));
            const int occ_cols = std::clamp(static_cast<int>(std::ceil(view_size.x / occ_px)) + 1, 1, 512);
            const int occ_rows = std::clamp(static_cast<int>(std::ceil(view_size.y / occ_px)) + 1, 1, 512);
            pt_occ_scratch_.assign(static_cast<size_t>(occ_cols) * static_cast<size_t>(occ_rows), 0u);
            const float inv_occ = 1.0f / occ_px;

            for (const auto& p : project.points) {
                if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
                if (p.x < w_min.x - pt_margin_w || p.x > w_max.x + pt_margin_w ||
                    p.y < w_min.y - pt_margin_w || p.y > w_max.y + pt_margin_w) {
                    continue;
                }
                const ImVec2 sp = w2s(p.x, p.y);
                const int ox = static_cast<int>(std::floor((sp.x - view_origin.x) * inv_occ));
                const int oy = static_cast<int>(std::floor((sp.y - view_origin.y) * inv_occ));
                if (ox < 0 || ox >= occ_cols || oy < 0 || oy >= occ_rows) continue;
                uint8_t& occ = pt_occ_scratch_[static_cast<size_t>(oy) * static_cast<size_t>(occ_cols) +
                                               static_cast<size_t>(ox)];
                if (occ != 0u) continue;
                if (!can_emit(4, pts_cap)) break;
                occ = 1u;
                const double t = std::isfinite(p.z) ? ((p.z - zmin) / zspan) : 0.0;
                const ImU32 pcol = elevation_ramp_color(t, dark_mode);
                dl->AddRectFilled(ImVec2(sp.x - 1.8f, sp.y - 1.8f), ImVec2(sp.x + 1.8f, sp.y + 1.8f), pcol);
                try_draw_pt_label(sp, p.z);
            }
        }
    }

    // 7. 特征线 (CDT)：大顶点数折线屏幕亚像素抽稀 + 预算守卫
    if (layers.breaklines) {
        const int vec_cap = std::max(dl->VtxBuffer.Size, geom_vtx_cap - res_flood);
        for (const auto& bl : project.breaklines) {
            const size_t bn = bl.points.size();
            if (bn < 2 || !can_emit(8, vec_cap)) continue;
            const bool simplify = (bn > 500);
            XY prev_w{bl.points[0].x, bl.points[0].y};
            for (size_t i = 1; i < bn; ++i) {
                if (!can_emit(8, vec_cap)) break;
                const XY cur_w{bl.points[i].x, bl.points[i].y};
                if (simplify && i + 1 < bn &&
                    std::hypot(cur_w.x - prev_w.x, cur_w.y - prev_w.y) * scale < 1.5) {
                    continue;
                }
                draw_line_world(prev_w.x, prev_w.y, cur_w.x, cur_w.y, bl_col, 2.0f, vec_cap);
                prev_w = cur_w;
            }
            if (bl.closed && bn >= 3) {
                draw_line_world(prev_w.x, prev_w.y, bl.points.front().x, bl.points.front().y, bl_col, 2.0f, vec_cap);
            }
            const size_t marker_stride = (bn > 400) ? ((bn + 399) / 400) : 1;
            for (size_t i = 0; i < bn; i += marker_stride) {
                if (!can_emit(12, vec_cap)) break;
                const auto& pt = bl.points[i];
                if (!pt_in_view(pt.x, pt.y, 8.0)) continue;
                ImVec2 sp = w2s(pt.x, pt.y);
                dl->AddQuadFilled(ImVec2(sp.x, sp.y - 4.0f), ImVec2(sp.x + 4.0f, sp.y),
                                  ImVec2(sp.x, sp.y + 4.0f), ImVec2(sp.x - 4.0f, sp.y), bl_col);
            }
        }
    }

    // 8. 挖空区边线（超大顶点环亚像素抽稀 + 预算守卫）
    if (layers.holes) {
        const int vec_cap = std::max(dl->VtxBuffer.Size, geom_vtx_cap - res_flood);
        for (const auto& hole : project.holes) {
            const size_t hn = hole.size();
            if (hn < 3 || !can_emit(8, vec_cap)) continue;
            const bool simplify = (hn > 500);
            XY prev_w = hole[0];
            for (size_t i = 1; i <= hn; ++i) {
                if (!can_emit(8, vec_cap)) break;
                const XY& cur_w = hole[i % hn];
                if (simplify && i < hn &&
                    std::hypot(cur_w.x - prev_w.x, cur_w.y - prev_w.y) * scale < 1.5) {
                    continue;
                }
                draw_dashed_world(prev_w.x, prev_w.y, cur_w.x, cur_w.y, hole_col, 1.8f, 7.0f, 5.0f, vec_cap);
                prev_w = cur_w;
            }
        }
    }

    // 9. 计算边界 (JZX) + CAD 方形夹点
    if (layers.boundary && !project.boundary.empty()) {
        const int vec_cap = std::max(dl->VtxBuffer.Size, geom_vtx_cap - res_flood);
        const size_t bn = project.boundary.size();
        const bool simplify = (bn > 500);
        XY prev_w = project.boundary[0];
        for (size_t i = 1; i < bn; ++i) {
            if (!can_emit(8, vec_cap)) break;
            const XY& cur_w = project.boundary[i];
            if (simplify && i + 1 < bn &&
                std::hypot(cur_w.x - prev_w.x, cur_w.y - prev_w.y) * scale < 1.5) {
                continue;
            }
            draw_line_world(prev_w.x, prev_w.y, cur_w.x, cur_w.y, bnd_col, 2.2f, vec_cap);
            prev_w = cur_w;
        }
        if (bn >= 3) {
            draw_line_world(prev_w.x, prev_w.y, project.boundary.front().x, project.boundary.front().y, bnd_col, 2.2f, vec_cap);
        }
        const size_t grip_stride = (bn > 400) ? ((bn + 399) / 400) : 1;
        for (size_t i = 0; i < bn; i += grip_stride) {
            if (!can_emit(20, vec_cap)) break;
            const auto& p = project.boundary[i];
            if (!pt_in_view(p.x, p.y, 8.0)) continue;
            ImVec2 sp = w2s(p.x, p.y);
            dl->AddRectFilled(ImVec2(sp.x - 3.5f, sp.y - 3.5f), ImVec2(sp.x + 3.5f, sp.y + 3.5f), col32(0xFF, 0xFF, 0xFF));
            dl->AddRect(ImVec2(sp.x - 3.5f, sp.y - 3.5f), ImVec2(sp.x + 3.5f, sp.y + 3.5f), bnd_col, 0.0f, 0, 1.5f);
        }
    }

    // 10a. 平行断面法桩号线
    if (result && layers.sections && result->sections.has_value()) {
        ImU32 sec_col = dark_mode ? col32(0xC0, 0x84, 0xFC, 195) : col32(0x7E, 0x22, 0xCE, 200);
        ImU32 badge_bg = dark_mode ? col32(0x0E, 0x13, 0x1C, 215) : col32(0xFF, 0xFF, 0xFF, 225);
        for (const auto& st : result->sections->stations) {
            if (!can_emit(16, geom_vtx_cap)) break;
            draw_dashed_world(st.start.x, st.start.y, st.end.x, st.end.y, sec_col, 1.3f, 6.0f, 4.0f, geom_vtx_cap);
            if (!pt_in_view(st.start.x, st.start.y, 64.0) || !can_emit(64, geom_vtx_cap)) continue;
            ImVec2 sa = w2s(st.start.x, st.start.y);
            ImVec2 tsz = ImGui::CalcTextSize(st.name.c_str());
            ImVec2 tp(sa.x - tsz.x * 0.5f, sa.y + 6.0f);
            dl->AddRectFilled(ImVec2(tp.x - 3.0f, tp.y - 1.0f), ImVec2(tp.x + tsz.x + 3.0f, tp.y + tsz.y + 1.0f), badge_bg, 2.0f);
            dl->AddText(tp, sec_col, st.name.c_str());
        }
    }

    // 10b. 场地放坡坡脚/坡顶线与 CASS 示坡线
    if (layers.slope && slope && slope->daylight_ring.size() >= 3) {
        ImU32 sl_col = dark_mode ? col32(0x4A, 0xDE, 0x80, 225) : col32(0x15, 0x80, 0x3D, 230);
        const size_t nring = slope->daylight_ring.size();
        for (size_t i = 0; i < nring; ++i) {
            if (!can_emit(8, geom_vtx_cap)) break;
            const auto& a_w = slope->daylight_ring[i];
            const auto& b_w = slope->daylight_ring[(i + 1) % nring];
            draw_line_world(a_w.x, a_w.y, b_w.x, b_w.y, sl_col, 2.0f, geom_vtx_cap);
        }
        const size_t tick_stride = (slope->slope_ticks.size() > 1000) ? ((slope->slope_ticks.size() + 999) / 1000) : 1;
        for (size_t i = 0; i < slope->slope_ticks.size(); i += tick_stride) {
            if (!can_emit(8, geom_vtx_cap)) break;
            const auto& tk = slope->slope_ticks[i];
            draw_line_world(tk.first.x, tk.first.y, tk.second.x, tk.second.y, sl_col, 1.2f, geom_vtx_cap);
        }
    }

    // 10c. 土方调配流向箭头与方量注记
    if (layers.haul && haul && !haul->flows.empty()) {
        ImU32 arr_col = dark_mode ? col32(0xCC, 0xA0, 0x3E, 235) : col32(0xA8, 0x67, 0x11, 235);
        ImU32 tag_bg = dark_mode ? col32(0x16, 0x19, 0x1E, 225) : col32(0xFF, 0xFC, 0xF2, 235);
        const size_t draw_cnt = std::min<size_t>(haul->flows.size(), 16);
        double max_vol = 1.0;
        for (size_t i = 0; i < draw_cnt; ++i) {
            if (std::isfinite(haul->flows[i].volume)) {
                max_vol = std::max(max_vol, haul->flows[i].volume);
            }
        }
        for (size_t i = 0; i < draw_cnt; ++i) {
            if (!can_emit(32, geom_vtx_cap)) break;
            const auto& fl = haul->flows[i];
            XY fallback_path[2] = {fl.from_xy, fl.to_xy};
            const XY* wpts = (fl.path.size() >= 2) ? fl.path.data() : fallback_path;
            const size_t wcnt = (fl.path.size() >= 2) ? fl.path.size() : 2;

            double world_len = 0.0;
            for (size_t k = 0; k + 1 < wcnt; ++k) {
                world_len += std::hypot(wpts[k + 1].x - wpts[k].x, wpts[k + 1].y - wpts[k].y);
            }
            if (!std::isfinite(world_len) || world_len * scale < 12.0) continue;

            const XY& wp0 = wpts[0];
            const XY& wprev = wpts[wcnt - 2];
            const XY& wp1 = wpts[wcnt - 1];
            double wdx = wp1.x - wprev.x;
            double wdy = wp1.y - wprev.y;
            double last_wlen = std::hypot(wdx, wdy);
            if (!std::isfinite(last_wlen) || last_wlen * scale < 1e-3) {
                wdx = wp1.x - wp0.x;
                wdy = wp1.y - wp0.y;
                last_wlen = std::hypot(wdx, wdy);
                if (!std::isfinite(last_wlen) || last_wlen * scale < 1e-3) continue;
            }
            const double vol_ratio = std::isfinite(fl.volume) ? std::clamp(fl.volume / max_vol, 0.0, 1.0) : 0.0;
            const float thick = 1.8f + 2.6f * static_cast<float>(vol_ratio);
            for (size_t k = 0; k + 1 < wcnt; ++k) {
                draw_line_world(wpts[k].x, wpts[k].y, wpts[k + 1].x, wpts[k + 1].y, arr_col, thick, geom_vtx_cap);
                if (k > 0 && pt_in_view(wpts[k].x, wpts[k].y, 8.0) && can_emit(16, geom_vtx_cap)) {
                    dl->AddCircleFilled(w2s(wpts[k].x, wpts[k].y), 2.5f, arr_col, 8);
                }
            }
            if (pt_in_view(wp0.x, wp0.y, 12.0) && can_emit(16, geom_vtx_cap)) {
                dl->AddCircleFilled(w2s(wp0.x, wp0.y), 4.0f, col32(0xF8, 0x71, 0x71, 240), 10);
            }
            if (pt_in_view(wp1.x, wp1.y, 18.0) && can_emit(6, geom_vtx_cap)) {
                // 屏幕坐标系 Y 向下翻转：屏幕单位向量 (ux, uy) = (wdx/len, -wdy/len)
                const float ux = static_cast<float>(wdx / last_wlen);
                const float uy = static_cast<float>(-wdy / last_wlen);
                const ImVec2 tip = w2s(wp1.x, wp1.y);
                const ImVec2 left(tip.x - ux * 11.0f - uy * 5.0f, tip.y - uy * 11.0f + ux * 5.0f);
                const ImVec2 right(tip.x - ux * 11.0f + uy * 5.0f, tip.y - uy * 11.0f - ux * 5.0f);
                dl->AddTriangleFilled(tip, left, right, arr_col);
            }
            if (i < 8 && can_emit(96, geom_vtx_cap)) {
                const XY mid_w = (wcnt >= 3)
                                     ? wpts[wcnt / 2]
                                     : XY{wp0.x + 0.5 * (wp1.x - wp0.x), wp0.y + 0.5 * (wp1.y - wp0.y)};
                if (pt_in_view(mid_w.x, mid_w.y, 80.0)) {
                    char buf[64];
                    std::snprintf(buf, sizeof(buf), "%.0fm³/%.0fm", fl.volume, fl.distance);
                    ImVec2 ts = ImGui::CalcTextSize(buf);
                    ImVec2 mid_pt = w2s(mid_w.x, mid_w.y);
                    ImVec2 mid(mid_pt.x - ts.x * 0.5f, mid_pt.y - ts.y * 0.5f);
                    dl->AddRectFilled(ImVec2(mid.x - 3.0f, mid.y - 1.0f), ImVec2(mid.x + ts.x + 3.0f, mid.y + ts.y + 1.0f), tag_bg, 2.0f);
                    dl->AddRect(ImVec2(mid.x - 3.0f, mid.y - 1.0f), ImVec2(mid.x + ts.x + 3.0f, mid.y + ts.y + 1.0f), arr_col, 2.0f);
                    dl->AddText(mid, arr_col, buf);
                }
            }
        }
    }

    // 10. 剖面线 A——A'
    if (layers.profile && profile_line.has_value()) {
        draw_dashed_world(profile_line->first.x, profile_line->first.y,
                          profile_line->second.x, profile_line->second.y, prof_col, 2.4f, 10.0f, 5.0f, overlay_vtx_cap);
        const std::pair<XY, const char*> end_pts[2] = {
            {profile_line->first, "A"},
            {profile_line->second, "A'"},
        };
        for (const auto& [wpt, lbl] : end_pts) {
            if (!pt_in_view(wpt.x, wpt.y, 40.0) || !can_emit(48, overlay_vtx_cap)) continue;
            ImVec2 pt = w2s(wpt.x, wpt.y);
            dl->AddCircleFilled(pt, 5.0f, prof_col, 12);
            dl->AddRectFilled(ImVec2(pt.x + 6.0f, pt.y - 18.0f), ImVec2(pt.x + 28.0f, pt.y - 2.0f), col32(0x18, 0x1C, 0x22, 230), 2.0f);
            dl->AddRect(ImVec2(pt.x + 6.0f, pt.y - 18.0f), ImVec2(pt.x + 28.0f, pt.y - 2.0f), prof_col, 2.0f);
            dl->AddText(ImVec2(pt.x + 10.0f, pt.y - 17.0f), col32(0xFF, 0xFF, 0xFF), lbl);
        }
    }

    // 10d. 空间异常测点醒目告警叠层（统一汇入 14b Tooltip，消除重叠双 Tooltip 与平移闪窗）
    const PointAnomaly* hover_anom = nullptr;
    if (layers.anomalies && health != nullptr && !health->anomalies.empty()) {
        ImU32 anom_col = col32(0xEF, 0x44, 0x44, 245);
        ImU32 warn_col = col32(0xF5, 0x9E, 0x0B, 240);
        double best_anom_d = 12.0;
        for (const auto& a : health->anomalies) {
            if (!pt_in_view(a.x, a.y, 16.0)) continue;
            ImVec2 sp = w2s(a.x, a.y);
            if (can_emit(64, geom_vtx_cap)) {
                ImU32 col = (a.severity >= 2) ? anom_col : warn_col;
                dl->AddCircle(sp, 9.0f, col, 16, 2.2f);
                dl->AddLine(ImVec2(sp.x - 5.0f, sp.y - 5.0f), ImVec2(sp.x + 5.0f, sp.y + 5.0f), col, 1.8f);
                dl->AddLine(ImVec2(sp.x - 5.0f, sp.y + 5.0f), ImVec2(sp.x + 5.0f, sp.y - 5.0f), col, 1.8f);
                dl->AddText(ImVec2(sp.x + 10.0f, sp.y - 12.0f), col, a.point_id.c_str());
            }
            if (hovered && !panning_ && hover_valid_) {
                const double d = std::hypot(static_cast<double>(mouse.x) - static_cast<double>(sp.x),
                                            static_cast<double>(mouse.y) - static_cast<double>(sp.y));
                if (std::isfinite(d) && d <= best_anom_d) {
                    best_anom_d = d;
                    hover_anom = &a;
                }
            }
        }
    }

    // 10e. 自适应补测推荐靶标叠层（统一汇入 14b Tooltip）
    const SurveyRecommendation* hover_rec = nullptr;
    if (layers.survey_recs && uncertainty != nullptr && !uncertainty->recommendations.empty()) {
        ImU32 rec_col = dark_mode ? col32(0xE8, 0x79, 0xF9, 245) : col32(0x93, 0x33, 0xEA, 245);
        double best_rec_d = 12.0;
        for (const auto& r : uncertainty->recommendations) {
            if (!pt_in_view(r.x, r.y, 16.0)) continue;
            ImVec2 sp = w2s(r.x, r.y);
            if (can_emit(64, geom_vtx_cap)) {
                dl->AddCircle(sp, 8.0f, rec_col, 16, 1.8f);
                dl->AddLine(ImVec2(sp.x - 10.0f, sp.y), ImVec2(sp.x + 10.0f, sp.y), rec_col, 1.4f);
                dl->AddLine(ImVec2(sp.x, sp.y - 10.0f), ImVec2(sp.x, sp.y + 10.0f), rec_col, 1.4f);
                char rtag[24];
                std::snprintf(rtag, sizeof(rtag), "#%d", r.rank);
                dl->AddText(ImVec2(sp.x + 9.0f, sp.y + 4.0f), rec_col, rtag);
            }
            if (hovered && !panning_ && hover_valid_) {
                const double d = std::hypot(static_cast<double>(mouse.x) - static_cast<double>(sp.x),
                                            static_cast<double>(mouse.y) - static_cast<double>(sp.y));
                if (std::isfinite(d) && d <= best_rec_d) {
                    best_rec_d = d;
                    hover_rec = &r;
                }
            }
        }
    }

    // 10f. 台阶分界线及级差标高徽标（复用已缓存测点包围盒，免除 50 万点每帧全量扫描）
    if (layers.stepped && multi_bench != nullptr && multi_bench->bench_count >= 2 && !multi_bench->dividers.empty()) {
        ImU32 step_col = dark_mode ? col32(0xFA, 0xCC, 0x15, 245) : col32(0xD9, 0x77, 0x06, 245);
        ImU32 badge_bg = dark_mode ? col32(0x14, 0x18, 0x1F, 225) : col32(0xFF, 0xFF, 0xFF, 235);
        for (const auto& dv : multi_bench->dividers) {
            draw_dashed_world(dv.start.x, dv.start.y, dv.end.x, dv.end.y, step_col, 2.6f, 12.0f, 6.0f, geom_vtx_cap);
            const double mx = dv.start.x + 0.5 * (dv.end.x - dv.start.x);
            const double my = dv.start.y + 0.5 * (dv.end.y - dv.start.y);
            if (!pt_in_view(mx, my, 80.0) || !can_emit(80, geom_vtx_cap)) continue;
            ImVec2 mid_ab = w2s(mx, my);
            char dbuf[64];
            std::snprintf(dbuf, sizeof(dbuf), "ΔH=%.2fm", dv.step_height);
            ImVec2 tsd = ImGui::CalcTextSize(dbuf);
            dl->AddRectFilled(ImVec2(mid_ab.x - tsd.x * 0.5f - 4.0f, mid_ab.y - 10.0f),
                              ImVec2(mid_ab.x + tsd.x * 0.5f + 4.0f, mid_ab.y + 8.0f), badge_bg, 3.0f);
            dl->AddRect(ImVec2(mid_ab.x - tsd.x * 0.5f - 4.0f, mid_ab.y - 10.0f),
                        ImVec2(mid_ab.x + tsd.x * 0.5f + 4.0f, mid_ab.y + 8.0f), step_col, 3.0f);
            dl->AddText(ImVec2(mid_ab.x - tsd.x * 0.5f, mid_ab.y - 8.0f), step_col, dbuf);
        }
        for (const auto& bz : multi_bench->benches) {
            if (!std::isfinite(bz.s_min) || !std::isfinite(bz.s_max)) continue;
            const double s_mid = bz.s_min + 0.5 * (bz.s_max - bz.s_min);
            const double wx = multi_bench->origin_x + s_mid * multi_bench->dir_x;
            const double wy = multi_bench->origin_y + s_mid * multi_bench->dir_y;
            if (!pt_in_view(wx, wy, 80.0) || !can_emit(80, geom_vtx_cap)) continue;
            ImVec2 sp = w2s(wx, wy);
            char bbuf[64];
            std::snprintf(bbuf, sizeof(bbuf), "台%d H=%.2fm", bz.index, bz.elevation);
            ImVec2 tsb = ImGui::CalcTextSize(bbuf);
            dl->AddRectFilled(ImVec2(sp.x - tsb.x * 0.5f - 4.0f, sp.y - 10.0f),
                              ImVec2(sp.x + tsb.x * 0.5f + 4.0f, sp.y + 8.0f), badge_bg, 3.0f);
            dl->AddRect(ImVec2(sp.x - tsb.x * 0.5f - 4.0f, sp.y - 10.0f),
                        ImVec2(sp.x + tsb.x * 0.5f + 4.0f, sp.y + 8.0f), step_col, 3.0f);
            dl->AddText(ImVec2(sp.x - tsb.x * 0.5f, sp.y - 8.0f), step_col, bbuf);
        }
    } else if (layers.stepped && stepped != nullptr && std::isfinite(stepped->step_height) &&
               stepped->step_height > 1e-3 && std::isfinite(stepped->split_coord) && cached_pts_xy_valid_) {
        const double bx0 = cached_pts_xmin_;
        const double bx1 = cached_pts_xmax_;
        const double by0 = cached_pts_ymin_;
        const double by1 = cached_pts_ymax_;
        if (bx1 >= bx0 && by1 >= by0) {
            XY wa{}, wb{}, wb1{}, wb2{};
            if (stepped->split_axis == 0) {
                wa = XY{stepped->split_coord, by0};
                wb = XY{stepped->split_coord, by1};
                wb1 = XY{bx0 + 0.5 * (stepped->split_coord - bx0), by0 + 0.5 * (by1 - by0)};
                wb2 = XY{stepped->split_coord + 0.5 * (bx1 - stepped->split_coord), by0 + 0.5 * (by1 - by0)};
            } else {
                wa = XY{bx0, stepped->split_coord};
                wb = XY{bx1, stepped->split_coord};
                wb1 = XY{bx0 + 0.5 * (bx1 - bx0), by0 + 0.5 * (stepped->split_coord - by0)};
                wb2 = XY{bx0 + 0.5 * (bx1 - bx0), stepped->split_coord + 0.5 * (by1 - stepped->split_coord)};
            }
            ImU32 step_col = dark_mode ? col32(0xFA, 0xCC, 0x15, 245) : col32(0xD9, 0x77, 0x06, 245);
            ImU32 badge_bg = dark_mode ? col32(0x14, 0x18, 0x1F, 225) : col32(0xFF, 0xFF, 0xFF, 235);
            draw_dashed_world(wa.x, wa.y, wb.x, wb.y, step_col, 2.6f, 12.0f, 6.0f, geom_vtx_cap);

            auto draw_step_badge = [&](const XY& wp, const char* text) {
                if (!pt_in_view(wp.x, wp.y, 90.0) || !can_emit(80, geom_vtx_cap)) return;
                ImVec2 sp = w2s(wp.x, wp.y);
                ImVec2 ts = ImGui::CalcTextSize(text);
                dl->AddRectFilled(ImVec2(sp.x - ts.x * 0.5f - 4.0f, sp.y - 10.0f),
                                  ImVec2(sp.x + ts.x * 0.5f + 4.0f, sp.y + 8.0f), badge_bg, 3.0f);
                dl->AddRect(ImVec2(sp.x - ts.x * 0.5f - 4.0f, sp.y - 10.0f),
                            ImVec2(sp.x + ts.x * 0.5f + 4.0f, sp.y + 8.0f), step_col, 3.0f);
                dl->AddText(ImVec2(sp.x - ts.x * 0.5f, sp.y - 8.0f), step_col, text);
            };
            char tbuf[80];
            std::snprintf(tbuf, sizeof(tbuf), "台阶1 H1=%.2fm", stepped->bench1_elevation);
            draw_step_badge(wb1, tbuf);
            std::snprintf(tbuf, sizeof(tbuf), "台阶2 H2=%.2fm", stepped->bench2_elevation);
            draw_step_badge(wb2, tbuf);
            std::snprintf(tbuf, sizeof(tbuf), "台阶分界 ΔH=%.2fm", stepped->step_height);
            draw_step_badge(XY{wa.x + 0.5 * (wb.x - wa.x), wa.y + 0.5 * (wb.y - wa.y)}, tbuf);
        }
    }

    // 10g. 线性廊道中心线与左右坡脚放坡线 (Corridor)
    if (corridor != nullptr && corridor->stations.size() >= 2) {
        ImU32 cor_center_col = dark_mode ? col32(0xD6, 0x9E, 0x36, 240) : col32(0xB4, 0x62, 0x0F, 240);
        ImU32 cor_day_col = dark_mode ? col32(0x5D, 0xA6, 0x9D, 220) : col32(0x1F, 0x7A, 0x72, 220);
        ImU32 cor_tick_col = dark_mode ? col32(0x5D, 0xA6, 0x9D, 90) : col32(0x1F, 0x7A, 0x72, 90);
        ImU32 badge_bg = dark_mode ? col32(0x16, 0x19, 0x1E, 225) : col32(0xFF, 0xFF, 0xFF, 235);

        const size_t nst = corridor->stations.size();
        const size_t cor_stride = (nst > 2000) ? ((nst + 1999) / 2000) : 1;
        const size_t tick_stride = std::max<size_t>(cor_stride, nst / 12);
        for (size_t i = 0; i + cor_stride < nst; i += cor_stride) {
            if (!can_emit(32, geom_vtx_cap)) break;
            const auto& s0 = corridor->stations[i];
            const auto& s1 = corridor->stations[std::min(i + cor_stride, nst - 1)];
            draw_line_world(s0.left_daylight.x, s0.left_daylight.y, s1.left_daylight.x, s1.left_daylight.y, cor_day_col, 1.7f, geom_vtx_cap);
            draw_line_world(s0.right_daylight.x, s0.right_daylight.y, s1.right_daylight.x, s1.right_daylight.y, cor_day_col, 1.7f, geom_vtx_cap);
            draw_line_world(s0.center.x, s0.center.y, s1.center.x, s1.center.y, cor_center_col, 2.4f, geom_vtx_cap);
            if (i % tick_stride == 0) {
                draw_line_world(s0.left_daylight.x, s0.left_daylight.y, s0.right_daylight.x, s0.right_daylight.y, cor_tick_col, 1.1f, geom_vtx_cap);
            }
        }
        const auto& st_a = corridor->stations.front();
        const auto& st_b = corridor->stations.back();
        for (size_t k = 0; k < 2; ++k) {
            const auto& st_end = (k == 0) ? st_a : st_b;
            if (!pt_in_view(st_end.center.x, st_end.center.y, 64.0) || !can_emit(64, geom_vtx_cap)) continue;
            ImVec2 sp = w2s(st_end.center.x, st_end.center.y);
            const int ch_m = std::isfinite(st_end.chainage)
                                 ? static_cast<int>(std::clamp(std::round(st_end.chainage), -1e8, 1e8))
                                 : 0;
            const int abs_ch = std::abs(ch_m);
            char cbuf[48];
            if (ch_m < 0) {
                std::snprintf(cbuf, sizeof(cbuf), "-K%d+%03d", abs_ch / 1000, abs_ch % 1000);
            } else {
                std::snprintf(cbuf, sizeof(cbuf), "K%d+%03d", abs_ch / 1000, abs_ch % 1000);
            }
            ImVec2 ts = ImGui::CalcTextSize(cbuf);
            dl->AddRectFilled(ImVec2(sp.x - ts.x * 0.5f - 3.0f, sp.y - 22.0f),
                              ImVec2(sp.x + ts.x * 0.5f + 3.0f, sp.y - 6.0f), badge_bg, 2.0f);
            dl->AddRect(ImVec2(sp.x - ts.x * 0.5f - 3.0f, sp.y - 22.0f),
                        ImVec2(sp.x + ts.x * 0.5f + 3.0f, sp.y - 6.0f), cor_center_col, 2.0f);
            dl->AddText(ImVec2(sp.x - ts.x * 0.5f, sp.y - 20.0f), cor_center_col, cbuf);
        }
    }

    // 10h. 多级放坡基坑底环/顶环叠层 (Pit)
    if (pit != nullptr && pit->bottom_ring.size() >= 3) {
        ImU32 pit_bot_col = dark_mode ? col32(0xCF, 0x6E, 0x45, 240) : col32(0xBD, 0x49, 0x24, 240);
        ImU32 pit_top_col = dark_mode ? col32(0xD6, 0x9E, 0x36, 225) : col32(0xC2, 0x6B, 0x16, 225);
        ImU32 badge_bg = dark_mode ? col32(0x16, 0x19, 0x1E, 225) : col32(0xFF, 0xFF, 0xFF, 235);

        const size_t nb = pit->bottom_ring.size();
        double ox = 0.0, oy = 0.0;
        double sum_dx = 0.0, sum_dy = 0.0;
        size_t finite_cnt = 0;
        for (size_t i = 0; i < nb; ++i) {
            const auto& a = pit->bottom_ring[i];
            const auto& b = pit->bottom_ring[(i + 1) % nb];
            if (std::isfinite(a.x) && std::isfinite(a.y)) {
                if (finite_cnt == 0) { ox = a.x; oy = a.y; }
                sum_dx += (a.x - ox);
                sum_dy += (a.y - oy);
                ++finite_cnt;
            }
            draw_line_world(a.x, a.y, b.x, b.y, pit_bot_col, 2.4f, geom_vtx_cap);
        }
        const double cx = (finite_cnt > 0) ? (ox + sum_dx / static_cast<double>(finite_cnt)) : 0.0;
        const double cy = (finite_cnt > 0) ? (oy + sum_dy / static_cast<double>(finite_cnt)) : 0.0;

        if (pit->top_ring.size() >= 3) {
            const size_t nt = pit->top_ring.size();
            for (size_t i = 0; i < nt; ++i) {
                if (!can_emit(16, geom_vtx_cap)) break;
                const auto& a = pit->top_ring[i];
                const auto& b = pit->top_ring[(i + 1) % nt];
                draw_dashed_world(a.x, a.y, b.x, b.y, pit_top_col, 1.8f, 8.0f, 5.0f, geom_vtx_cap);
                if (nt == nb) {
                    draw_line_world(pit->bottom_ring[i].x, pit->bottom_ring[i].y,
                                    a.x, a.y, col32(0xD6, 0x9E, 0x36, 130), 1.1f, geom_vtx_cap);
                }
            }
        }
        if (finite_cnt > 0 && pt_in_view(cx, cy, 100.0) && can_emit(80, geom_vtx_cap)) {
            ImVec2 pc = w2s(cx, cy);
            char pbuf[96];
            std::snprintf(pbuf, sizeof(pbuf), "基坑 V=%.0fm³ (%d级)", pit->excavation_volume, pit->stage_count);
            ImVec2 tsp = ImGui::CalcTextSize(pbuf);
            dl->AddRectFilled(ImVec2(pc.x - tsp.x * 0.5f - 4.0f, pc.y - 10.0f),
                              ImVec2(pc.x + tsp.x * 0.5f + 4.0f, pc.y + 8.0f), badge_bg, 2.0f);
            dl->AddRect(ImVec2(pc.x - tsp.x * 0.5f - 4.0f, pc.y - 10.0f),
                        ImVec2(pc.x + tsp.x * 0.5f + 4.0f, pc.y + 8.0f), pit_bot_col, 2.0f);
            dl->AddText(ImVec2(pc.x - tsp.x * 0.5f, pc.y - 8.0f), pit_bot_col, pbuf);
        }
    }

    // 10i. 地表汇水径流箭矢与低洼积水汇点 (Runoff)：大数量箭矢步进抽稀 + 预算保护
    if (layers.runoff && runoff_res != nullptr) {
        ImU32 flow_col = dark_mode ? col32(0x4E, 0x8E, 0xC2, 220) : col32(0x1E, 0x67, 0x9B, 220);
        ImU32 sink_col = col32(0xD9, 0x4E, 0x4E, 240);
        const size_t max_arrows = static_cast<size_t>(std::max(1, (geom_vtx_cap - dl->VtxBuffer.Size) / 28));
        const size_t arrow_stride = (runoff_res->arrows.size() > max_arrows)
                                        ? ((runoff_res->arrows.size() + max_arrows - 1) / max_arrows)
                                        : 1;
        for (size_t i = 0; i < runoff_res->arrows.size(); i += arrow_stride) {
            if (!can_emit(16, geom_vtx_cap)) break;
            const auto& ar = runoff_res->arrows[i];
            const double wdx = ar.to.x - ar.from.x;
            const double wdy = ar.to.y - ar.from.y;
            const double wlen = std::hypot(wdx, wdy);
            if (!std::isfinite(wlen) || wlen <= 1e-12 || wlen * scale < 6.0) continue;
            double cx0 = 0.0, cy0 = 0.0, cx1 = 0.0, cy1 = 0.0;
            if (!clip_segment_aabb(ar.from.x, ar.from.y, ar.to.x, ar.to.y,
                                   clip_xmin, clip_ymin, clip_xmax, clip_ymax, cx0, cy0, cx1, cy1)) {
                continue;
            }
            dl->AddLine(w2s(cx0, cy0), w2s(cx1, cy1), flow_col, 1.5f);
            if (pt_in_view(ar.to.x, ar.to.y, 10.0) && can_emit(6, geom_vtx_cap)) {
                const ImVec2 b = w2s(ar.to.x, ar.to.y);
                const float ux = static_cast<float>(wdx / wlen);
                const float uy = static_cast<float>(-wdy / wlen);
                dl->AddTriangleFilled(b,
                                      ImVec2(b.x - ux * 6.0f - uy * 3.0f, b.y - uy * 6.0f + ux * 3.0f),
                                      ImVec2(b.x - ux * 6.0f + uy * 3.0f, b.y - uy * 6.0f - ux * 3.0f),
                                      flow_col);
            }
        }
        for (const auto& sk : runoff_res->sinks) {
            if (!pt_in_view(sk.x, sk.y, 48.0) || !can_emit(64, geom_vtx_cap)) continue;
            ImVec2 sp = w2s(sk.x, sk.y);
            dl->AddCircleFilled(sp, 5.0f, col32(0xD9, 0x4E, 0x4E, 90), 12);
            dl->AddCircle(sp, 7.5f, sink_col, 14, 1.8f);
            char sb[48];
            std::snprintf(sb, sizeof(sb), "汇水坑 -%.2fm", sk.depression_depth);
            dl->AddText(ImVec2(sp.x + 9.0f, sp.y - 7.0f), sink_col, sb);
        }
    }

    // 10i2. 市政管沟开挖中心线、放坡边线与支护高亮 (Pipe Trench)
    if (layers.trench && trench != nullptr && trench->stations.size() >= 2) {
        ImU32 tr_center = col32(0x06, 0xB6, 0xD4, 240);
        ImU32 tr_edge = col32(0x38, 0xBD, 0xF8, 175);
        ImU32 tr_shore = col32(0xF4, 0x3F, 0x5E, 235);
        const auto& sts = trench->stations;
        const size_t tr_stride = (sts.size() > 2000) ? ((sts.size() + 1999) / 2000) : 1;
        for (size_t i = 0; i + tr_stride < sts.size(); i += tr_stride) {
            if (!can_emit(36, geom_vtx_cap)) break;
            const auto& a = sts[i];
            const auto& b = sts[std::min(i + tr_stride, sts.size() - 1)];
            if (!std::isfinite(a.x) || !std::isfinite(a.y) || !std::isfinite(a.top_width_m) ||
                !std::isfinite(b.x) || !std::isfinite(b.y) || !std::isfinite(b.top_width_m)) {
                continue;
            }
            const double dx = b.x - a.x, dy = b.y - a.y;
            const double len = std::hypot(dx, dy);
            if (!std::isfinite(len) || len < 1e-6) continue;
            const double nx = -dy / len, ny = dx / len;
            const double ha = 0.5 * std::max(0.0, a.top_width_m);
            const double hb = 0.5 * std::max(0.0, b.top_width_m);
            const double lax = a.x + nx * ha, lay = a.y + ny * ha;
            const double rax = a.x - nx * ha, ray = a.y - ny * ha;
            const double lbx = b.x + nx * hb, lby = b.y + ny * hb;
            const double rbx = b.x - nx * hb, rby = b.y - ny * hb;
            const double qx0 = std::min({lax, rax, lbx, rbx});
            const double qx1 = std::max({lax, rax, lbx, rbx});
            const double qy0 = std::min({lay, ray, lby, rby});
            const double qy1 = std::max({lay, ray, lby, rby});
            if (qx1 < clip_xmin || qx0 > clip_xmax || qy1 < clip_ymin || qy0 > clip_ymax) continue;
            const bool sh = a.shored || b.shored;
            const ImU32 ec = sh ? tr_shore : tr_edge;
            const ImU32 fill_c = sh ? col32(0xF4, 0x3F, 0x5E, 36) : col32(0x38, 0xBD, 0xF8, 28);
            draw_tri_filled_world(lax, lay, lbx, lby, rbx, rby, fill_c, geom_vtx_cap);
            draw_tri_filled_world(lax, lay, rbx, rby, rax, ray, fill_c, geom_vtx_cap);
            draw_line_world(lax, lay, lbx, lby, ec, sh ? 2.2f : 1.3f, geom_vtx_cap);
            draw_line_world(rax, ray, rbx, rby, ec, sh ? 2.2f : 1.3f, geom_vtx_cap);
            draw_line_world(a.x, a.y, b.x, b.y, tr_center, 2.0f, geom_vtx_cap);
        }
    }

    // 10i3. 料堆/渣土堆体坡脚多边形与峰值注记 (Stockpile)
    if (layers.stockpile && stockpile != nullptr && stockpile->toe_ring.size() >= 3) {
        ImU32 sp_col = col32(0xEA, 0xB3, 0x08, 235);
        const size_t ntoe = stockpile->toe_ring.size();
        double ox = 0.0, oy = 0.0;
        double sum_dx = 0.0, sum_dy = 0.0;
        size_t finite_cnt = 0;
        for (const auto& p : stockpile->toe_ring) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            if (finite_cnt == 0) { ox = p.x; oy = p.y; }
            sum_dx += (p.x - ox);
            sum_dy += (p.y - oy);
            ++finite_cnt;
        }
        const double cx = (finite_cnt > 0) ? (ox + sum_dx / static_cast<double>(finite_cnt)) : 0.0;
        const double cy = (finite_cnt > 0) ? (oy + sum_dy / static_cast<double>(finite_cnt)) : 0.0;
        draw_world_poly_filled(stockpile->toe_ring, col32(0xEA, 0xB3, 0x08, 24), geom_vtx_cap);
        for (size_t i = 0; i < ntoe; ++i) {
            if (!can_emit(8, geom_vtx_cap)) break;
            const auto& pa = stockpile->toe_ring[i];
            const auto& pb = stockpile->toe_ring[(i + 1) % ntoe];
            draw_dashed_world(pa.x, pa.y, pb.x, pb.y, sp_col, 1.8f, 6.0f, 3.0f, geom_vtx_cap);
        }
        if (finite_cnt > 0 && pt_in_view(cx, cy, 120.0) && can_emit(80, geom_vtx_cap)) {
            ImVec2 cp = w2s(cx, cy);
            char lbl[128];
            std::snprintf(lbl, sizeof(lbl), "料堆 %.1f m³ / Hmax %.2f m", stockpile->volume_above_m3, stockpile->max_height_m);
            dl->AddCircleFilled(cp, 4.0f, sp_col, 10);
            dl->AddText(ImVec2(cp.x + 7.0f, cp.y - 8.0f), sp_col, lbl);
        }
    }

    // 10i4. 360° 通视视域雷达波束 (Viewshed)
    if (layers.viewshed && viewshed != nullptr && !viewshed->rays.empty()) {
        ImU32 vis_col = col32(0x22, 0xC5, 0x5E, 105);
        ImU32 blk_col = col32(0xEF, 0x44, 0x44, 70);
        for (const auto& ray : viewshed->rays) {
            if (!can_emit(16, geom_vtx_cap)) break;
            double frac = 0.0;
            if (std::isfinite(ray.total_dist_m) && std::isfinite(ray.visible_dist_m) && ray.total_dist_m > 1e-6) {
                frac = std::clamp(ray.visible_dist_m / ray.total_dist_m, 0.0, 1.0);
            }
            const XY mid{
                viewshed->observer.x + frac * (ray.end_pt.x - viewshed->observer.x),
                viewshed->observer.y + frac * (ray.end_pt.y - viewshed->observer.y)
            };
            if (frac > 1e-3) draw_line_world(viewshed->observer.x, viewshed->observer.y, mid.x, mid.y, vis_col, 1.3f, geom_vtx_cap);
            if (frac < 0.999) draw_line_world(mid.x, mid.y, ray.end_pt.x, ray.end_pt.y, blk_col, 1.0f, geom_vtx_cap);
        }
        if (pt_in_view(viewshed->observer.x, viewshed->observer.y, 16.0) && can_emit(48, geom_vtx_cap)) {
            ImVec2 obs_s = w2s(viewshed->observer.x, viewshed->observer.y);
            dl->AddCircleFilled(obs_s, 5.5f, col32(0x22, 0xC5, 0x5E, 230), 14);
            dl->AddCircle(obs_s, 8.0f, col32(0xFF, 0xFF, 0xFF, 220), 16, 1.5f);
        }
    }

    // 10i5. 二维洪水淹没水深分级叠层与淹没岸线轮廓（大三角网自动走屏幕瓦片 RLE LOD）
    if (layers.flood && flood != nullptr && flood->flooded_area_m2 > 0.0 && std::isfinite(flood->water_level_m)) {
        if (has_tris && visible_tri_count > 0) {
            const double wl = flood->water_level_m;
            auto flood_color_for = [&](const Triangle& tri) -> ImU32 {
                const double mean_z = tri.p0.z + ((tri.p1.z - tri.p0.z) + (tri.p2.z - tri.p0.z)) / 3.0;
                const double d = wl - mean_z;
                if (!std::isfinite(d) || d <= 0.0) return 0u;
                return (d < 0.5) ? col32(0x38, 0xBD, 0xF8, 85)
                     : (d < 1.5) ? col32(0x02, 0x84, 0xC7, 125)
                     : (d < 3.0) ? col32(0x1D, 0x4E, 0xD8, 155)
                                 : col32(0x31, 0x2E, 0x81, 180);
            };
            const size_t flood_direct_limit = static_cast<size_t>(std::max(64, (geom_vtx_cap - dl->VtxBuffer.Size) / 6));
            if (vis_tri_complete && visible_tri_count <= flood_direct_limit) {
                for (size_t idx : vis_tri_scratch_) {
                    if (!can_emit(6, geom_vtx_cap)) break;
                    const auto& tri = result->triangles[idx];
                    const ImU32 fcol = flood_color_for(tri);
                    if (fcol == 0u) continue;
                    draw_tri_filled_world(tri.p0.x, tri.p0.y, tri.p1.x, tri.p1.y, tri.p2.x, tri.p2.y, fcol, geom_vtx_cap);
                }
            } else {
                tri_lod_active = true;
                render_tri_tile_lod(geom_vtx_cap, flood_color_for);
            }
        }
        ImU32 sh_col = col32(0x67, 0xE8, 0xF9, 235);
        const size_t max_sh = static_cast<size_t>(std::max(1, (geom_vtx_cap - dl->VtxBuffer.Size) / 8));
        const size_t sh_stride = (flood->shoreline_segments.size() > max_sh * 2)
                                     ? ((flood->shoreline_segments.size() + max_sh - 1) / max_sh)
                                     : 1;
        for (size_t i = 0; i < flood->shoreline_segments.size(); i += sh_stride) {
            if (!can_emit(8, geom_vtx_cap)) break;
            const auto& sg = flood->shoreline_segments[i];
            draw_line_world(sg.first.x, sg.first.y, sg.second.x, sg.second.y, sh_col, 1.8f, geom_vtx_cap);
        }
    }

    // 10j. 框选区域局部算量矩形与统计浮窗 (BoxQuery，支持大三角网拖拽实时预览 + 非有限值防护)
    if (box_query_result.has_value() || box_dragging_) {
        ImU32 qcol = dark_mode ? col32(0xD8, 0xA2, 0x36, 245) : col32(0xB4, 0x53, 0x09, 245);
        const bool has_eval = box_query_result.has_value() && (!box_dragging_ || box_eval_valid_);
        const double rx_a = has_eval ? box_query_result->x0 : box_start_world_.x;
        const double rx_b = has_eval ? box_query_result->x1 : box_cur_world_.x;
        const double ry_a = has_eval ? box_query_result->y0 : box_start_world_.y;
        const double ry_b = has_eval ? box_query_result->y1 : box_cur_world_.y;
        if (std::isfinite(rx_a) && std::isfinite(rx_b) && std::isfinite(ry_a) && std::isfinite(ry_b)) {
            const double qx0 = std::min(rx_a, rx_b);
            const double qx1 = std::max(rx_a, rx_b);
            const double qy0 = std::min(ry_a, ry_b);
            const double qy1 = std::max(ry_a, ry_b);
            if (qx1 >= clip_xmin && qx0 <= clip_xmax && qy1 >= clip_ymin && qy0 <= clip_ymax &&
                can_emit(4, overlay_vtx_cap)) {
                const ImVec2 rf0 = w2s(std::max(qx0, clip_xmin), std::min(qy1, clip_ymax));
                const ImVec2 rf1 = w2s(std::min(qx1, clip_xmax), std::max(qy0, clip_ymin));
                dl->AddRectFilled(rf0, rf1, dark_mode ? col32(0xD8, 0xA2, 0x36, 26) : col32(0xB4, 0x53, 0x09, 26));
            }
            draw_dashed_world(qx0, qy1, qx1, qy1, qcol, 1.8f, 7.0f, 4.0f, overlay_vtx_cap);
            draw_dashed_world(qx1, qy1, qx1, qy0, qcol, 1.8f, 7.0f, 4.0f, overlay_vtx_cap);
            draw_dashed_world(qx1, qy0, qx0, qy0, qcol, 1.8f, 7.0f, 4.0f, overlay_vtx_cap);
            draw_dashed_world(qx0, qy0, qx0, qy1, qcol, 1.8f, 7.0f, 4.0f, overlay_vtx_cap);

            if (can_emit(256, overlay_vtx_cap)) {
                const ImVec2 s0 = w2s(std::clamp(qx0, clip_xmin, clip_xmax), std::clamp(qy1, clip_ymin, clip_ymax));
                const ImVec2 s1 = w2s(std::clamp(qx1, clip_xmin, clip_xmax), std::clamp(qy0, clip_ymin, clip_ymax));
                char qbuf[256];
                if (has_eval) {
                    const auto& bq = *box_query_result;
                    std::snprintf(qbuf, sizeof(qbuf),
                                  "框选局域 (%.1fx%.1fm)\n面积:%.1fm² (%d面)\n挖:%.1fm³ | 填:%.1fm³ | 净:%+.1fm³\nZ均值:%.2fm (挖深%.2f/填高%.2f)",
                                  std::abs(qx1 - qx0), std::abs(qy1 - qy0),
                                  bq.area, bq.tri_count, bq.cut_volume, bq.fill_volume, bq.net_volume,
                                  bq.avg_nat_z, bq.max_cut_depth, bq.max_fill_depth);
                } else {
                    std::snprintf(qbuf, sizeof(qbuf),
                                  "框选预览 (%.1fx%.1fm)\n松开左键计算局域方量 | 右键/ESC 取消",
                                  std::abs(qx1 - qx0), std::abs(qy1 - qy0));
                }
                ImVec2 tsz = ImGui::CalcTextSize(qbuf);
                ImVec2 bx0(s1.x + 10.0f, s0.y);
                if (bx0.x + tsz.x + 18.0f > view_end.x) bx0.x = std::max(view_origin.x + 8.0f, s0.x);
                if (bx0.y + tsz.y + 12.0f > view_end.y) bx0.y = std::max(view_origin.y + 8.0f, view_end.y - tsz.y - 16.0f);
                ImVec2 bx1(bx0.x + tsz.x + 14.0f, bx0.y + tsz.y + 10.0f);
                dl->AddRectFilled(bx0, bx1, dark_mode ? col32(0x18, 0x1B, 0x20, 238) : col32(0xFF, 0xFF, 0xFF, 240), 2.0f);
                dl->AddRect(bx0, bx1, qcol, 2.0f, 0, 1.3f);
                dl->AddText(ImVec2(bx0.x + 7.0f, bx0.y + 5.0f),
                            dark_mode ? col32(0xE4, 0xE7, 0xEC) : col32(0x1E, 0x29, 0x3B), qbuf);
            }
        }
    }

    // 10k. 点查高程标注图钉 (QueryPoint)
    for (const auto& pin : query_pins) {
        if (!pt_in_view(pin.pos.x, pin.pos.y, 160.0) || !can_emit(128, overlay_vtx_cap)) continue;
        ImVec2 sp = w2s(pin.pos.x, pin.pos.y);
        ImU32 pcol = dark_mode ? col32(0x63, 0xA4, 0xD8, 245) : col32(0x1E, 0x56, 0x8C, 245);
        dl->AddCircleFilled(sp, 4.0f, pcol, 10);
        dl->AddCircle(sp, 7.0f, pcol, 12, 1.5f);
        char pbuf[128];
        double dz = pin.nat_z - pin.des_z;
        std::snprintf(pbuf, sizeof(pbuf), "Z=%.2f / H=%.2f (%+.2f)", pin.nat_z, pin.des_z, dz);
        ImVec2 ts = ImGui::CalcTextSize(pbuf);
        ImVec2 bx0(sp.x + 10.0f, sp.y - ts.y * 0.5f - 3.0f);
        ImVec2 bx1(bx0.x + ts.x + 10.0f, bx0.y + ts.y + 6.0f);
        dl->AddRectFilled(bx0, bx1, dark_mode ? col32(0x18, 0x1B, 0x20, 230) : col32(0xFF, 0xFF, 0xFF, 235), 2.0f);
        dl->AddRect(bx0, bx1, pcol, 2.0f);
        dl->AddText(ImVec2(bx0.x + 5.0f, bx0.y + 3.0f),
                    dark_mode ? col32(0xE4, 0xE7, 0xEC) : col32(0x0F, 0x17, 0x2A), pbuf);
    }

    // 11b. 交互式 CAD 测距 / 测面积叠层（带区域方量缓存，百万三角面悬停零卡顿）
    if (!measure_pts_.empty() && (tool == CadToolMode::MeasureDist || tool == CadToolMode::MeasureArea)) {
        ImU32 mcol = dark_mode ? col32(0xFA, 0xCC, 0x15, 245) : col32(0xB4, 0x53, 0x09, 245);
        measure_scratch_.assign(measure_pts_.begin(), measure_pts_.end());
        if (hover_valid_ && std::isfinite(hover_world_.x) && std::isfinite(hover_world_.y)) {
            measure_scratch_.push_back(hover_world_);
        }
        const auto& pts = measure_scratch_;

        if (tool == CadToolMode::MeasureArea && pts.size() >= 3) {
            draw_world_poly_filled(pts, dark_mode ? col32(0xFA, 0xCC, 0x15, 42) : col32(0xD9, 0x77, 0x06, 42), overlay_vtx_cap);
        }

        double total_len = 0.0;
        for (size_t i = 0; i + 1 < pts.size(); ++i) {
            draw_dashed_world(pts[i].x, pts[i].y, pts[i + 1].x, pts[i + 1].y, mcol, 2.0f, 6.0f, 4.0f, overlay_vtx_cap);
            total_len += std::hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
        }
        if (tool == CadToolMode::MeasureArea && pts.size() >= 3) {
            draw_dashed_world(pts.back().x, pts.back().y, pts.front().x, pts.front().y, mcol, 1.8f, 6.0f, 4.0f, overlay_vtx_cap);
            total_len += std::hypot(pts.front().x - pts.back().x, pts.front().y - pts.back().y);
        }
        for (const auto& q : measure_pts_) {
            if (!pt_in_view(q.x, q.y, 10.0) || !can_emit(16, overlay_vtx_cap)) continue;
            dl->AddCircleFilled(w2s(q.x, q.y), 4.0f, mcol, 10);
        }

        auto sample_z_quick = [&](const XY& q, double& out_z) -> bool {
            if (!result || !std::isfinite(q.x) || !std::isfinite(q.y)) return false;
            if (!tri_index_.empty()) {
                if (auto hit = tri_index_.locate(q.x, q.y)) {
                    if (std::isfinite(hit->nat_z)) {
                        out_z = hit->nat_z;
                        return true;
                    }
                }
                return false;
            }
            for (const auto& t : result->triangles) {
                if (t.is_boundary) continue;
                if (point_in_tri_xy(q.x, q.y, t)) {
                    const double det = (t.p1.y - t.p2.y) * (t.p0.x - t.p2.x) + (t.p2.x - t.p1.x) * (t.p0.y - t.p2.y);
                    if (std::isfinite(det) && std::abs(det) > 1e-12) {
                        const double l0 = ((t.p1.y - t.p2.y) * (q.x - t.p2.x) + (t.p2.x - t.p1.x) * (q.y - t.p2.y)) / det;
                        const double l1 = ((t.p2.y - t.p0.y) * (q.x - t.p2.x) + (t.p0.x - t.p2.x) * (q.y - t.p2.y)) / det;
                        const double l2 = 1.0 - l0 - l1;
                        const double z = l0 * t.p0.z + l1 * t.p1.z + l2 * t.p2.z;
                        if (std::isfinite(z)) {
                            out_z = z;
                            return true;
                        }
                    }
                }
            }
            return false;
        };

        char mbuf[224]{};
        if (tool == CadToolMode::MeasureDist && pts.size() >= 2) {
            double za = 0.0, zb = 0.0;
            bool ok_a = sample_z_quick(pts.front(), za);
            bool ok_b = sample_z_quick(pts.back(), zb);
            double seg = std::hypot(pts.back().x - pts[pts.size() - 2].x, pts.back().y - pts[pts.size() - 2].y);
            if (ok_a && ok_b && std::isfinite(total_len) && total_len > 1e-6) {
                double dz = zb - za;
                double slope_pct = dz / total_len * 100.0;
                std::snprintf(mbuf, sizeof(mbuf), "总长 %.2f m (末段 %.2f m) | ΔZ=%+.2f m | 坡度 %+.2f%%",
                              total_len, seg, dz, slope_pct);
            } else {
                std::snprintf(mbuf, sizeof(mbuf), "水平总长 %.2f m (末段 %.2f m)", total_len, seg);
            }
        } else if (tool == CadToolMode::MeasureArea && pts.size() >= 3) {
            const double area = std::abs(signed_area_shifted(pts));
            double local_cut = 0.0, local_fill = 0.0;
            if (result && !result->triangles.empty()) {
                // 超大三角网（>10万面）仅对已落点多边形重算方量并缓存，防止鼠标每移 1 像素触发百万面点内检测
                const std::vector<XY>& vol_poly =
                    (result->triangles.size() > 100000 && measure_pts_.size() >= 3) ? measure_pts_ : pts;
                const uint64_t poly_sig = compute_poly_signature(vol_poly);
                if (indexed_tri_sig_ == cached_measure_tri_sig_ && poly_sig == cached_measure_poly_sig_) {
                    local_cut = cached_measure_cut_;
                    local_fill = cached_measure_fill_;
                } else {
                    double m_xmin = std::numeric_limits<double>::max();
                    double m_xmax = std::numeric_limits<double>::lowest();
                    double m_ymin = std::numeric_limits<double>::max();
                    double m_ymax = std::numeric_limits<double>::lowest();
                    for (const auto& mp : vol_poly) {
                        if (!std::isfinite(mp.x) || !std::isfinite(mp.y)) continue;
                        m_xmin = std::min(m_xmin, mp.x);
                        m_xmax = std::max(m_xmax, mp.x);
                        m_ymin = std::min(m_ymin, mp.y);
                        m_ymax = std::max(m_ymax, mp.y);
                    }
                    if (m_xmax >= m_xmin && m_ymax >= m_ymin) {
                        for (const auto& t : result->triangles) {
                            if (t.is_boundary) continue;
                            const XY tc{
                                t.p0.x + ((t.p1.x - t.p0.x) + (t.p2.x - t.p0.x)) / 3.0,
                                t.p0.y + ((t.p1.y - t.p0.y) + (t.p2.y - t.p0.y)) / 3.0
                            };
                            if (!std::isfinite(tc.x) || !std::isfinite(tc.y)) continue;
                            if (tc.x < m_xmin || tc.x > m_xmax || tc.y < m_ymin || tc.y > m_ymax) continue;
                            if (point_in_ring(tc, vol_poly)) {
                                if (std::isfinite(t.cut_volume)) local_cut += t.cut_volume;
                                if (std::isfinite(t.fill_volume)) local_fill += t.fill_volume;
                            }
                        }
                    }
                    cached_measure_tri_sig_ = indexed_tri_sig_;
                    cached_measure_poly_sig_ = poly_sig;
                    cached_measure_cut_ = local_cut;
                    cached_measure_fill_ = local_fill;
                }
            }
            std::snprintf(mbuf, sizeof(mbuf), "面积 %.1f m² (%.2f 亩) | 周长 %.1f m | 圈内挖 %.0f / 填 %.0f m³",
                          area, area / 666.6667, total_len, local_cut, local_fill);
        }
        if (mbuf[0] != '\0' && pt_in_view(pts.back().x, pts.back().y, 180.0) && can_emit(192, overlay_vtx_cap)) {
            ImVec2 anchor = w2s(pts.back().x, pts.back().y);
            ImVec2 tsz = ImGui::CalcTextSize(mbuf);
            ImVec2 bx0(anchor.x + 12.0f, anchor.y - 26.0f);
            ImVec2 bx1(bx0.x + tsz.x + 12.0f, bx0.y + tsz.y + 8.0f);
            dl->AddRectFilled(bx0, bx1, col32(0x14, 0x18, 0x1F, 235), 3.0f);
            dl->AddRect(bx0, bx1, mcol, 3.0f, 0, 1.4f);
            dl->AddText(ImVec2(bx0.x + 6.0f, bx0.y + 4.0f), col32(0xFF, 0xFF, 0xFF), mbuf);
        }
    }

    // 11. 交互绘制草稿与橡皮筋预览（支持顶点拖拽夹点高亮与首点点击闭合环）
    if (!draft_.empty()) {
        ImU32 dcol = (tool == CadToolMode::DrawHole) ? hole_col : (tool == CadToolMode::DrawBreakline ? bl_col : bnd_col);
        for (size_t i = 0; i + 1 < draft_.size(); ++i) {
            draw_line_world(draft_[i].x, draft_[i].y, draft_[i + 1].x, draft_[i + 1].y, dcol, 2.0f, overlay_vtx_cap);
        }
        if (hover_valid_ && dragging_draft_idx_ < 0) {
            draw_dashed_world(draft_.back().x, draft_.back().y, hover_world_.x, hover_world_.y,
                              col32(0xF5, 0xB8, 0x2E, 230), 1.5f, 7.0f, 5.0f, overlay_vtx_cap);
            if (draft_.size() >= 2 && tool != CadToolMode::DrawBreakline) {
                draw_dashed_world(hover_world_.x, hover_world_.y, draft_.front().x, draft_.front().y,
                                  col32(0x38, 0xBD, 0xF8, 120), 1.0f, 7.0f, 5.0f, overlay_vtx_cap);
            }
        }
        for (size_t i = 0; i < draft_.size(); ++i) {
            const auto& dp = draft_[i];
            if (!pt_in_view(dp.x, dp.y, 12.0) || !can_emit(48, overlay_vtx_cap)) continue;
            ImVec2 sp = w2s(dp.x, dp.y);
            const bool is_dragging_this = (static_cast<int>(i) == dragging_draft_idx_);
            const bool is_hovered_this = (static_cast<int>(i) == hovered_draft_idx);
            const bool is_close_target = (i == 0 && is_hovered_this && dragging_draft_idx_ < 0 &&
                                          draft_.size() >= 3 && tool != CadToolMode::DrawBreakline);
            const float half = (is_dragging_this || is_hovered_this) ? 4.8f : 3.5f;
            const ImU32 fill_c = is_dragging_this ? col32(0xFA, 0xCC, 0x15, 255) : col32(0xFF, 0xFF, 0xFF);
            const ImU32 edge_c = is_close_target ? col32(0x22, 0xC5, 0x5E, 255)
                               : (is_dragging_this || is_hovered_this) ? col32(0xF5, 0x9E, 0x0B, 255)
                                                                       : dcol;
            dl->AddRectFilled(ImVec2(sp.x - half, sp.y - half), ImVec2(sp.x + half, sp.y + half), fill_c);
            dl->AddRect(ImVec2(sp.x - half, sp.y - half), ImVec2(sp.x + half, sp.y + half), edge_c, 0.0f, 0, 1.8f);
            if (is_close_target) {
                dl->AddCircle(sp, 9.0f, col32(0x22, 0xC5, 0x5E, 245), 16, 2.0f);
            }
        }
    }
    if (tool == CadToolMode::PickProfile && profile_first_.has_value() && hover_valid_) {
        draw_dashed_world(profile_first_->x, profile_first_->y, hover_world_.x, hover_world_.y, prof_col, 2.0f, 7.0f, 5.0f, overlay_vtx_cap);
        if (pt_in_view(profile_first_->x, profile_first_->y, 12.0) && can_emit(16, overlay_vtx_cap)) {
            dl->AddCircleFilled(w2s(profile_first_->x, profile_first_->y), 5.0f, prof_col, 12);
        }
    }

    // 12. 选中三角形高亮 + 浮标
    if (result && selected_tri_id >= 0) {
        const Triangle* sel_tri = nullptr;
        const size_t sel_idx = static_cast<size_t>(selected_tri_id);
        if (sel_idx < result->triangles.size() && result->triangles[sel_idx].id == selected_tri_id) {
            sel_tri = &result->triangles[sel_idx];
        } else {
            for (const auto& t : result->triangles) {
                if (t.id == selected_tri_id) {
                    sel_tri = &t;
                    break;
                }
            }
        }
        if (sel_tri != nullptr && !sel_tri->is_boundary) {
            draw_tri_outline_world(sel_tri->p0.x, sel_tri->p0.y, sel_tri->p1.x, sel_tri->p1.y,
                                   sel_tri->p2.x, sel_tri->p2.y, sel_col, 3.0f, overlay_vtx_cap);

            const double cx = sel_tri->p0.x + ((sel_tri->p1.x - sel_tri->p0.x) + (sel_tri->p2.x - sel_tri->p0.x)) / 3.0;
            const double cy = sel_tri->p0.y + ((sel_tri->p1.y - sel_tri->p0.y) + (sel_tri->p2.y - sel_tri->p0.y)) / 3.0;
            if (pt_in_view(cx, cy, 120.0) && can_emit(192, overlay_vtx_cap)) {
                ImVec2 cent = w2s(cx, cy);
                char tip[160];
                std::snprintf(tip, sizeof(tip), "Δ%d  面积:%.1fm²\n挖:%.1f  填:%.1f",
                              sel_tri->id, sel_tri->area, sel_tri->cut_volume, sel_tri->fill_volume);
                ImVec2 tsz = ImGui::CalcTextSize(tip);
                ImVec2 bx0(cent.x - tsz.x * 0.5f - 6.0f, cent.y - tsz.y * 0.5f - 4.0f);
                ImVec2 bx1(cent.x + tsz.x * 0.5f + 6.0f, cent.y + tsz.y * 0.5f + 4.0f);
                dl->AddRectFilled(bx0, bx1, col32(0x14, 0x18, 0x1F, 235), 3.0f);
                dl->AddRect(bx0, bx1, sel_col, 3.0f, 0, 1.4f);
                dl->AddText(ImVec2(bx0.x + 6.0f, bx0.y + 4.0f), col32(0xFF, 0xFF, 0xFF), tip);
            }
        }
    }

    // 13. 全屏 CAD 十字丝光标 + 拾取方框 + OSNAP 绿圆捕捉提示
    if (hover_valid_ && mouse.x >= view_origin.x && mouse.y >= view_origin.y && can_emit(96, hud_vtx_cap)) {
        ImU32 cross_col = dark_mode ? col32(0xCB, 0xD5, 0xE1, 95) : col32(0x1E, 0x29, 0x3B, 95);
        dl->AddLine(ImVec2(view_origin.x, mouse.y), ImVec2(view_end.x, mouse.y), cross_col, 1.0f);
        dl->AddLine(ImVec2(mouse.x, view_origin.y), ImVec2(mouse.x, view_end.y), cross_col, 1.0f);
        if (tool == CadToolMode::Select) {
            dl->AddRect(ImVec2(mouse.x - 5.0f, mouse.y - 5.0f), ImVec2(mouse.x + 5.0f, mouse.y + 5.0f),
                        dark_mode ? col32(0xE6, 0xED, 0xF3, 180) : col32(0x0F, 0x17, 0x2A, 180));
        }
        if (snapped.has_value() && pt_in_view(snapped->x, snapped->y, 24.0) && can_emit(128, hud_vtx_cap)) {
            ImVec2 sp = w2s(snapped->x, snapped->y);
            dl->AddCircle(sp, 8.0f, col32(0x22, 0xC5, 0x5E, 255), 16, 2.0f);
            char sb[96];
            std::snprintf(sb, sizeof(sb), "%s (%.2f)", snapped->id.c_str(), snapped->z);
            dl->AddText(ImVec2(sp.x + 11.0f, sp.y - 8.0f), col32(0x4A, 0xDE, 0x80, 255), sb);
        }
    }

    // 复用单次 O(1) 三角网空间查询结果（供右下角 HUD 与悬停 Tooltip 共享）
    std::optional<TriangleHit> hover_tri_hit;
    if (hover_valid_ && result != nullptr && !tri_index_.empty()) {
        hover_tri_hit = tri_index_.locate(hover_world_.x, hover_world_.y);
    }

    // 14. 毛玻璃风悬浮 HUD 套件（右上角图层/渐变色带图例 · 左上角矢量指北针 · 左下角工程比例尺 · 右下角 CGCS2000 游标遥测胶囊）
    if (can_emit(256, hud_vtx_cap)) {
        struct Leg { const char* name; ImU32 col; bool show; };
        const bool show_base = layers.cut_fill && result != nullptr;
        const char* base_lbl_a = "挖方区";
        const char* base_lbl_b = "填方区";
        ImU32 base_col_a = pal.cut_u32;
        ImU32 base_col_b = pal.fill_u32;
        if (shading_mode == MapShadingMode::DepthHeatmap) {
            base_lbl_a = "深挖热区";
            base_lbl_b = "深填热区";
            base_col_a = pal.cut_u32;
            base_col_b = pal.fill_u32;
        } else if (shading_mode == MapShadingMode::ElevationHypso) {
            base_lbl_a = "高海拔区";
            base_lbl_b = "低海拔区";
            base_col_a = col32(0xE0, 0x78, 0x42);
            base_col_b = col32(0x38, 0x82, 0xE6);
        } else if (shading_mode == MapShadingMode::SlopeGradient) {
            base_lbl_a = "陡坡 >15%";
            base_lbl_b = "缓坡 <8%";
            base_col_a = col32(0xC9, 0x73, 0x3D);
            base_col_b = pal.success_u32;
        } else if (shading_mode == MapShadingMode::SolarSuitability) {
            base_lbl_a = "优建 A/B";
            base_lbl_b = "陡坡 D级";
            base_col_a = pal.success_u32;
            base_col_b = pal.cut_u32;
        }
        Leg items[] = {
            {base_lbl_a, base_col_a, show_base},
            {base_lbl_b, base_col_b, show_base},
            {"零填挖线", zero_col, layers.zero_contour && result != nullptr},
            {"等高线", c_major_col, layers.contours && result != nullptr},
            {"方格网", grid_line_col, layers.grid && result != nullptr && result->grid_check.has_value()},
            {"计算边界", bnd_col, layers.boundary && !project.boundary.empty()},
            {"异常测点", pal.cut_u32, layers.anomalies && health != nullptr && !health->anomalies.empty()},
            {"补测推荐", pal.accent_u32, layers.survey_recs && uncertainty != nullptr && !uncertainty->recommendations.empty()},
            {"台阶分界", pal.warning_u32,
             layers.stepped && ((multi_bench != nullptr && multi_bench->bench_count >= 2) ||
                                (stepped != nullptr && stepped->step_height > 1e-3))},
            {"廊道放坡", pal.warning_u32, corridor != nullptr && corridor->stations.size() >= 2},
            {"多级基坑", col32(0xCF, 0x6E, 0x45), pit != nullptr && pit->bottom_ring.size() >= 3},
            {"汇水径流", pal.fill_u32, layers.runoff && runoff_res != nullptr},
            {"管沟开挖", col32(0x06, 0xB6, 0xD4), layers.trench && trench != nullptr && trench->stations.size() >= 2},
            {"料堆坡脚", pal.warning_u32, layers.stockpile && stockpile != nullptr && stockpile->toe_ring.size() >= 3},
            {"视域雷达", pal.success_u32, layers.viewshed && viewshed != nullptr && !viewshed->rays.empty()},
            {"洪水淹没", pal.fill_u32, layers.flood && flood != nullptr && flood->flooded_area_m2 > 0.0},
        };
        int active_cnt = 0;
        const Leg* active_legs[20];
        for (const auto& it : items) {
            if (it.show && active_cnt < 20) active_legs[active_cnt++] = &it;
        }
        float leg_bottom_y = view_origin.y + 10.0f;
        const bool show_grad_ramp = show_base &&
                                    (shading_mode == MapShadingMode::DepthHeatmap ||
                                     shading_mode == MapShadingMode::ElevationHypso);
        const float ramp_extra_h = show_grad_ramp ? 26.0f : 0.0f;
        if (active_cnt > 0 && view_size.x >= 210.0f && view_size.y >= 110.0f && can_emit(512, hud_vtx_cap)) {
            // 为右下角遥测 HUD（含窄屏上移位）预留安全高度，图层较多或画布偏矮时自动切换双列或折叠汇总
            const float max_leg_h = std::max(44.0f, view_size.y - 88.0f - ramp_extra_h);
            const int max_rows = std::max(1, static_cast<int>((max_leg_h - 12.0f) / 19.0f));
            const int cols = (active_cnt > max_rows && view_size.x >= 320.0f) ? 2 : 1;
            const int max_slots = cols * max_rows;
            const bool truncated = (active_cnt > max_slots);
            const int show_cnt = truncated ? ((max_slots >= 2) ? (max_slots - 1) : 0) : active_cnt;
            const int total_slots = truncated ? (show_cnt + 1) : show_cnt;
            const int rows = std::max(1, (total_slots + cols - 1) / cols);
            const float col_w = 104.0f;
            const float lw = (cols == 2) ? (col_w * 2.0f + 12.0f) : 118.0f;
            const float lh = 14.0f + static_cast<float>(rows) * 19.0f + ramp_extra_h;
            ImVec2 lp0(view_end.x - lw - 10.0f, view_origin.y + 10.0f);
            ImVec2 lp1(view_end.x - 10.0f, view_origin.y + 10.0f + lh);
            leg_bottom_y = lp1.y;
            draw_glass_card(dl, lp0, lp1, dark_mode, 6.0f);
            const ImU32 ltxt = pal.text_primary_u32;
            for (int idx = 0; idx < show_cnt; ++idx) {
                if (!can_emit(64, hud_vtx_cap)) break;
                const int r = idx % rows;
                const int c = idx / rows;
                const float x = lp0.x + 10.0f + static_cast<float>(c) * col_w;
                const float y = lp0.y + 8.0f + static_cast<float>(r) * 19.0f;
                dl->AddRectFilled(ImVec2(x, y + 3.0f), ImVec2(x + 11.0f, y + 13.0f), active_legs[idx]->col, 2.5f);
                dl->AddText(ImVec2(x + 17.0f, y), ltxt, active_legs[idx]->name);
            }
            if (truncated && can_emit(64, hud_vtx_cap)) {
                const int r = show_cnt % rows;
                const int c = show_cnt / rows;
                const float x = lp0.x + 10.0f + static_cast<float>(c) * col_w;
                const float y = lp0.y + 8.0f + static_cast<float>(r) * 19.0f;
                char more_buf[32];
                std::snprintf(more_buf, sizeof(more_buf), "+%d 项图层", active_cnt - show_cnt);
                dl->AddText(ImVec2(x + 4.0f, y), pal.text_secondary_u32, more_buf);
            }
            if (show_grad_ramp && can_emit(192, hud_vtx_cap)) {
                const float rx0 = lp0.x + 10.0f;
                const float rx1 = lp1.x - 10.0f;
                const float ry0 = lp1.y - 24.0f;
                const float ry1 = ry0 + 7.0f;
                const int segs = 16;
                for (int k = 0; k < segs; ++k) {
                    const float t0 = static_cast<float>(k) / static_cast<float>(segs);
                    const float t1 = static_cast<float>(k + 1) / static_cast<float>(segs);
                    const double tm = 0.5 * (static_cast<double>(t0) + static_cast<double>(t1));
                    ImU32 scol = (shading_mode == MapShadingMode::DepthHeatmap)
                                     ? depth_heatmap_color((tm * 2.0 - 1.0) * cached_tri_max_dz_, cached_tri_max_dz_, dark_mode)
                                     : elevation_ramp_color(tm, dark_mode);
                    scol = (scol & 0x00FFFFFFU) | 0xFF000000U;
                    dl->AddRectFilled(ImVec2(rx0 + (rx1 - rx0) * t0, ry0),
                                      ImVec2(rx0 + (rx1 - rx0) * t1 + 0.5f, ry1), scol);
                }
                dl->AddRect(ImVec2(rx0, ry0), ImVec2(rx1, ry1), pal.hud_border_u32, 2.0f);
                char lo_b[32], hi_b[32];
                if (shading_mode == MapShadingMode::DepthHeatmap) {
                    std::snprintf(lo_b, sizeof(lo_b), "-%.1fm", cached_tri_max_dz_);
                    std::snprintf(hi_b, sizeof(hi_b), "+%.1fm", cached_tri_max_dz_);
                } else {
                    std::snprintf(lo_b, sizeof(lo_b), "%.1fm", cached_tri_z_lo_);
                    std::snprintf(hi_b, sizeof(hi_b), "%.1fm", cached_tri_z_hi_);
                }
                dl->AddText(ImVec2(rx0, ry1 + 2.0f), pal.text_secondary_u32, lo_b);
                const float hi_w = ImGui::CalcTextSize(hi_b).x;
                dl->AddText(ImVec2(rx1 - hi_w, ry1 + 2.0f), pal.text_secondary_u32, hi_b);
            }
        }

        // 左下角毛玻璃工程自适应单位比例尺（μm / mm / m / km，覆盖微米级至百公里级缩放）
        const double bar_world = nice_step(85.0 / scale);
        const float bar_px = static_cast<float>(bar_world * scale);
        float scale_bar_right = view_origin.x + 14.0f;
        if (std::isfinite(bar_px) && bar_px >= 28.0f && bar_px <= 220.0f && can_emit(160, hud_vtx_cap)) {
            const float pad_x = 10.0f;
            ImVec2 sb_p0(view_origin.x + 10.0f, view_end.y - 42.0f);
            ImVec2 sb_p1(sb_p0.x + bar_px + pad_x * 2.0f, view_end.y - 10.0f);
            scale_bar_right = sb_p1.x + 10.0f;
            draw_glass_card(dl, sb_p0, sb_p1, dark_mode, 5.0f);
            ImVec2 b0(sb_p0.x + pad_x, sb_p1.y - 11.0f);
            ImVec2 bm(b0.x + bar_px * 0.5f, b0.y);
            ImVec2 b1(b0.x + bar_px, b0.y);
            dl->AddRectFilled(ImVec2(b0.x, b0.y - 2.0f), ImVec2(bm.x, b0.y + 2.5f), pal.accent_u32);
            dl->AddRectFilled(ImVec2(bm.x, b0.y - 2.0f), ImVec2(b1.x, b0.y + 2.5f),
                              dark_mode ? col32(0x64, 0x74, 0x8B, 215) : col32(0x94, 0xA3, 0xB8, 225));
            dl->AddRect(ImVec2(b0.x, b0.y - 2.0f), ImVec2(b1.x, b0.y + 2.5f), pal.text_secondary_u32);
            dl->AddLine(ImVec2(b0.x, b0.y - 5.0f), ImVec2(b0.x, b0.y + 3.0f), pal.text_primary_u32, 1.4f);
            dl->AddLine(ImVec2(b1.x, b1.y - 5.0f), ImVec2(b1.x, b1.y + 3.0f), pal.text_primary_u32, 1.4f);
            char sbuf[48];
            if (bar_world >= 1000.0) {
                std::snprintf(sbuf, sizeof(sbuf), "%.4g km", bar_world * 1e-3);
            } else if (bar_world < 1e-3) {
                std::snprintf(sbuf, sizeof(sbuf), "%.4g µm", bar_world * 1e6);
            } else if (bar_world < 0.01) {
                std::snprintf(sbuf, sizeof(sbuf), "%.4g mm", bar_world * 1e3);
            } else {
                std::snprintf(sbuf, sizeof(sbuf), "%.4g m", bar_world);
            }
            const float sw = ImGui::CalcTextSize(sbuf).x;
            dl->AddText(ImVec2(b0.x, sb_p0.y + 3.0f), pal.text_secondary_u32, "0");
            dl->AddText(ImVec2(std::max(b0.x + 14.0f, b1.x - sw), sb_p0.y + 3.0f), pal.text_primary_u32, sbuf);
        }

        // 左上角毛玻璃精雕 CAD 矢量指北针 (North Arrow)
        if (can_emit(160, hud_vtx_cap)) {
            ImVec2 nc(view_origin.x + 28.0f, view_origin.y + 34.0f);
            dl->AddCircleFilled(nc, 18.0f, pal.hud_bg_u32, 24);
            dl->AddCircle(nc, 18.0f, pal.hud_border_u32, 24, 1.2f);
            dl->AddTriangleFilled(ImVec2(nc.x, nc.y - 12.0f),
                                  ImVec2(nc.x - 5.5f, nc.y + 6.0f),
                                  ImVec2(nc.x, nc.y + 1.5f), pal.accent_u32);
            dl->AddTriangleFilled(ImVec2(nc.x, nc.y - 12.0f),
                                  ImVec2(nc.x, nc.y + 1.5f),
                                  ImVec2(nc.x + 5.5f, nc.y + 6.0f),
                                  dark_mode ? col32(0x64, 0x74, 0x8B, 210) : col32(0x94, 0xA3, 0xB8, 220));
            dl->AddText(ImVec2(nc.x - 4.0f, nc.y - 29.0f), pal.accent_u32, "N");
        }

        // 右下角毛玻璃实时 CGCS2000 游标坐标与高差遥测胶囊（深缩放自适应小数位，窄屏 <= 760px 紧凑避让）
        if (hover_valid_ && can_emit(320, hud_vtx_cap)) {
            char xy_buf[112];
            if (scale >= 10000.0) {
                std::snprintf(xy_buf, sizeof(xy_buf), "X %.5f  Y %.5f", hover_world_.x, hover_world_.y);
            } else if (scale >= 500.0) {
                std::snprintf(xy_buf, sizeof(xy_buf), "X %.4f  Y %.4f", hover_world_.x, hover_world_.y);
            } else if (scale >= 100.0) {
                std::snprintf(xy_buf, sizeof(xy_buf), "X %.3f  Y %.3f", hover_world_.x, hover_world_.y);
            } else {
                std::snprintf(xy_buf, sizeof(xy_buf), "X %.2f  Y %.2f", hover_world_.x, hover_world_.y);
            }
            char z_buf[192] = "";
            ImU32 accent_strip = pal.accent_u32;
            ImU32 dh_col = pal.text_primary_u32;
            if (hover_tri_hit) {
                const double dz = hover_tri_hit->nat_z - hover_tri_hit->des_z;
                accent_strip = (dz >= 0.0) ? pal.cut_u32 : pal.fill_u32;
                dh_col = accent_strip;
                std::snprintf(z_buf, sizeof(z_buf),
                              "Z %.2fm | H %.2fm | %s%.2fm | 坡 %.1f%%",
                              hover_tri_hit->nat_z, hover_tri_hit->des_z,
                              (dz >= 0.0 ? "挖 +" : "填 "), dz, hover_tri_hit->slope_pct);
            }
            const bool compact_hud = (view_size.x <= 760.0f);
            ImVec2 ts_xy = ImGui::CalcTextSize(xy_buf);
            ImVec2 ts_z = (z_buf[0] != '\0') ? ImGui::CalcTextSize(z_buf) : ImVec2(0.0f, 0.0f);
            float content_w = (z_buf[0] != '\0')
                                  ? (compact_hud ? std::max(ts_xy.x, ts_z.x) : (ts_xy.x + 14.0f + ts_z.x))
                                  : ts_xy.x;
            float content_h = (z_buf[0] != '\0' && compact_hud) ? (ts_xy.y + ts_z.y + 3.0f) : ts_xy.y;
            if (!compact_hud && content_w > view_size.x - 40.0f && z_buf[0] != '\0') {
                content_w = std::max(ts_xy.x, ts_z.x);
                content_h = ts_xy.y + ts_z.y + 3.0f;
            }
            const bool two_line = (z_buf[0] != '\0') && (content_h > ts_xy.y + 1.0f);
            const float box_w = std::min(content_w + 22.0f, std::max(80.0f, view_size.x - 16.0f));
            const float box_h = content_h + 10.0f;
            ImVec2 hp(std::max(view_origin.x + 10.0f, view_end.x - box_w - 10.0f),
                      view_end.y - box_h - 10.0f);
            if (hp.x < scale_bar_right) {
                const float shifted_y = std::max(view_origin.y + 12.0f, hp.y - 38.0f);
                hp.y = std::min(hp.y, std::max(leg_bottom_y + 8.0f, shifted_y));
            }
            const ImVec2 hp1(std::min(hp.x + box_w, view_end.x - 6.0f), hp.y + box_h);
            draw_glass_card(dl, hp, hp1, dark_mode, 6.0f);
            dl->AddRectFilled(ImVec2(hp.x + 1.0f, hp.y + 3.0f),
                              ImVec2(hp.x + 4.0f, hp1.y - 3.0f), accent_strip, 1.5f);
            dl->PushClipRect(ImVec2(hp.x + 7.0f, hp.y + 2.0f), ImVec2(hp1.x - 5.0f, hp1.y - 2.0f), true);
            const float tx = hp.x + 10.0f;
            const float ty = hp.y + 5.0f;
            dl->AddText(ImVec2(tx, ty), pal.text_secondary_u32, xy_buf);
            if (z_buf[0] != '\0') {
                if (two_line) {
                    dl->AddText(ImVec2(tx, ty + ts_xy.y + 3.0f), dh_col, z_buf);
                } else {
                    dl->AddText(ImVec2(tx + ts_xy.x + 6.0f, ty), pal.border_u32, "|");
                    dl->AddText(ImVec2(tx + ts_xy.x + 14.0f, ty), dh_col, z_buf);
                }
            }
            dl->PopClipRect();
        }
    }

    // 14b. 全图元悬停高亮相框 + 统一随鼠标浮动的详细工程 Tooltip（方格网/三角面/测点/异常点/补测靶/调配/廊道/基坑/汇水点）
    if (hovered && hover_valid_ && !panning_) {
        const double hx = hover_world_.x;
        const double hy = hover_world_.y;

        const GridCell* hover_cell = nullptr;
        if (result && layers.grid && result->grid_check.has_value()) {
            for (const auto& cell : result->grid_check->cells) {
                if (!std::isfinite(cell.x0) || !std::isfinite(cell.x1) ||
                    !std::isfinite(cell.y0) || !std::isfinite(cell.y1)) {
                    continue;
                }
                if (hx >= cell.x0 && hx <= cell.x1 && hy >= cell.y0 && hy <= cell.y1) {
                    hover_cell = &cell;
                    break;
                }
            }
            if (hover_cell && can_emit(20, overlay_vtx_cap)) {
                ImVec2 c0 = w2s(std::max(hover_cell->x0, clip_xmin), std::min(hover_cell->y1, clip_ymax));
                ImVec2 c1 = w2s(std::min(hover_cell->x1, clip_xmax), std::max(hover_cell->y0, clip_ymin));
                dl->AddRectFilled(c0, c1, dark_mode ? col32(0x63, 0xA4, 0xD8, 36) : col32(0x1E, 0x67, 0x9B, 34));
                dl->AddRect(c0, c1, col32(0xE6, 0xB8, 0x4C, 245), 0.0f, 0, 2.4f);
            }
        }

        const Triangle* hover_tri = nullptr;
        double tri_nat_z = 0.0, tri_des_z = 0.0, tri_slope_pct = 0.0, tri_aspect = 0.0;
        if (result && hover_tri_hit &&
            hover_tri_hit->tri_index >= 0 &&
            static_cast<size_t>(hover_tri_hit->tri_index) < result->triangles.size()) {
            hover_tri = &result->triangles[static_cast<size_t>(hover_tri_hit->tri_index)];
            tri_nat_z = hover_tri_hit->nat_z;
            tri_des_z = hover_tri_hit->des_z;
            tri_slope_pct = hover_tri_hit->slope_pct;
            tri_aspect = hover_tri_hit->aspect_deg;
            if (hover_tri->id != selected_tri_id) {
                draw_tri_filled_world(hover_tri->p0.x, hover_tri->p0.y,
                                      hover_tri->p1.x, hover_tri->p1.y,
                                      hover_tri->p2.x, hover_tri->p2.y, col32(0xFF, 0xFF, 0xFF, 28), overlay_vtx_cap);
                draw_tri_outline_world(hover_tri->p0.x, hover_tri->p0.y,
                                       hover_tri->p1.x, hover_tri->p1.y,
                                       hover_tri->p2.x, hover_tri->p2.y, col32(0xE4, 0xE7, 0xEC, 230), 2.0f, overlay_vtx_cap);
            }
        }

        const HaulFlow* hover_flow = nullptr;
        if (layers.haul && haul && !haul->flows.empty()) {
            double best_d = 10.0;
            const double mx_s = static_cast<double>(mouse.x);
            const double my_s = static_cast<double>(mouse.y);
            const size_t check_cnt = std::min<size_t>(haul->flows.size(), 16);
            for (size_t i = 0; i < check_cnt; ++i) {
                const auto& fl = haul->flows[i];
                XY fallback_path[2] = {fl.from_xy, fl.to_xy};
                const XY* wpts = (fl.path.size() >= 2) ? fl.path.data() : fallback_path;
                const size_t wcnt = (fl.path.size() >= 2) ? fl.path.size() : 2;
                for (size_t k = 0; k + 1 < wcnt; ++k) {
                    if (!std::isfinite(wpts[k].x) || !std::isfinite(wpts[k].y) ||
                        !std::isfinite(wpts[k + 1].x) || !std::isfinite(wpts[k + 1].y)) {
                        continue;
                    }
                    const double ax = view_cx + (wpts[k].x - center_x_) * scale;
                    const double ay = view_cy - (wpts[k].y - center_y_) * scale;
                    const double bx = view_cx + (wpts[k + 1].x - center_x_) * scale;
                    const double by = view_cy - (wpts[k + 1].y - center_y_) * scale;
                    const double vx = bx - ax;
                    const double vy = by - ay;
                    const double l2 = vx * vx + vy * vy;
                    if (!std::isfinite(l2)) continue;
                    const double t = (l2 > 1e-8) ? std::clamp(((mx_s - ax) * vx + (my_s - ay) * vy) / l2, 0.0, 1.0) : 0.0;
                    const double d = std::hypot(mx_s - (ax + t * vx), my_s - (ay + t * vy));
                    if (std::isfinite(d) && d < best_d) {
                        best_d = d;
                        hover_flow = &fl;
                    }
                }
            }
        }

        const CorridorStation* hover_cor = nullptr;
        if (corridor != nullptr && !corridor->stations.empty()) {
            double best_d = 14.0;
            for (const auto& st : corridor->stations) {
                if (!pt_in_view(st.center.x, st.center.y, 20.0)) continue;
                const double sx = view_cx + (st.center.x - center_x_) * scale;
                const double sy = view_cy - (st.center.y - center_y_) * scale;
                const double d = std::hypot(static_cast<double>(mouse.x) - sx, static_cast<double>(mouse.y) - sy);
                if (std::isfinite(d) && d < best_d) {
                    best_d = d;
                    hover_cor = &st;
                }
            }
            if (hover_cor && can_emit(32, overlay_vtx_cap)) {
                ImVec2 sp = w2s(hover_cor->center.x, hover_cor->center.y);
                dl->AddCircle(sp, 7.0f, col32(0xE6, 0xB8, 0x4C, 250), 14, 2.0f);
            }
        }

        bool hover_pit = false;
        if (pit != nullptr && pit->bottom_ring.size() >= 3 && std::isfinite(hx) && std::isfinite(hy)) {
            hover_pit = point_in_ring(hover_world_, pit->bottom_ring) ||
                        (pit->top_ring.size() >= 3 && point_in_ring(hover_world_, pit->top_ring));
        }

        const RunoffSink* hover_sink = nullptr;
        if (layers.runoff && runoff_res != nullptr) {
            double best_d = 12.0;
            for (const auto& sk : runoff_res->sinks) {
                if (!pt_in_view(sk.x, sk.y, 20.0)) continue;
                const double sx = view_cx + (sk.x - center_x_) * scale;
                const double sy = view_cy - (sk.y - center_y_) * scale;
                const double d = std::hypot(static_cast<double>(mouse.x) - sx, static_cast<double>(mouse.y) - sy);
                if (std::isfinite(d) && d < best_d) {
                    best_d = d;
                    hover_sink = &sk;
                }
            }
        }

        if (hover_cell || hover_tri || snapped.has_value() || hover_anom || hover_rec ||
            hover_flow || hover_cor || hover_pit || hover_sink) {
            ImGui::BeginTooltip();
            ImGui::TextColored(rgba(0x9C, 0xB6, 0xCE), "X: %.2f m   Y: %.2f m", hx, hy);
            if (hover_anom) {
                ImGui::Separator();
                ImGui::TextColored(rgba(0xEF, 0x44, 0x44), "异常点 %s", hover_anom->point_id.c_str());
                ImGui::Text("实测 Z: %.2f m | 预测 Z: %.2f m | 残差: %+.2f m",
                            hover_anom->z, hover_anom->expected_z, hover_anom->residual);
                if (!hover_anom->reason.empty()) ImGui::TextUnformatted(hover_anom->reason.c_str());
            }
            if (hover_rec) {
                ImGui::Separator();
                ImGui::TextColored(rgba(0xE8, 0x79, 0xF9), "建议补测 #%d  (预估 Z: %.2f m)",
                                   hover_rec->rank, hover_rec->estimated_z);
                if (!hover_rec->reason.empty()) ImGui::TextUnformatted(hover_rec->reason.c_str());
            }
            if (snapped.has_value()) {
                ImGui::Separator();
                ImGui::Text("测点 #%s  实测高程 Z=%.3f m  (X=%.2f, Y=%.2f)",
                            snapped->id.c_str(), snapped->z, snapped->x, snapped->y);
            }
            if (hover_cell) {
                ImGui::Separator();
                ImGui::TextColored(rgba(0xE6, 0xB8, 0x4C), "方格网小块 %s%s",
                                   hover_cell->name.c_str(), hover_cell->clipped ? " (边界裁剪)" : "");
                ImGui::Text("面积: %.2f m²  |  挖: %.2f m³  |  填: %.2f m³  |  净: %+.2f m³",
                            hover_cell->area, hover_cell->cut, hover_cell->fill, hover_cell->net());
            }
            if (hover_tri) {
                double dz = tri_nat_z - tri_des_z;
                ImGui::Separator();
                ImGui::Text("TIN 三角面 Δ#%d%s  面积: %.2f m²",
                            hover_tri->id, hover_tri->is_mixed ? " [挖填混合]" : "", hover_tri->area);
                ImGui::Text("原地面 Z=%.2fm  设计 H=%.2fm  高差 %+.2fm (%s)",
                            tri_nat_z, tri_des_z, dz, dz >= 0.0 ? "挖方" : "填方");
                ImGui::Text("块挖: %.2f m³  块填: %.2f m³  局部坡度 %.1f%% (%.0f°)",
                            hover_tri->cut_volume, hover_tri->fill_volume, tri_slope_pct, tri_aspect);
            }
            if (hover_flow) {
                ImGui::Separator();
                ImGui::TextColored(rgba(0xE6, 0xB8, 0x4C), "土方调配流向 %s -> %s",
                                   hover_flow->from_name.c_str(), hover_flow->to_name.c_str());
                ImGui::Text("调配量: %.1f m³  运距: %.1f m  调配功: %.0f m³·m",
                            hover_flow->volume, hover_flow->distance,
                            hover_flow->volume * hover_flow->distance);
            }
            if (hover_cor) {
                const int ch_m = std::isfinite(hover_cor->chainage)
                                     ? static_cast<int>(std::clamp(std::round(hover_cor->chainage), -1e8, 1e8))
                                     : 0;
                const int abs_ch = std::abs(ch_m);
                ImGui::Separator();
                ImGui::Text("廊道桩号 %s (%sK%d+%03d)", hover_cor->name.c_str(),
                            (ch_m < 0) ? "-" : "", abs_ch / 1000, abs_ch % 1000);
                ImGui::Text("地面Z=%.2fm 设计H=%.2fm | 挖面%.2fm² 填面%.2fm² | 累积质量%+.1fm³",
                            hover_cor->ground_z, hover_cor->design_z,
                            hover_cor->cut_area, hover_cor->fill_area, hover_cor->cum_mass);
            }
            if (hover_pit) {
                ImGui::Separator();
                ImGui::Text("多级基坑 (%d 级放坡) 总开挖 %.1f m³  平均挖深 %.2f m",
                            pit->stage_count, pit->excavation_volume, pit->avg_depth);
            }
            if (hover_sink) {
                ImGui::Separator();
                ImGui::TextColored(rgba(0xEB, 0x7A, 0x73), "低洼积水汇点 (Z=%.2f m)", hover_sink->z);
                ImGui::Text("洼深 %.2f m  周边汇入面数 %d", hover_sink->depression_depth, hover_sink->inflow_count);
            }
            ImGui::EndTooltip();
        }
    }

    dl->PopClipRect();

    // 绘制顶部与左侧 CAD 标尺刻度（分区裁剪 + 深缩放 0..6 位自适应小数，保持 R3 标尺宽度零漂移）
    dl->PushClipRect(canvas_p0, canvas_p1, true);
    dl->AddLine(ImVec2(view_origin.x, canvas_p0.y), ImVec2(view_origin.x, canvas_p1.y), pal.border_u32);
    dl->AddLine(ImVec2(canvas_p0.x, view_origin.y), ImVec2(canvas_p1.x, view_origin.y), pal.border_u32);
    dl->AddText(ImVec2(canvas_p0.x + 8.0f, canvas_p0.y + 3.0f), ruler_txt, "Y/X");
    dl->PopClipRect();

    int ruler_decimals = 0;
    if (std::isfinite(gstep) && gstep > 0.0 && gstep < 0.99) {
        ruler_decimals = std::clamp(static_cast<int>(std::ceil(-std::log10(gstep) - 1e-9)), 1, 6);
    }
    auto format_ruler_val = [&](char* dst, size_t dst_sz, double v) {
        switch (ruler_decimals) {
            case 1: std::snprintf(dst, dst_sz, "%.1f", v); break;
            case 2: std::snprintf(dst, dst_sz, "%.2f", v); break;
            case 3: std::snprintf(dst, dst_sz, "%.3f", v); break;
            case 4: std::snprintf(dst, dst_sz, "%.4f", v); break;
            case 5: std::snprintf(dst, dst_sz, "%.5f", v); break;
            case 6: std::snprintf(dst, dst_sz, "%.6f", v); break;
            default: std::snprintf(dst, dst_sz, "%.0f", v); break;
        }
    };
    auto format_ruler_tail = [&](char* dst, size_t dst_sz, double v) {
        double rem = std::fmod(v, 100.0);
        if (rem < 0.0) rem += 100.0;
        switch (ruler_decimals) {
            case 1: std::snprintf(dst, dst_sz, "..%04.1f", rem); break;
            case 2: std::snprintf(dst, dst_sz, "..%05.2f", rem); break;
            case 3: std::snprintf(dst, dst_sz, "..%06.3f", rem); break;
            case 4: std::snprintf(dst, dst_sz, "..%07.4f", rem); break;
            case 5: std::snprintf(dst, dst_sz, "..%08.5f", rem); break;
            case 6: std::snprintf(dst, dst_sz, "..%09.6f", rem); break;
            default: std::snprintf(dst, dst_sz, "..%02.0f", rem); break;
        }
    };

    dl->PushClipRect(ImVec2(view_origin.x, canvas_p0.y), ImVec2(canvas_p1.x, view_origin.y), true);
    float last_x_lbl_end = -1e9f;
    for (int64_t ix = ix0; ix <= ix1; ++ix) {
        if (!can_emit(64, hud_vtx_cap)) break;
        double x = static_cast<double>(ix) * gstep;
        if (std::abs(x) < gstep * 1e-9) x = 0.0;
        const float sx = safe_screen_float(view_cx + (x - center_x_) * scale, view_origin.x - 10.0f);
        if (sx < view_origin.x + 4.0f || sx > view_end.x - 28.0f) continue;
        dl->AddLine(ImVec2(sx, view_origin.y - 4.0f), ImVec2(sx, view_origin.y), ruler_txt);
        char buf[64];
        format_ruler_val(buf, sizeof(buf), x);
        const float lbl_w = ImGui::CalcTextSize(buf).x;
        if (sx + 3.0f >= last_x_lbl_end + 8.0f && sx + 3.0f + lbl_w <= view_end.x - 4.0f) {
            dl->AddText(ImVec2(sx + 3.0f, canvas_p0.y + 3.0f), ruler_txt, buf);
            last_x_lbl_end = sx + 3.0f + lbl_w;
        }
    }
    dl->PopClipRect();

    dl->PushClipRect(ImVec2(canvas_p0.x, view_origin.y), ImVec2(view_origin.x, canvas_p1.y), true);
    float last_y_lbl_top = 1e9f;
    for (int64_t iy = iy0; iy <= iy1; ++iy) {
        if (!can_emit(64, hud_vtx_cap)) break;
        double y = static_cast<double>(iy) * gstep;
        if (std::abs(y) < gstep * 1e-9) y = 0.0;
        const float sy = safe_screen_float(view_cy - (y - center_y_) * scale, view_origin.y - 10.0f);
        if (sy < view_origin.y + 4.0f || sy > view_end.y - 16.0f) continue;
        dl->AddLine(ImVec2(view_origin.x - 4.0f, sy), ImVec2(view_origin.x, sy), ruler_txt);
        char buf[64];
        format_ruler_val(buf, sizeof(buf), y);
        ImVec2 lbl_sz = ImGui::CalcTextSize(buf);
        if (ruler_decimals > 0 && lbl_sz.x > ruler_l - 6.0f) {
            format_ruler_tail(buf, sizeof(buf), y);
            lbl_sz = ImGui::CalcTextSize(buf);
        }
        const float y_top = sy - 7.0f;
        if (y_top + lbl_sz.y + 4.0f <= last_y_lbl_top) {
            dl->AddText(ImVec2(canvas_p0.x + 4.0f, y_top), ruler_txt, buf);
            last_y_lbl_top = y_top;
        }
    }
    dl->PopClipRect();

    last_stats_.frame_vtx_count = dl->VtxBuffer.Size - vtx_start;
    last_stats_.geom_vtx_cap = geom_vtx_cap;
    last_stats_.visible_triangles = visible_tri_count;
    last_stats_.visible_points = visible_pt_count;
    last_stats_.tri_lod_active = tri_lod_active;
    last_stats_.point_lod_active = point_lod_active;
    last_stats_.vtx_budget_clamped = vtx_budget_clamped;

    ImGui::EndChild();
}

void render_profile_chart(const ProfileResult* profile, bool dark_mode, float height) {
    ImGui::BeginChild("ProfileChart", ImVec2(-1, height), true, ImGuiWindowFlags_NoScrollbar);
    ImVec2 p0 = ImGui::GetCursorScreenPos();
    ImVec2 sz = ImGui::GetContentRegionAvail();
    if (sz.x < 80.0f || sz.y < 80.0f) {
        ImGui::EndChild();
        return;
    }
    ImVec2 p1(p0.x + sz.x, p0.y + sz.y);
    ImDrawList* dl = ImGui::GetWindowDrawList();
    const bool vtx_offset_ok = (sizeof(ImDrawIdx) >= 4) ||
                               ((dl->Flags & ImDrawListFlags_AllowVtxOffset) != 0);
    const int chart_vtx_cap = vtx_offset_ok ? 240000 : 56000;
    ImU32 bg = dark_mode ? col32(0x0E, 0x12, 0x17) : col32(0xF8, 0xFA, 0xFC);
    ImU32 grid_c = dark_mode ? col32(0x22, 0x2E, 0x3D) : col32(0xCB, 0xD5, 0xE1);
    ImU32 txt_c = dark_mode ? col32(0x9A, 0xA8, 0xB8) : col32(0x33, 0x41, 0x55);

    dl->AddRectFilled(p0, p1, bg);
    const size_t npts = profile
                            ? std::min({profile->distances.size(), profile->natural_z.size(), profile->design_z.size()})
                            : 0;
    if (!profile || npts == 0) {
        const char* hint = "点击上方「水平中线 / 垂直中线 / 对角线」或在图上拾取两点生成纵断面";
        ImVec2 tsz = ImGui::CalcTextSize(hint);
        dl->AddText(ImVec2(p0.x + (sz.x - tsz.x) * 0.5f, p0.y + (sz.y - tsz.y) * 0.5f), txt_c, hint);
        ImGui::EndChild();
        return;
    }

    double zmin = std::numeric_limits<double>::max();
    double zmax = std::numeric_limits<double>::lowest();
    for (size_t i = 0; i < npts; ++i) {
        if (std::isfinite(profile->natural_z[i])) {
            zmin = std::min(zmin, profile->natural_z[i]);
            zmax = std::max(zmax, profile->natural_z[i]);
        }
        if (std::isfinite(profile->design_z[i])) {
            zmin = std::min(zmin, profile->design_z[i]);
            zmax = std::max(zmax, profile->design_z[i]);
        }
    }
    if (zmax < zmin) {
        dl->AddText(ImVec2(p0.x + 20.0f, p0.y + 20.0f), txt_c, "剖面线未穿过测量三角网区域");
        ImGui::EndChild();
        return;
    }
    double zpad = std::max((zmax - zmin) * 0.15, 0.5);
    zmin -= zpad;
    zmax += zpad;

    const float ml = 46.0f, mr = 14.0f, mt = 26.0f, mb = 24.0f;
    ImVec2 c0(p0.x + ml, p0.y + mt);
    ImVec2 c1(p1.x - mr, p1.y - mb);
    float cw = std::max(10.0f, c1.x - c0.x);
    float ch = std::max(10.0f, c1.y - c0.y);

    double safe_len = (std::isfinite(profile->length) && profile->length > 1e-6)
                          ? profile->length
                          : (std::isfinite(profile->distances[npts - 1]) ? std::max(profile->distances[npts - 1], 1e-6) : 1.0);
    const double safe_zspan = std::max(zmax - zmin, 1e-6);

    auto map_pt = [&](double d, double z) -> ImVec2 {
        const double ux = std::isfinite(d) ? std::clamp(d / safe_len, -10.0, 10.0) : 0.0;
        const double uy = std::isfinite(z) ? std::clamp((z - zmin) / safe_zspan, -10.0, 10.0) : 0.0;
        float sx = c0.x + static_cast<float>(ux * static_cast<double>(cw));
        float sy = c1.y - static_cast<float>(uy * static_cast<double>(ch));
        return ImVec2(sx, sy);
    };

    dl->AddRect(c0, c1, grid_c);
    for (int g = 0; g <= 4; ++g) {
        float t = static_cast<float>(g) / 4.0f;
        float gy = c1.y - t * ch;
        dl->AddLine(ImVec2(c0.x, gy), ImVec2(c1.x, gy), grid_c);
        char zb[48];
        std::snprintf(zb, sizeof(zb), "%.2f", zmin + static_cast<double>(t) * (zmax - zmin));
        dl->AddText(ImVec2(p0.x + 4.0f, gy - 7.0f), txt_c, zb);

        float gx = c0.x + t * cw;
        dl->AddLine(ImVec2(gx, c0.y), ImVec2(gx, c1.y), grid_c);
        char db[48];
        std::snprintf(db, sizeof(db), "%.0fm", static_cast<double>(t) * safe_len);
        dl->AddText(ImVec2(gx - 12.0f, c1.y + 4.0f), txt_c, db);
    }

    dl->PushClipRect(c0, c1, true);

    // 超密纵断面按画布像素宽度自适应步进（保证 <= 2048 段，严防 16-bit 索引溢出）
    const size_t max_segs = std::clamp(static_cast<size_t>(cw * 2.0f), size_t{64}, size_t{2048});
    const size_t sample_step = (npts > max_segs) ? ((npts + max_segs - 1) / max_segs) : 1;

    // 挖填区域填充（跨零点精确剖分为两三角，消除领结自交）
    const ImU32 cut_band_col = col32(0xF0, 0x5A, 0x50, 90);
    const ImU32 fill_band_col = col32(0x26, 0xB5, 0xA8, 90);
    for (size_t i = 0; i + 1 < npts; i += sample_step) {
        if (dl->VtxBuffer.Size + 16 > chart_vtx_cap) break;
        const size_t j = std::min(i + sample_step, npts - 1);
        const double dist0 = profile->distances[i];
        const double dist1 = profile->distances[j];
        const double n0 = profile->natural_z[i], n1 = profile->natural_z[j];
        const double d0 = profile->design_z[i], d1 = profile->design_z[j];
        if (!std::isfinite(dist0) || !std::isfinite(dist1) ||
            !std::isfinite(n0) || !std::isfinite(n1) || !std::isfinite(d0) || !std::isfinite(d1)) {
            continue;
        }
        const ImVec2 sn0 = map_pt(dist0, n0);
        const ImVec2 sn1 = map_pt(dist1, n1);
        const ImVec2 sd0 = map_pt(dist0, d0);
        const ImVec2 sd1 = map_pt(dist1, d1);
        const double dz0 = n0 - d0;
        const double dz1 = n1 - d1;
        if ((dz0 > 0.0 && dz1 < 0.0) || (dz0 < 0.0 && dz1 > 0.0)) {
            const double denom = dz0 - dz1;
            const double t = (std::isfinite(denom) && std::abs(denom) > 1e-18)
                                 ? std::clamp(dz0 / denom, 0.0, 1.0)
                                 : 0.5;
            const double dx = dist0 + t * (dist1 - dist0);
            const double zx = n0 + t * (n1 - n0);
            const ImVec2 sc = map_pt(dx, zx);
            dl->AddTriangleFilled(sn0, sc, sd0, dz0 >= 0.0 ? cut_band_col : fill_band_col);
            dl->AddTriangleFilled(sc, sn1, sd1, dz1 >= 0.0 ? cut_band_col : fill_band_col);
        } else {
            const ImU32 fcol = (dz0 + dz1 >= 0.0) ? cut_band_col : fill_band_col;
            dl->AddQuadFilled(sn0, sn1, sd1, sd0, fcol);
        }
    }

    // 原地面高程线 & 设计高程线
    ImU32 nat_col = col32(0x38, 0xBD, 0xF8, 255);
    ImU32 des_col = col32(0xF5, 0xB8, 0x2E, 255);
    for (size_t i = 0; i + 1 < npts; i += sample_step) {
        if (dl->VtxBuffer.Size + 24 > chart_vtx_cap) break;
        const size_t j = std::min(i + sample_step, npts - 1);
        if (!std::isfinite(profile->distances[i]) || !std::isfinite(profile->distances[j])) continue;
        if (std::isfinite(profile->natural_z[i]) && std::isfinite(profile->natural_z[j])) {
            dl->AddLine(map_pt(profile->distances[i], profile->natural_z[i]),
                        map_pt(profile->distances[j], profile->natural_z[j]), nat_col, 2.0f);
        }
        if (std::isfinite(profile->design_z[i]) && std::isfinite(profile->design_z[j])) {
            draw_dashed_line_clipped(dl, map_pt(profile->distances[i], profile->design_z[i]),
                                     map_pt(profile->distances[j], profile->design_z[j]),
                                     des_col, 1.8f, 6.0f, 3.0f, 0.0, chart_vtx_cap);
        }
    }

    dl->PopClipRect();

    // 顶部简洁图例
    dl->AddLine(ImVec2(c0.x + 4.0f, p0.y + 12.0f), ImVec2(c0.x + 24.0f, p0.y + 12.0f), nat_col, 2.0f);
    dl->AddText(ImVec2(c0.x + 28.0f, p0.y + 4.0f), txt_c, profile->is_compare ? "前期高程" : "原地面线");
    dl->AddLine(ImVec2(c0.x + 100.0f, p0.y + 12.0f), ImVec2(c0.x + 120.0f, p0.y + 12.0f), des_col, 2.0f);
    dl->AddText(ImVec2(c0.x + 124.0f, p0.y + 4.0f), txt_c, profile->is_compare ? "后期高程" : "设计高程");

    // 悬停纵断面十字线与实时桩号高差 Tooltip（含全 NaN 里程防御）
    ImGui::SetCursorScreenPos(c0);
    ImGui::InvisibleButton("##prof_hover", ImVec2(cw, ch));
    if (ImGui::IsItemHovered() && npts >= 2) {
        ImVec2 mp = ImGui::GetIO().MousePos;
        if (ImGui::IsMousePosValid(&mp) && std::isfinite(mp.x)) {
            double frac = std::clamp((static_cast<double>(mp.x) - static_cast<double>(c0.x)) / static_cast<double>(cw), 0.0, 1.0);
            double dist_q = frac * safe_len;
            size_t best_idx = 0;
            double best_diff = std::numeric_limits<double>::max();
            bool found_best = false;
            for (size_t i = 0; i < npts; ++i) {
                if (!std::isfinite(profile->distances[i])) continue;
                double d = std::abs(profile->distances[i] - dist_q);
                if (d < best_diff) {
                    best_diff = d;
                    best_idx = i;
                    found_best = true;
                }
            }
            if (found_best) {
                double n_z = profile->natural_z[best_idx];
                double d_z = profile->design_z[best_idx];
                float sx = std::clamp(map_pt(profile->distances[best_idx], zmin).x, c0.x, c1.x);
                dl->AddLine(ImVec2(sx, c0.y), ImVec2(sx, c1.y), col32(0xE4, 0xE7, 0xEC, 170), 1.0f);
                if (std::isfinite(n_z)) dl->AddCircleFilled(map_pt(profile->distances[best_idx], n_z), 4.0f, nat_col, 10);
                if (std::isfinite(d_z)) dl->AddCircleFilled(map_pt(profile->distances[best_idx], d_z), 4.0f, des_col, 10);
                ImGui::BeginTooltip();
                ImGui::Text("断面里程: %.2f m", profile->distances[best_idx]);
                if (std::isfinite(n_z)) ImGui::Text("原地面高程: %.3f m", n_z);
                if (std::isfinite(d_z)) ImGui::Text("设计/对比高程: %.3f m", d_z);
                if (std::isfinite(n_z) && std::isfinite(d_z)) {
                    double dz = n_z - d_z;
                    ImGui::Text("高差 ΔZ: %+.3f m (%s)", dz, dz >= 0.0 ? "挖方" : "填方");
                }
                ImGui::EndTooltip();
            }
        }
    }

    ImGui::EndChild();
}

} // namespace tin::ui
