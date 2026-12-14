#include "ui/viewport_3d.hpp"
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

constexpr double kPi = 3.14159265358979323846;
constexpr std::uint32_t kDesignTriIdx = std::numeric_limits<std::uint32_t>::max();
constexpr size_t kExactCacheMax = 16000;
constexpr size_t kLodTargetCells = 7200;
constexpr size_t kMaxCacheTris = 20000;
constexpr size_t kCacheBypassMax = 512;
constexpr size_t kMaxDirectLargeTris = 2048;

struct Vec3d {
    double x = 0.0, y = 0.0, z = 0.0;
};

inline double dot3d(const Vec3d& a, const Vec3d& b) noexcept {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

inline Vec3d normalize3d(const Vec3d& v) noexcept {
    if (!std::isfinite(v.x) || !std::isfinite(v.y) || !std::isfinite(v.z)) {
        return {0.0, 0.0, 1.0};
    }
    const double m = std::max({std::abs(v.x), std::abs(v.y), std::abs(v.z)});
    if (!(m > 0.0)) return {0.0, 0.0, 1.0};
    const double sx = v.x / m;
    const double sy = v.y / m;
    const double sz = v.z / m;
    const double inv_len = 1.0 / std::sqrt(sx * sx + sy * sy + sz * sz);
    if (!std::isfinite(inv_len)) return {0.0, 0.0, 1.0};
    return {sx * inv_len, sy * inv_len, sz * inv_len};
}

inline bool is_finite_xy(double x, double y) noexcept {
    return std::isfinite(x) && std::isfinite(y);
}

inline bool is_finite_pt(double x, double y, double z) noexcept {
    return std::isfinite(x) && std::isfinite(y) && std::isfinite(z);
}

inline bool is_finite_vec2(const ImVec2& v) noexcept {
    return std::isfinite(v.x) && std::isfinite(v.y);
}

inline std::uint64_t double_bits(double v) noexcept {
    static_assert(sizeof(double) == sizeof(std::uint64_t));
    std::uint64_t u = 0;
    std::memcpy(&u, &v, sizeof(u));
    return u;
}

inline std::uint64_t hash_mix_u64(std::uint64_t h, std::uint64_t x) noexcept {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    x ^= (x >> 31);
    return (h ^ x) * 0x100000001B3ULL;
}

inline float wrap_yaw_deg(float deg) noexcept {
    if (!std::isfinite(deg)) return -42.0f;
    if (deg >= -180.0f && deg <= 180.0f) return deg;
    const double wrapped = std::remainder(static_cast<double>(deg), 360.0);
    return std::isfinite(wrapped) ? static_cast<float>(wrapped) : -42.0f;
}

inline double vec3d_axis(const Vec3d& v, int axis) noexcept {
    return (axis == 0) ? v.x : ((axis == 1) ? v.y : v.z);
}

inline Vec3d lerp_vec3d(const Vec3d& a, const Vec3d& b, double t) noexcept {
    return {a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t};
}

// 在 double 精度下将归一化三角形裁剪至半空间 vec3d_axis(v, axis) <= cutoff（返回 0 / 3 / 4 顶点）
int clip_tri_halfspace(const Vec3d& v0, const Vec3d& v1, const Vec3d& v2,
                       int axis, double cutoff, Vec3d out_poly[4]) noexcept {
    const Vec3d in[3] = {v0, v1, v2};
    const double d[3] = {
        vec3d_axis(v0, axis) - cutoff,
        vec3d_axis(v1, axis) - cutoff,
        vec3d_axis(v2, axis) - cutoff
    };
    if (!std::isfinite(d[0]) || !std::isfinite(d[1]) || !std::isfinite(d[2])) {
        return 0;
    }
    const bool inside[3] = {d[0] <= 0.0, d[1] <= 0.0, d[2] <= 0.0};

    if (inside[0] && inside[1] && inside[2]) {
        out_poly[0] = v0;
        out_poly[1] = v1;
        out_poly[2] = v2;
        return 3;
    }
    if (!inside[0] && !inside[1] && !inside[2]) {
        return 0;
    }

    int count = 0;
    for (int i = 0; i < 3; ++i) {
        const int j = (i + 1) % 3;
        const bool cur_in = inside[i];
        const bool nxt_in = inside[j];
        if (cur_in) {
            out_poly[count++] = in[i];
        }
        if (cur_in != nxt_in) {
            const double denom = d[j] - d[i];
            double t = (std::abs(denom) > 1e-15) ? (-d[i] / denom) : 0.5;
            if (!std::isfinite(t)) t = 0.5;
            t = std::clamp(t, 0.0, 1.0);
            out_poly[count++] = lerp_vec3d(in[i], in[j], t);
        }
    }
    return count;
}

// Liang-Barsky double 精度 2D 视口线段裁剪，防止超大离屏坐标在 ImGui 内部 float32 平方溢出成 NaN
bool clip_segment_2d(double& x0, double& y0, double& x1, double& y1,
                     double xmin, double ymin, double xmax, double ymax) noexcept {
    if (!std::isfinite(x0) || !std::isfinite(y0) ||
        !std::isfinite(x1) || !std::isfinite(y1)) {
        return false;
    }
    const double dx = x1 - x0;
    const double dy = y1 - y0;
    if (!std::isfinite(dx) || !std::isfinite(dy)) {
        return false;
    }
    double t0 = 0.0;
    double t1 = 1.0;
    auto clip_edge = [&](double p, double q) noexcept -> bool {
        if (p == 0.0) {
            return q >= 0.0;
        }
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
    if (!clip_edge(dx, xmax - x0)) return false;
    if (!clip_edge(-dy, y0 - ymin)) return false;
    if (!clip_edge(dy, ymax - y0)) return false;

    const double nx0 = x0 + t0 * dx;
    const double ny0 = y0 + t0 * dy;
    const double nx1 = x0 + t1 * dx;
    const double ny1 = y0 + t1 * dy;
    if (!std::isfinite(nx0) || !std::isfinite(ny0) ||
        !std::isfinite(nx1) || !std::isfinite(ny1)) {
        return false;
    }
    x0 = nx0;
    y0 = ny0;
    x1 = nx1;
    y1 = ny1;
    return true;
}

inline bool project_norm_raw(const Vec3d& p,
                             double cyaw, double syaw,
                             double cpitch, double spitch,
                             double scale, double center_x, double center_y,
                             double& out_sx, double& out_sy, double& out_depth) noexcept {
    if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
        return false;
    }
    // 全流程 double 精度旋转与透视投影，避免 CGCS2000 与密集网格中间 float32 截断
    const double x1 = p.x * cyaw - p.y * syaw;
    const double y1 = p.x * syaw + p.y * cyaw;
    const double z1 = p.z;
    const double y_cam = y1 * spitch + z1 * cpitch;
    const double depth = -y1 * cpitch + z1 * spitch;
    // 轻量透视感（分母严格下限保护，杜绝除零与背后反转）
    const double persp = 3.6 / std::max(1.1, 3.6 - depth * 0.45);
    const double sx = center_x + x1 * scale * persp;
    const double sy = center_y - y_cam * scale * persp;
    if (!std::isfinite(depth) || !std::isfinite(sx) || !std::isfinite(sy)) {
        return false;
    }
    out_sx = sx;
    out_sy = sy;
    out_depth = depth;
    return true;
}

inline std::uint32_t float_to_sortable_u32(float f) noexcept {
    static_assert(sizeof(float) == sizeof(std::uint32_t));
    if (!std::isfinite(f)) f = 0.0f;
    std::uint32_t u = 0;
    std::memcpy(&u, &f, sizeof(u));
    const std::uint32_t mask = (u & 0x80000000u) ? 0xFFFFFFFFu : 0x80000000u;
    return u ^ mask;
}

// 在 double 精度下直接由边向量计算尺度无关法向分量，消除大坐标相减抵消与密集网格 len2<1e-16f 退化
inline void compute_world_normal_scaled(double dx1, double dy1, double dz1,
                                        double dx2, double dy2, double dz2,
                                        float& out_wnx, float& out_wny, float& out_wnz) noexcept {
    const double cx = dy1 * dz2 - dz1 * dy2;
    const double cy = dz1 * dx2 - dx1 * dz2;
    const double cz = dx1 * dy2 - dy1 * dx2;
    if (!std::isfinite(cx) || !std::isfinite(cy) || !std::isfinite(cz)) {
        out_wnx = 0.0f;
        out_wny = 0.0f;
        out_wnz = 1.0f;
        return;
    }
    const double m = std::max({std::abs(cx), std::abs(cy), std::abs(cz)});
    if (!(m > 0.0)) {
        out_wnx = 0.0f;
        out_wny = 0.0f;
        out_wnz = 1.0f;
        return;
    }
    const double sign = (cz < 0.0) ? -1.0 : 1.0;
    out_wnx = static_cast<float>((cx / m) * sign);
    out_wny = static_cast<float>((cy / m) * sign);
    out_wnz = static_cast<float>((cz / m) * sign);
}

inline double compute_slope_pct_edges(double dx1, double dy1, double dz1,
                                      double dx2, double dy2, double dz2) noexcept {
    const double det = dx1 * dy2 - dx2 * dy1;
    if (!std::isfinite(det) || std::abs(det) <= 1e-12) return 0.0;
    const double gx = (dz1 * dy2 - dz2 * dy1) / det;
    const double gy = (dx1 * dz2 - dx2 * dz1) / det;
    const double slope = std::hypot(gx, gy) * 100.0;
    return std::isfinite(slope) ? slope : 0.0;
}

inline double compute_triangle_slope_pct(const Triangle& t) noexcept {
    return compute_slope_pct_edges(t.p1.x - t.p0.x, t.p1.y - t.p0.y, t.p1.z - t.p0.z,
                                   t.p2.x - t.p0.x, t.p2.y - t.p0.y, t.p2.z - t.p0.z);
}

ImU32 shade_rgb(int r, int g, int b, float light, int a = 255) noexcept {
    const float safe_light = std::isfinite(light) ? std::clamp(light, 0.0f, 2.0f) : 1.0f;
    auto clamp8 = [](int v) noexcept -> unsigned char {
        return static_cast<unsigned char>(std::clamp(v, 0, 255));
    };
    return IM_COL32(
        clamp8(static_cast<int>(static_cast<float>(r) * safe_light)),
        clamp8(static_cast<int>(static_cast<float>(g) * safe_light)),
        clamp8(static_cast<int>(static_cast<float>(b) * safe_light)),
        clamp8(a));
}

void hypsometric_rgb(float t, int& r, int& g, int& b) noexcept {
    if (!std::isfinite(t)) t = 0.0f;
    t = std::clamp(t, 0.0f, 1.0f);
    struct Stop { float t; int r, g, b; };
    static const Stop stops[] = {
        {0.00f, 0x22, 0x62, 0xA8},
        {0.25f, 0x26, 0xA6, 0x9A},
        {0.50f, 0x68, 0xB8, 0x5C},
        {0.75f, 0xE2, 0xB8, 0x45},
        {1.00f, 0xC9, 0x5B, 0x3C},
    };
    for (int i = 0; i < 4; ++i) {
        if (t <= stops[i + 1].t) {
            const float u = (t - stops[i].t) / (stops[i + 1].t - stops[i].t);
            r = static_cast<int>(static_cast<float>(stops[i].r) + u * static_cast<float>(stops[i + 1].r - stops[i].r));
            g = static_cast<int>(static_cast<float>(stops[i].g) + u * static_cast<float>(stops[i + 1].g - stops[i].g));
            b = static_cast<int>(static_cast<float>(stops[i].b) + u * static_cast<float>(stops[i + 1].b - stops[i].b));
            return;
        }
    }
    r = 0xC9; g = 0x5B; b = 0x3C;
}

struct LodCell {
    double sum_rx = 0.0;
    double sum_ry = 0.0;
    double sum_rz = 0.0;
    double sum_cut = 0.0;
    double sum_fill = 0.0;
    double best_area = -1.0;
    double rx = 0.0;
    double ry = 0.0;
    double rz = 0.0;
    std::uint32_t rep_tri_idx = 0;
    std::uint32_t count = 0;
    std::uint8_t has_mixed = 0;
    std::uint8_t covered = 0;
};

} // namespace

void Viewport3D::reset_isometric() {
    yaw_deg = -42.0f;
    pitch_deg = 34.0f;
    zoom = 1.0f;
    pan_px_ = {0.0f, 0.0f};
}

void Viewport3D::set_top_view() {
    yaw_deg = 0.0f;
    pitch_deg = 86.0f;
    zoom = 1.05f;
    pan_px_ = {0.0f, 0.0f};
}

void Viewport3D::set_side_view() {
    yaw_deg = -12.0f;
    pitch_deg = 14.0f;
    zoom = 1.08f;
    pan_px_ = {0.0f, 0.0f};
}

void Viewport3D::fit_long_axis(double x_span, double y_span) {
    const double sx = std::isfinite(x_span) ? std::max(0.0, x_span) : 0.0;
    const double sy = std::isfinite(y_span) ? std::max(0.0, y_span) : 0.0;
    if (sx <= 0.0 && sy > 0.0) {
        yaw_deg = 72.0f;
    } else if (sy <= 0.0 && sx > 0.0) {
        yaw_deg = -18.0f;
    } else if (sx > 0.0 && sy > 0.0) {
        if (sy / sx > 1.15) {
            yaw_deg = 72.0f;
        } else if (sx / sy > 1.15) {
            yaw_deg = -18.0f;
        } else {
            yaw_deg = -42.0f;
        }
    } else {
        yaw_deg = -42.0f;
    }
    pitch_deg = 32.0f;
    zoom = 1.0f;
    pan_px_ = {0.0f, 0.0f};
}

bool Viewport3D::project_world_point(double wx, double wy, double wz,
                                     ImVec2& out_screen, double* out_depth) const {
    if (!last_proj_.valid || !is_finite_pt(wx, wy, wz)) {
        return false;
    }
    const Vec3d norm{
        (wx - last_proj_.cx) * last_proj_.inv_xy,
        (wy - last_proj_.cy) * last_proj_.inv_xy,
        (wz - last_proj_.cz) * last_proj_.inv_z
    };
    double sx = 0.0, sy = 0.0, depth = 0.0;
    if (!project_norm_raw(norm,
                          last_proj_.cyaw, last_proj_.syaw,
                          last_proj_.cpitch, last_proj_.spitch,
                          last_proj_.scale, last_proj_.center_x, last_proj_.center_y,
                          sx, sy, depth) ||
        std::abs(sx) > 1e7 || std::abs(sy) > 1e7) {
        return false;
    }
    out_screen = ImVec2(static_cast<float>(sx), static_cast<float>(sy));
    if (out_depth) {
        *out_depth = depth;
    }
    return true;
}

void Viewport3D::ensure_scene_cache(const CalculationResult& result) {
    const size_t n_tris = result.triangles.size();

    SceneFingerprint fp{};
    fp.result_ptr = &result;
    fp.tri_data = result.triangles.data();
    fp.tri_size = n_tris;
    fp.triangle_count = result.triangle_count;
    fp.computed_area_bits = double_bits(result.computed_area);
    fp.total_cut_bits = double_bits(result.total_cut);
    fp.total_fill_bits = double_bits(result.total_fill);
    fp.design_min_bits = double_bits(result.design_min);
    fp.design_max_bits = double_bits(result.design_max);
    fp.elapsed_ms_bits = double_bits(result.elapsed_ms);
    fp.is_compare = result.is_compare;

    std::uint64_t h = 0xCBF29CE484222325ULL;
    if (n_tris > 0) {
        const size_t samples = std::min<size_t>(n_tris, 16);
        for (size_t s = 0; s < samples; ++s) {
            const size_t idx = (samples == 1) ? 0 : ((s * (n_tris - 1)) / (samples - 1));
            const auto& t = result.triangles[idx];
            h = hash_mix_u64(h, static_cast<std::uint64_t>(t.id));
            h = hash_mix_u64(h, (static_cast<std::uint64_t>(t.is_boundary ? 1u : 0u) << 1) |
                                (t.is_mixed ? 1u : 0u));
            h = hash_mix_u64(h, double_bits(t.area));
            h = hash_mix_u64(h, double_bits(t.cut_volume));
            h = hash_mix_u64(h, double_bits(t.fill_volume));
            h = hash_mix_u64(h, double_bits(t.p0.x));
            h = hash_mix_u64(h, double_bits(t.p0.y));
            h = hash_mix_u64(h, double_bits(t.p0.z));
            h = hash_mix_u64(h, double_bits(t.p0.design_z));
            h = hash_mix_u64(h, double_bits(t.p1.x));
            h = hash_mix_u64(h, double_bits(t.p1.y));
            h = hash_mix_u64(h, double_bits(t.p1.z));
            h = hash_mix_u64(h, double_bits(t.p2.x));
            h = hash_mix_u64(h, double_bits(t.p2.y));
            h = hash_mix_u64(h, double_bits(t.p2.z));
        }
    }
    fp.sample_hash = h;

    if (n_tris > kCacheBypassMax && cache_.valid && cache_.fp == fp) {
        return;
    }

    cache_.valid = true;
    cache_.fp = fp;
    cache_.has_valid_bounds = false;
    cache_.lod_active = false;
    cache_.valid_tri_count = 0;
    cache_.tris.clear();

    constexpr double kInf = std::numeric_limits<double>::infinity();
    double xmin = kInf, xmax = -kInf, ymin = kInf, ymax = -kInf;
    double zmin = kInf, zmax = -kInf, dmin = kInf, dmax = -kInf;
    bool has_primary_design = false;

    double fb_xmin = kInf, fb_xmax = -kInf, fb_ymin = kInf, fb_ymax = -kInf;
    double fb_zmin = kInf, fb_zmax = -kInf, fb_dmin = kInf, fb_dmax = -kInf;
    bool has_fallback_bounds = false;
    bool has_fallback_design = false;

    size_t valid_tri_count = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary) continue;
        const bool p0_ok = is_finite_pt(t.p0.x, t.p0.y, t.p0.z);
        const bool p1_ok = is_finite_pt(t.p1.x, t.p1.y, t.p1.z);
        const bool p2_ok = is_finite_pt(t.p2.x, t.p2.y, t.p2.z);
        if (p0_ok && p1_ok && p2_ok && std::isfinite(t.area) && t.area > 0.0) {
            ++valid_tri_count;
            for (const auto* p : {&t.p0, &t.p1, &t.p2}) {
                xmin = std::min(xmin, p->x); xmax = std::max(xmax, p->x);
                ymin = std::min(ymin, p->y); ymax = std::max(ymax, p->y);
                zmin = std::min(zmin, p->z); zmax = std::max(zmax, p->z);
                if (std::isfinite(p->design_z)) {
                    has_primary_design = true;
                    dmin = std::min(dmin, p->design_z);
                    dmax = std::max(dmax, p->design_z);
                }
            }
        } else if (valid_tri_count == 0) {
            for (const auto* p : {&t.p0, &t.p1, &t.p2}) {
                if (!is_finite_pt(p->x, p->y, p->z)) continue;
                has_fallback_bounds = true;
                fb_xmin = std::min(fb_xmin, p->x); fb_xmax = std::max(fb_xmax, p->x);
                fb_ymin = std::min(fb_ymin, p->y); fb_ymax = std::max(fb_ymax, p->y);
                fb_zmin = std::min(fb_zmin, p->z); fb_zmax = std::max(fb_zmax, p->z);
                if (std::isfinite(p->design_z)) {
                    has_fallback_design = true;
                    fb_dmin = std::min(fb_dmin, p->design_z);
                    fb_dmax = std::max(fb_dmax, p->design_z);
                }
            }
        }
    }

    bool has_design = has_primary_design;
    if (valid_tri_count == 0) {
        if (!has_fallback_bounds) {
            return;
        }
        xmin = fb_xmin; xmax = fb_xmax;
        ymin = fb_ymin; ymax = fb_ymax;
        zmin = fb_zmin; zmax = fb_zmax;
        dmin = fb_dmin; dmax = fb_dmax;
        has_design = has_fallback_design;
    }
    if (!has_design) {
        dmin = zmin;
        dmax = zmax;
    }

    const double x_span = xmax - xmin;
    const double y_span = ymax - ymin;
    const double z_raw_span = zmax - zmin;
    const double z_lo = std::min(zmin, dmin);
    const double z_hi = std::max(zmax, dmax);
    const double z_clip_span = z_hi - z_lo;
    // 防超大坐标求和溢出的双精度包围盒中心计算
    const double cx = xmin * 0.5 + xmax * 0.5;
    const double cy = ymin * 0.5 + ymax * 0.5;
    const double cz = z_lo * 0.5 + z_hi * 0.5;

    if (!std::isfinite(x_span) || !std::isfinite(y_span) ||
        !std::isfinite(z_raw_span) || !std::isfinite(z_clip_span) ||
        x_span < 0.0 || y_span < 0.0 || z_raw_span < 0.0 || z_clip_span < 0.0 ||
        !is_finite_pt(cx, cy, cz)) {
        return;
    }

    cache_.has_valid_bounds = true;
    cache_.valid_tri_count = valid_tri_count;
    cache_.xmin = xmin; cache_.xmax = xmax;
    cache_.ymin = ymin; cache_.ymax = ymax;
    cache_.zmin = zmin; cache_.zmax = zmax;
    cache_.cx = cx; cache_.cy = cy; cache_.cz = cz;
    cache_.x_span = x_span;
    cache_.y_span = y_span;
    cache_.z_raw_span = z_raw_span;
    cache_.z_lo = z_lo;
    cache_.z_hi = z_hi;
    cache_.z_clip_span = z_clip_span;

    if (valid_tri_count == 0) {
        return;
    }

    const double z_span = std::max(z_raw_span, 1e-3);
    auto make_cached_from_tri = [&](const Triangle& t, std::uint32_t ti) noexcept -> CachedTri {
        CachedTri ct{};
        // 必须在 double 精度下先减去场景包围盒中心，彻底杜绝 CGCS2000 大坐标转 float32 抖动与坍缩
        ct.rx0 = t.p0.x - cx; ct.ry0 = t.p0.y - cy; ct.rz0 = t.p0.z - cz;
        ct.rx1 = t.p1.x - cx; ct.ry1 = t.p1.y - cy; ct.rz1 = t.p1.z - cz;
        ct.rx2 = t.p2.x - cx; ct.ry2 = t.p2.y - cy; ct.rz2 = t.p2.z - cz;
        const double dx1 = t.p1.x - t.p0.x;
        const double dy1 = t.p1.y - t.p0.y;
        const double dz1 = t.p1.z - t.p0.z;
        const double dx2 = t.p2.x - t.p0.x;
        const double dy2 = t.p2.y - t.p0.y;
        const double dz2 = t.p2.z - t.p0.z;
        compute_world_normal_scaled(dx1, dy1, dz1, dx2, dy2, dz2, ct.wnx, ct.wny, ct.wnz);
        ct.slope_pct = static_cast<float>(compute_slope_pct_edges(dx1, dy1, dz1, dx2, dy2, dz2));
        if (z_raw_span > 1e-9) {
            const double avg_off = ((t.p0.z - zmin) + (t.p1.z - zmin) + (t.p2.z - zmin)) / 3.0;
            ct.elev_frac = static_cast<float>(avg_off / z_span);
        } else {
            ct.elev_frac = 0.5f;
        }
        ct.tri_idx = ti;
        const double cvol = std::isfinite(t.cut_volume) ? t.cut_volume : 0.0;
        const double fvol = std::isfinite(t.fill_volume) ? t.fill_volume : 0.0;
        ct.cf_class = t.is_mixed ? 2u : ((cvol >= fvol) ? 1u : 0u);
        return ct;
    };

    // 常规与中等规模 TIN（<= 16,000 面片）：精确保留全部原始三角面片并预中心化缓存
    if (valid_tri_count <= kExactCacheMax) {
        cache_.lod_active = false;
        cache_.tris.reserve(valid_tri_count);
        for (size_t ti = 0; ti < n_tris; ++ti) {
            const auto& t = result.triangles[ti];
            if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
            if (!is_finite_pt(t.p0.x, t.p0.y, t.p0.z) ||
                !is_finite_pt(t.p1.x, t.p1.y, t.p1.z) ||
                !is_finite_pt(t.p2.x, t.p2.y, t.p2.z)) {
                continue;
            }
            cache_.tris.push_back(make_cached_from_tri(t, static_cast<std::uint32_t>(ti)));
        }
        return;
    }

    // 超大规模 TIN（如 500k 测点 / 百万面片）：构建长宽比自适应水密空间网格 LOD（保留孔洞/凹边界与代表面拾取）
    cache_.lod_active = true;
    if (x_span <= 1e-9 || y_span <= 1e-9) {
        // 极端退化一维条带回退为等间隔抽稀，避免网格步长除零
        cache_.tris.reserve(kExactCacheMax);
        size_t seen = 0;
        size_t next_pick = 0;
        for (size_t ti = 0; ti < n_tris && cache_.tris.size() < kExactCacheMax; ++ti) {
            const auto& t = result.triangles[ti];
            if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
            if (!is_finite_pt(t.p0.x, t.p0.y, t.p0.z) ||
                !is_finite_pt(t.p1.x, t.p1.y, t.p1.z) ||
                !is_finite_pt(t.p2.x, t.p2.y, t.p2.z)) {
                continue;
            }
            if (seen == next_pick) {
                cache_.tris.push_back(make_cached_from_tri(t, static_cast<std::uint32_t>(ti)));
                next_pick = static_cast<size_t>(
                    (static_cast<std::uint64_t>(cache_.tris.size()) *
                     static_cast<std::uint64_t>(valid_tri_count)) /
                    static_cast<std::uint64_t>(kExactCacheMax));
            }
            ++seen;
        }
        return;
    }

    const double aspect = std::clamp(x_span / y_span, 1.0 / 512.0, 512.0);
    int gx = static_cast<int>(std::lround(std::sqrt(static_cast<double>(kLodTargetCells) * aspect)));
    gx = std::clamp(gx, 2, static_cast<int>(kLodTargetCells / 2));
    int gy = static_cast<int>(std::lround(static_cast<double>(kLodTargetCells) / static_cast<double>(gx)));
    gy = std::clamp(gy, 2, static_cast<int>(kLodTargetCells / 2));
    while (static_cast<size_t>(gx) * static_cast<size_t>(gy) > kLodTargetCells + 256) {
        if (gx >= gy && gx > 2) {
            --gx;
        } else if (gy > 2) {
            --gy;
        } else {
            break;
        }
    }

    const size_t total_cells = static_cast<size_t>(gx) * static_cast<size_t>(gy);
    std::vector<LodCell> cells(total_cells);
    std::vector<std::uint32_t> large_tris;
    large_tris.reserve(256);

    const double inv_cell_x = static_cast<double>(gx) / x_span;
    const double inv_cell_y = static_cast<double>(gy) / y_span;
    const double cell_dx = x_span / static_cast<double>(gx);
    const double cell_dy = y_span / static_cast<double>(gy);
    const double large_dx_thresh = 2.5 * cell_dx;
    const double large_dy_thresh = 2.5 * cell_dy;
    const double half_x_span = 0.5 * x_span;
    const double half_y_span = 0.5 * y_span;

    for (size_t ti = 0; ti < n_tris; ++ti) {
        const auto& t = result.triangles[ti];
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        if (!is_finite_pt(t.p0.x, t.p0.y, t.p0.z) ||
            !is_finite_pt(t.p1.x, t.p1.y, t.p1.z) ||
            !is_finite_pt(t.p2.x, t.p2.y, t.p2.z)) {
            continue;
        }
        const double rx0 = t.p0.x - cx;
        const double rx1 = t.p1.x - cx;
        const double rx2 = t.p2.x - cx;
        const double ry0 = t.p0.y - cy;
        const double ry1 = t.p1.y - cy;
        const double ry2 = t.p2.y - cy;
        const double tri_dx = std::max({rx0, rx1, rx2}) - std::min({rx0, rx1, rx2});
        const double tri_dy = std::max({ry0, ry1, ry2}) - std::min({ry0, ry1, ry2});
        if ((tri_dx > large_dx_thresh || tri_dy > large_dy_thresh) &&
            large_tris.size() < kMaxDirectLargeTris) {
            large_tris.push_back(static_cast<std::uint32_t>(ti));
            continue;
        }
        const double mrx = (rx0 + rx1 + rx2) * (1.0 / 3.0);
        const double mry = (ry0 + ry1 + ry2) * (1.0 / 3.0);
        const double mrz = ((t.p0.z - cz) + (t.p1.z - cz) + (t.p2.z - cz)) * (1.0 / 3.0);

        const int ix = std::clamp(static_cast<int>((mrx + half_x_span) * inv_cell_x), 0, gx - 1);
        const int iy = std::clamp(static_cast<int>((mry + half_y_span) * inv_cell_y), 0, gy - 1);
        LodCell& cell = cells[static_cast<size_t>(iy) * static_cast<size_t>(gx) + static_cast<size_t>(ix)];
        cell.sum_rx += mrx;
        cell.sum_ry += mry;
        cell.sum_rz += mrz;
        if (std::isfinite(t.cut_volume) && t.cut_volume > 0.0) cell.sum_cut += t.cut_volume;
        if (std::isfinite(t.fill_volume) && t.fill_volume > 0.0) cell.sum_fill += t.fill_volume;
        if (t.is_mixed) cell.has_mixed = 1;
        if (cell.count == 0 || t.area > cell.best_area) {
            cell.best_area = t.area;
            cell.rep_tri_idx = static_cast<std::uint32_t>(ti);
        }
        ++cell.count;
    }

    for (auto& cell : cells) {
        if (cell.count > 0) {
            const double inv_cnt = 1.0 / static_cast<double>(cell.count);
            cell.rx = cell.sum_rx * inv_cnt;
            cell.ry = cell.sum_ry * inv_cnt;
            cell.rz = cell.sum_rz * inv_cnt;
        }
    }

    const double cz_minus_zmin = cz - zmin;
    cache_.tris.reserve(std::min<size_t>(total_cells * 2 + large_tris.size(), kMaxCacheTris));

    auto emit_lod_tri = [&](const LodCell& a, const LodCell& b, const LodCell& c) {
        CachedTri ct{};
        ct.rx0 = a.rx; ct.ry0 = a.ry; ct.rz0 = a.rz;
        ct.rx1 = b.rx; ct.ry1 = b.ry; ct.rz1 = b.rz;
        ct.rx2 = c.rx; ct.ry2 = c.ry; ct.rz2 = c.rz;
        const double dx1 = b.rx - a.rx;
        const double dy1 = b.ry - a.ry;
        const double dz1 = b.rz - a.rz;
        const double dx2 = c.rx - a.rx;
        const double dy2 = c.ry - a.ry;
        const double dz2 = c.rz - a.rz;
        compute_world_normal_scaled(dx1, dy1, dz1, dx2, dy2, dz2, ct.wnx, ct.wny, ct.wnz);
        ct.slope_pct = static_cast<float>(compute_slope_pct_edges(dx1, dy1, dz1, dx2, dy2, dz2));
        if (z_raw_span > 1e-9) {
            const double avg_rz = (a.rz + b.rz + c.rz) * (1.0 / 3.0);
            ct.elev_frac = static_cast<float>((avg_rz + cz_minus_zmin) / z_span);
        } else {
            ct.elev_frac = 0.5f;
        }
        ct.tri_idx = a.rep_tri_idx;
        const double cut_s = a.sum_cut + b.sum_cut + c.sum_cut;
        const double fill_s = a.sum_fill + b.sum_fill + c.sum_fill;
        const double tot_s = cut_s + fill_s;
        const bool is_mix = (a.has_mixed != 0 || b.has_mixed != 0 || c.has_mixed != 0) ||
                            (cut_s > 0.0 && fill_s > 0.0 && std::min(cut_s, fill_s) > 0.1 * tot_s);
        ct.cf_class = is_mix ? 2u : ((cut_s >= fill_s) ? 1u : 0u);
        cache_.tris.push_back(ct);
    };

    const size_t sgx = static_cast<size_t>(gx);
    for (int iy = 0; iy + 1 < gy; ++iy) {
        const size_t row0 = static_cast<size_t>(iy) * sgx;
        const size_t row1 = static_cast<size_t>(iy + 1) * sgx;
        for (int ix = 0; ix + 1 < gx; ++ix) {
            const size_t ux = static_cast<size_t>(ix);
            LodCell& c00 = cells[row0 + ux];
            LodCell& c10 = cells[row0 + ux + 1];
            LodCell& c11 = cells[row1 + ux + 1];
            LodCell& c01 = cells[row1 + ux];
            const int occ = (c00.count > 0 ? 1 : 0) + (c10.count > 0 ? 1 : 0) +
                            (c11.count > 0 ? 1 : 0) + (c01.count > 0 ? 1 : 0);
            if (occ == 4) {
                emit_lod_tri(c00, c10, c11);
                emit_lod_tri(c00, c11, c01);
                c00.covered = c10.covered = c11.covered = c01.covered = 1;
            } else if (occ == 3) {
                if (c00.count == 0) {
                    emit_lod_tri(c10, c11, c01);
                    c10.covered = c11.covered = c01.covered = 1;
                } else if (c10.count == 0) {
                    emit_lod_tri(c00, c11, c01);
                    c00.covered = c11.covered = c01.covered = 1;
                } else if (c11.count == 0) {
                    emit_lod_tri(c00, c10, c01);
                    c00.covered = c10.covered = c01.covered = 1;
                } else {
                    emit_lod_tri(c00, c10, c11);
                    c00.covered = c10.covered = c11.covered = 1;
                }
            }
        }
    }

    // 孤立或单格宽细条带单元回退发射代表原始三角形，防止遗漏稀疏边界
    for (const auto& cell : cells) {
        if (cell.count > 0 && cell.covered == 0 && cache_.tris.size() < kMaxCacheTris) {
            cache_.tris.push_back(make_cached_from_tri(result.triangles[cell.rep_tri_idx], cell.rep_tri_idx));
        }
    }

    // 跨多格大三角面片直接原样保留（混合疏密网格保真）
    for (std::uint32_t ti : large_tris) {
        if (cache_.tris.size() >= kMaxCacheTris) break;
        cache_.tris.push_back(make_cached_from_tri(result.triangles[ti], ti));
    }
}

void Viewport3D::sort_draw_indices() {
    const size_t n = sort_keys_.size();
    if (n <= 1) return;
    if (n <= 512) {
        std::sort(sort_keys_.begin(), sort_keys_.end(),
                  [](const SortEntry& a, const SortEntry& b) noexcept {
                      return a.key < b.key;
                  });
        return;
    }

    sort_scratch_.resize(n);

    std::uint32_t counts[4][256] = {};
    for (size_t i = 0; i < n; ++i) {
        const std::uint32_t k = sort_keys_[i].key;
        ++counts[0][k & 0xFFu];
        ++counts[1][(k >> 8) & 0xFFu];
        ++counts[2][(k >> 16) & 0xFFu];
        ++counts[3][(k >> 24) & 0xFFu];
    }

    SortEntry* src = sort_keys_.data();
    SortEntry* dst = sort_scratch_.data();
    for (int pass = 0; pass < 4; ++pass) {
        const std::uint32_t shift = static_cast<std::uint32_t>(pass * 8);
        std::uint32_t offsets[256];
        std::uint32_t sum = 0;
        bool skip_pass = false;
        for (int b = 0; b < 256; ++b) {
            const std::uint32_t c = counts[pass][b];
            if (static_cast<size_t>(c) == n) {
                skip_pass = true;
                break;
            }
            offsets[b] = sum;
            sum += c;
        }
        if (skip_pass) continue;

        for (size_t i = 0; i < n; ++i) {
            const std::uint32_t bucket = (src[i].key >> shift) & 0xFFu;
            dst[offsets[bucket]++] = src[i];
        }
        std::swap(src, dst);
    }

    if (src != sort_keys_.data()) {
        sort_keys_.swap(sort_scratch_);
    }
}

void Viewport3D::render(const ProjectData& project,
                        const CalculationResult* result,
                        const SiteHealthReport* health,
                        const UncertaintyReport* uncertainty,
                        const MultiBenchResult* multi_bench,
                        const HaulPlanResult* haul,
                        const CorridorResult* corridor,
                        const PitResult* pit,
                        const FloodSimResult* flood) {
    hovered_tri_id_ = -1;
    last_rendered_tris_ = 0;
    last_proj_.valid = false;

    ImVec2 avail = ImGui::GetContentRegionAvail();
    if (!is_finite_vec2(avail) || avail.x < 40.0f || avail.y < 40.0f) return;

    auto sanitize_camera_and_params = [&]() noexcept {
        const int cm_raw = static_cast<int>(color_mode);
        if (cm_raw < 0 || cm_raw > 4) color_mode = ColorMode3D::CutFill;
        yaw_deg = wrap_yaw_deg(yaw_deg);
        if (!std::isfinite(pitch_deg)) pitch_deg = 34.0f;
        // 严格避开 0° 水平坍缩与 90° 天顶万向节锁奇异角
        pitch_deg = std::clamp(pitch_deg, 2.0f, 89.0f);
        if (!std::isfinite(zoom) || zoom <= 0.0f) zoom = 1.0f;
        zoom = std::clamp(zoom, 0.2f, 8.0f);
        if (!std::isfinite(z_exaggeration) || z_exaggeration <= 0.0f) z_exaggeration = 6.0f;
        z_exaggeration = std::clamp(z_exaggeration, 0.1f, 50.0f);
        if (!std::isfinite(pan_px_.x)) pan_px_.x = 0.0f;
        if (!std::isfinite(pan_px_.y)) pan_px_.y = 0.0f;
        if (clip_axis < 0 || clip_axis > 2) clip_axis = 0;
        if (!std::isfinite(clip_ratio)) clip_ratio = 0.75f;
        clip_ratio = std::clamp(clip_ratio, 0.0f, 1.0f);
        if (!std::isfinite(flood_water_level)) flood_water_level = 0.0f;
    };

    // 相机与剖切参数防万向节锁/除零/非有限值归一化
    sanitize_camera_and_params();

    // 顶部 3D 视口控制栏（统一双主题设计 Token；窄视口 <= 860px 自动双行排布，保持 900x650 默认单行高度零偏移）
    const ThemePalette& pal = theme_palette(dark_mode);
    const bool compact_bar = (avail.x < 860.0f) || (avail.x < 980.0f && (clip_enabled || flood_enabled));
    const float bar_h = compact_bar ? 54.0f : 28.0f;
    ImGui::PushStyleColor(ImGuiCol_ChildBg, pal.surface_elevated);
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(6.0f, 2.0f));
    ImGui::BeginChild("##vp3d_bar", ImVec2(0.0f, bar_h), ImGuiChildFlags_Borders,
                      ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse);

    ImGui::AlignTextToFramePadding();
    ImGui::TextColored(pal.accent, "3D地形:");
    ImGui::SameLine();
    int cm = static_cast<int>(color_mode);
    if (ImGui::RadioButton("挖填着色", &cm, 0)) color_mode = ColorMode3D::CutFill;
    ImGui::SameLine();
    if (ImGui::RadioButton("高程色谱", &cm, 1)) color_mode = ColorMode3D::Elevation;
    ImGui::SameLine();
    if (ImGui::RadioButton("线框", &cm, 2)) color_mode = ColorMode3D::Wireframe;
    ImGui::SameLine();
    if (ImGui::RadioButton("排水坡度", &cm, 3)) color_mode = ColorMode3D::SlopeDrainage;
    ImGui::SameLine();
    if (ImGui::RadioButton("地貌阴影", &cm, 4)) color_mode = ColorMode3D::Hillshade;
    ImGui::SameLine();
    ImGui::Checkbox("网格线", &show_wireframe);
    ImGui::SameLine();
    ImGui::Checkbox("设计面", &show_design_plane);
    if (!compact_bar) ImGui::SameLine();
    ImGui::Checkbox("剖切", &clip_enabled);
    if (clip_enabled) {
        ImGui::SameLine();
        const char* clip_label = (clip_axis == 0) ? "X切" : ((clip_axis == 1) ? "Y切" : "Z切");
        if (ImGui::SmallButton(clip_label)) clip_axis = (clip_axis + 1) % 3;
        ImGui::SameLine();
        ImGui::SetNextItemWidth(64.0f);
        ImGui::SliderFloat("##clipr", &clip_ratio, 0.02f, 1.0f, "%.2f");
    }
    ImGui::SameLine();
    ImGui::Checkbox("洪水面", &flood_enabled);
    if (flood_enabled) {
        ImGui::SameLine();
        ImGui::SetNextItemWidth(66.0f);
        ImGui::DragFloat("##fwl", &flood_water_level, 0.2f, -500.0f, 5000.0f, "H:%.1fm");
    }
    ImGui::SameLine();
    ImGui::SetNextItemWidth(82.0f);
    ImGui::SliderFloat("高程夸张", &z_exaggeration, 1.0f, 15.0f, "%.1fx");
    ImGui::SameLine();
    if (ImGui::SmallButton("等轴测")) reset_isometric();
    ImGui::SameLine();
    if (ImGui::SmallButton("俯视")) set_top_view();
    ImGui::SameLine();
    if (ImGui::SmallButton("侧视")) set_side_view();
    ImGui::SameLine();
    const bool req_fit_long_axis = ImGui::SmallButton("适配长轴");

    ImGui::EndChild();
    ImGui::PopStyleVar();
    ImGui::PopStyleColor();

    ImVec2 canvas_p0 = ImGui::GetCursorScreenPos();
    ImVec2 canvas_sz = ImGui::GetContentRegionAvail();
    if (!is_finite_vec2(canvas_p0) || !is_finite_vec2(canvas_sz) ||
        canvas_sz.x < 40.0f || canvas_sz.y < 40.0f) {
        return;
    }
    ImVec2 canvas_p1{canvas_p0.x + canvas_sz.x, canvas_p0.y + canvas_sz.y};

    ImGui::InvisibleButton("##vp3d_canvas", canvas_sz,
                           ImGuiButtonFlags_MouseButtonLeft | ImGuiButtonFlags_MouseButtonRight | ImGuiButtonFlags_MouseButtonMiddle);
    const bool hovered = ImGui::IsItemHovered();
    const bool active = ImGui::IsItemActive();

    const float pan_limit = std::max(canvas_sz.x, canvas_sz.y) * 16.0f;
    if (active && ImGui::IsMouseDragging(ImGuiMouseButton_Left)) {
        const ImVec2 d = ImGui::GetIO().MouseDelta;
        if (is_finite_vec2(d)) {
            yaw_deg = wrap_yaw_deg(yaw_deg + d.x * 0.45f);
            const float next_pitch = pitch_deg + d.y * 0.35f;
            if (std::isfinite(next_pitch)) {
                pitch_deg = std::clamp(next_pitch, 4.0f, 89.0f);
            }
        }
    }
    if (active && (ImGui::IsMouseDragging(ImGuiMouseButton_Right) || ImGui::IsMouseDragging(ImGuiMouseButton_Middle))) {
        const ImVec2 d = ImGui::GetIO().MouseDelta;
        if (is_finite_vec2(d)) {
            const float nx = pan_px_.x + d.x;
            const float ny = pan_px_.y + d.y;
            if (std::isfinite(nx)) pan_px_.x = std::clamp(nx, -pan_limit, pan_limit);
            if (std::isfinite(ny)) pan_px_.y = std::clamp(ny, -pan_limit, pan_limit);
        }
    }
    if (hovered) {
        const float wheel = ImGui::GetIO().MouseWheel;
        if (std::isfinite(wheel) && std::abs(wheel) > 1e-4f) {
            const float clamped_wheel = std::clamp(wheel, -60.0f, 60.0f);
            const double next_zoom = static_cast<double>(zoom) * std::pow(1.12, static_cast<double>(clamped_wheel));
            if (std::isfinite(next_zoom) && next_zoom > 0.0) {
                zoom = static_cast<float>(std::clamp(next_zoom, 0.35, 4.5));
            }
        }
        if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left)) {
            reset_isometric();
        }
    }
    pan_px_.x = std::clamp(pan_px_.x, -pan_limit, pan_limit);
    pan_px_.y = std::clamp(pan_px_.y, -pan_limit, pan_limit);
    sanitize_camera_and_params();

    ImDrawList* dl = ImGui::GetWindowDrawList();
    dl->PushClipRect(canvas_p0, canvas_p1, true);

    // 统一双主题三维视口天空地平线渐变背景
    ImU32 bg_top = dark_mode ? IM_COL32(0x0B, 0x10, 0x18, 255) : IM_COL32(0xDC, 0xE6, 0xF2, 255);
    ImU32 bg_bot = dark_mode ? IM_COL32(0x13, 0x1B, 0x28, 255) : IM_COL32(0xF3, 0xF6, 0xFA, 255);
    dl->AddRectFilledMultiColor(canvas_p0, canvas_p1, bg_top, bg_top, bg_bot, bg_bot);
    dl->AddRect(canvas_p0, canvas_p1, pal.border_u32);

    if (!result || result->triangles.empty()) {
        cache_.valid = false;
        cache_.lod_active = false;
        cache_.tris.clear();
        const char* msg = "请先执行 TIN 算量以生成三维实景地形网格";
        ImVec2 ts = ImGui::CalcTextSize(msg);
        dl->AddText(ImVec2(canvas_p0.x + (canvas_sz.x - ts.x) * 0.5f,
                           canvas_p0.y + (canvas_sz.y - ts.y) * 0.5f),
                    pal.text_secondary_u32, msg);
        dl->PopClipRect();
        return;
    }

    // 复用双精度包围盒与预中心化 LOD 缓存（500k TIN 避免每帧重扫 400MB 原始三角形）
    ensure_scene_cache(*result);
    if (!cache_.has_valid_bounds) {
        const char* msg = "当前 TIN 网格缺少有效三维坐标范围";
        ImVec2 ts = ImGui::CalcTextSize(msg);
        dl->AddText(ImVec2(canvas_p0.x + (canvas_sz.x - ts.x) * 0.5f,
                           canvas_p0.y + (canvas_sz.y - ts.y) * 0.5f),
                    pal.text_secondary_u32, msg);
        dl->PopClipRect();
        return;
    }

    const double xmin = cache_.xmin;
    const double xmax = cache_.xmax;
    const double ymin = cache_.ymin;
    const double ymax = cache_.ymax;
    const double zmin = cache_.zmin;
    const double zmax = cache_.zmax;
    const double cx = cache_.cx;
    const double cy = cache_.cy;
    const double cz = cache_.cz;
    const double x_span = cache_.x_span;
    const double y_span = cache_.y_span;
    const double z_raw_span = cache_.z_raw_span;
    const double z_lo = cache_.z_lo;
    const double z_hi = cache_.z_hi;
    const double z_clip_span = cache_.z_clip_span;

    if (req_fit_long_axis) {
        fit_long_axis(x_span, y_span);
        sanitize_camera_and_params();
    }

    const double xy_span = std::max({x_span, y_span, 1e-3});
    const double z_span = std::max(z_raw_span, 1e-3);
    const double inv_xy_d = 1.65 / xy_span;

    // 相机旋转矩阵（全流程 double 精度；绕 Z 偏航 yaw，再绕 X 俯仰 pitch；奇异角严格钳制）
    const float safe_yaw_deg = wrap_yaw_deg(yaw_deg);
    const float safe_pitch_deg = std::clamp(pitch_deg, 2.0f, 89.0f);
    const float safe_zoom = std::clamp(zoom, 0.2f, 8.0f);
    const float safe_z_exag = std::clamp(z_exaggeration, 0.1f, 50.0f);
    double inv_z_d = inv_xy_d * static_cast<double>(safe_z_exag);
    // 防止单点/竖向退化地形或极端设计高差导致 Z 轴归一化尺度爆炸出视口
    if (z_clip_span > 1e-9) {
        const double max_inv_z = 5.0 / z_clip_span;
        if (inv_z_d > max_inv_z) {
            inv_z_d = max_inv_z;
        }
    }
    const double z_scale_ratio = (inv_xy_d > 0.0) ? (inv_z_d / inv_xy_d) : static_cast<double>(safe_z_exag);

    const double yaw = static_cast<double>(safe_yaw_deg) * kPi / 180.0;
    const double pitch = static_cast<double>(safe_pitch_deg) * kPi / 180.0;
    const double cyaw = std::cos(yaw), syaw = std::sin(yaw);
    const double cpitch = std::cos(pitch), spitch = std::sin(pitch);

    // 窄长铁路站场长宽比自适应视野缩放（兼顾常规方形场地居中构图与窄长站场横幅铺满）
    const double hx_n = 0.5 * x_span * inv_xy_d;
    const double hy_n = 0.5 * y_span * inv_xy_d;
    const double proj_half_x = std::max(0.18, std::abs(hx_n * cyaw) + std::abs(hy_n * syaw));
    const double proj_half_y = std::max(0.18, (std::abs(hx_n * syaw) + std::abs(hy_n * cyaw)) * spitch);
    const double min_dim = static_cast<double>(std::min(canvas_sz.x, canvas_sz.y));
    const double max_dim = static_cast<double>(std::max(canvas_sz.x, canvas_sz.y));
    const double fit_base = std::clamp(
        std::min(static_cast<double>(canvas_sz.x) / (2.0 * proj_half_x),
                 static_cast<double>(canvas_sz.y) / (2.0 * proj_half_y)) * 0.74,
        min_dim * 0.38, max_dim * 0.85);
    const double scale = fit_base * static_cast<double>(safe_zoom);
    const double center_x = static_cast<double>(canvas_p0.x) + static_cast<double>(canvas_sz.x) * 0.5 + static_cast<double>(pan_px_.x);
    const double center_y = static_cast<double>(canvas_p0.y) + static_cast<double>(canvas_sz.y) * 0.52 + static_cast<double>(pan_px_.y);

    if (!std::isfinite(scale) || !(scale > 0.0) || !std::isfinite(center_x) || !std::isfinite(center_y)) {
        dl->PopClipRect();
        return;
    }

    last_proj_.valid = true;
    last_proj_.cx = cx;
    last_proj_.cy = cy;
    last_proj_.cz = cz;
    last_proj_.inv_xy = inv_xy_d;
    last_proj_.inv_z = inv_z_d;
    last_proj_.cyaw = cyaw;
    last_proj_.syaw = syaw;
    last_proj_.cpitch = cpitch;
    last_proj_.spitch = spitch;
    last_proj_.scale = scale;
    last_proj_.center_x = center_x;
    last_proj_.center_y = center_y;

    auto to_norm_rel = [&](double rx, double ry, double rz) noexcept -> Vec3d {
        return {rx * inv_xy_d, ry * inv_xy_d, rz * inv_z_d};
    };

    auto to_norm = [&](double wx, double wy, double wz) noexcept -> Vec3d {
        return {(wx - cx) * inv_xy_d, (wy - cy) * inv_xy_d, (wz - cz) * inv_z_d};
    };

    auto project_pt = [&](const Vec3d& p, double& out_depth) noexcept -> ImVec2 {
        double sx = 0.0, sy = 0.0;
        if (!project_norm_raw(p, cyaw, syaw, cpitch, spitch, scale, center_x, center_y, sx, sy, out_depth) ||
            std::abs(sx) > 1e6 || std::abs(sy) > 1e6) {
            out_depth = std::numeric_limits<double>::quiet_NaN();
            return ImVec2(std::numeric_limits<float>::quiet_NaN(),
                          std::numeric_limits<float>::quiet_NaN());
        }
        return ImVec2(static_cast<float>(sx), static_cast<float>(sy));
    };

    auto project_only = [&](const Vec3d& p) noexcept -> ImVec2 {
        double unused_depth = 0.0;
        return project_pt(p, unused_depth);
    };

    const double clip_box_x0 = static_cast<double>(canvas_p0.x) - 16.0;
    const double clip_box_y0 = static_cast<double>(canvas_p0.y) - 16.0;
    const double clip_box_x1 = static_cast<double>(canvas_p1.x) + 16.0;
    const double clip_box_y1 = static_cast<double>(canvas_p1.y) + 16.0;

    auto add_clipped_line = [&](const Vec3d& p0, const Vec3d& p1, ImU32 col, float thickness) {
        double x0 = 0.0, y0 = 0.0, d0 = 0.0;
        double x1 = 0.0, y1 = 0.0, d1 = 0.0;
        if (!project_norm_raw(p0, cyaw, syaw, cpitch, spitch, scale, center_x, center_y, x0, y0, d0) ||
            !project_norm_raw(p1, cyaw, syaw, cpitch, spitch, scale, center_x, center_y, x1, y1, d1)) {
            return;
        }
        if (clip_segment_2d(x0, y0, x1, y1, clip_box_x0, clip_box_y0, clip_box_x1, clip_box_y1)) {
            dl->AddLine(ImVec2(static_cast<float>(x0), static_cast<float>(y0)),
                        ImVec2(static_cast<float>(x1), static_cast<float>(y1)),
                        col, thickness);
        }
    };

    // 单点/共线零面积退化地形安全渲染，不除零、不堆叠零长度坐标轴
    if (cache_.tris.empty()) {
        const ImVec2 sc = project_only({0.0, 0.0, 0.0});
        if (is_finite_vec2(sc)) {
            dl->AddCircleFilled(sc, 5.0f, pal.accent_u32);
            dl->AddCircle(sc, 9.0f, pal.hud_border_u32, 16, 1.5f);
        }
        const char* msg = "当前 TIN 网格为退化/单点地形，无有效三维三角面片";
        ImVec2 ts = ImGui::CalcTextSize(msg);
        dl->AddText(ImVec2(canvas_p0.x + (canvas_sz.x - ts.x) * 0.5f,
                           canvas_p0.y + (canvas_sz.y - ts.y) * 0.5f + 22.0f),
                    pal.text_secondary_u32, msg);
        dl->PopClipRect();
        return;
    }

    const Vec3d light_dir = normalize3d({0.45, -0.55, 0.72});

    // 16位 ImDrawIdx（如无头测试或未启用 VtxOffset 的后端）硬顶点预算控制，杜绝 65536 顶点溢出崩溃
    const bool need_16bit_cap = (sizeof(ImDrawIdx) == 2) &&
                                ((dl->Flags & ImDrawListFlags_AllowVtxOffset) == 0);
    bool draw_tin_wire = show_wireframe || (color_mode == ColorMode3D::Wireframe);
    size_t max_render_tris = 36000;
    int mesh_vtx_hard_limit = std::numeric_limits<int>::max();
    int overlay_vtx_hard_limit = std::numeric_limits<int>::max();
    if (need_16bit_cap) {
        mesh_vtx_hard_limit = 56000;
        overlay_vtx_hard_limit = 61500;
        const int avail_vtx = std::max(0, mesh_vtx_hard_limit - dl->VtxBuffer.Size);
        const int tin_vtx_budget = std::max(0, avail_vtx - 3500);
        if (color_mode == ColorMode3D::Wireframe) {
            max_render_tris = std::max<size_t>(1, static_cast<size_t>(tin_vtx_budget / 12));
        } else {
            if (draw_tin_wire &&
                cache_.tris.size() > static_cast<size_t>(tin_vtx_budget / 15)) {
                // 密集网格在 16 位索引下自动关闭重叠暗线框，以 3 顶点/面完整渲染全部着色三角面
                draw_tin_wire = false;
            }
            const int vtx_per_tri = draw_tin_wire ? 15 : 3;
            max_render_tris = std::max<size_t>(1, static_cast<size_t>(tin_vtx_budget / vtx_per_tri));
        }
    }

    const size_t total_cached = cache_.tris.size();
    const size_t render_count = std::min(total_cached, max_render_tris);
    const size_t expected_tris = render_count + 256;
    draw_list_.clear();
    sort_keys_.clear();
    if (draw_list_.capacity() > 262144 && expected_tris < 32768) {
        draw_list_.shrink_to_fit();
        sort_keys_.shrink_to_fit();
        sort_scratch_.shrink_to_fit();
    }
    if (draw_list_.capacity() < expected_tris) {
        draw_list_.reserve(expected_tris);
        sort_keys_.reserve(expected_tris);
    }

    auto push_projected_tri = [&](const Vec3d& a, const Vec3d& b, const Vec3d& c,
                                  ImU32 fill_col, ImU32 line_col, std::uint32_t tri_idx) {
        double d0 = 0.0, d1 = 0.0, d2 = 0.0;
        const ImVec2 s0 = project_pt(a, d0);
        const ImVec2 s1 = project_pt(b, d1);
        const ImVec2 s2 = project_pt(c, d2);
        const double depth = (d0 + d1 + d2) * (1.0 / 3.0);
        if (!std::isfinite(depth) || !is_finite_vec2(s0) || !is_finite_vec2(s1) || !is_finite_vec2(s2)) {
            return;
        }
        // 屏幕视口 AABB 与零面积点坍缩快速剔除
        const float min_x = std::min({s0.x, s1.x, s2.x});
        const float max_x = std::max({s0.x, s1.x, s2.x});
        const float min_y = std::min({s0.y, s1.y, s2.y});
        const float max_y = std::max({s0.y, s1.y, s2.y});
        if (max_x < canvas_p0.x || min_x > canvas_p1.x ||
            max_y < canvas_p0.y || min_y > canvas_p1.y) {
            return;
        }
        if ((max_x - min_x) < 1e-4f && (max_y - min_y) < 1e-4f) {
            return;
        }
        const std::uint32_t idx = static_cast<std::uint32_t>(draw_list_.size());
        const float depth_f = static_cast<float>(std::clamp(depth, -1e30, 1e30));
        draw_list_.push_back(DrawTri{s0, s1, s2, fill_col, line_col, tri_idx});
        sort_keys_.push_back(SortEntry{float_to_sortable_u32(depth_f), idx});
    };

    // 1. 实测地形 TIN 三角面片（基于预中心化双精度缓存 + 水密 LOD，支持 X/Y/Z 双精度半空间剖切）
    const int safe_clip_axis = (clip_axis >= 0 && clip_axis <= 2) ? clip_axis : 0;
    const float safe_clip_ratio = std::clamp(clip_ratio, 0.0f, 1.0f);
    const bool clip_active = clip_enabled && (safe_clip_ratio < 1.0f - 1e-6f);

    double clip_rel_cutoff = 0.0;
    double clip_cutoff = 0.0;
    double world_clip_eps = 1e-9;
    if (safe_clip_axis == 0) {
        clip_rel_cutoff = x_span * (static_cast<double>(safe_clip_ratio) - 0.5);
        clip_cutoff = cx + clip_rel_cutoff;
        world_clip_eps = std::max(x_span * 1e-6, 1e-9);
    } else if (safe_clip_axis == 1) {
        clip_rel_cutoff = y_span * (static_cast<double>(safe_clip_ratio) - 0.5);
        clip_cutoff = cy + clip_rel_cutoff;
        world_clip_eps = std::max(y_span * 1e-6, 1e-9);
    } else {
        clip_rel_cutoff = z_clip_span * (static_cast<double>(safe_clip_ratio) - 0.5);
        clip_cutoff = cz + clip_rel_cutoff;
        world_clip_eps = std::max(z_clip_span * 1e-6, 1e-9);
    }
    const double clip_rel_cutoff_hi = clip_rel_cutoff + world_clip_eps;
    const double clip_cutoff_hi = clip_cutoff + world_clip_eps;
    const double clip_norm_eff = (safe_clip_axis == 0 || safe_clip_axis == 1)
        ? (clip_rel_cutoff_hi * inv_xy_d)
        : (clip_rel_cutoff_hi * inv_z_d);

    const ImU32 cutfill_line_col = dark_mode ? IM_COL32(0x14, 0x18, 0x20, 110) : IM_COL32(0x30, 0x3A, 0x48, 95);
    const ImU32 wire_line_col = dark_mode ? IM_COL32(0x49, 0x9C, 0x6F, 185) : IM_COL32(0x0E, 0x7A, 0x54, 195);
    const bool need_shading = (color_mode != ColorMode3D::Wireframe);

    for (size_t k = 0; k < render_count; ++k) {
        const size_t ci = (render_count == total_cached) ? k : ((k * total_cached) / render_count);
        const CachedTri& ct = cache_.tris[ci];

        bool needs_clip = false;
        if (clip_active) {
            const double k0 = (safe_clip_axis == 0) ? ct.rx0 : ((safe_clip_axis == 1) ? ct.ry0 : ct.rz0);
            const double k1 = (safe_clip_axis == 0) ? ct.rx1 : ((safe_clip_axis == 1) ? ct.ry1 : ct.rz1);
            const double k2 = (safe_clip_axis == 0) ? ct.rx2 : ((safe_clip_axis == 1) ? ct.ry2 : ct.rz2);
            const bool in0 = (k0 <= clip_rel_cutoff_hi);
            const bool in1 = (k1 <= clip_rel_cutoff_hi);
            const bool in2 = (k2 <= clip_rel_cutoff_hi);
            if (!in0 && !in1 && !in2) continue;
            needs_clip = !(in0 && in1 && in2);
        }

        const Vec3d v0 = to_norm_rel(ct.rx0, ct.ry0, ct.rz0);
        const Vec3d v1 = to_norm_rel(ct.rx1, ct.ry1, ct.rz1);
        const Vec3d v2 = to_norm_rel(ct.rx2, ct.ry2, ct.rz2);

        ImU32 fill_col = 0;
        ImU32 line_col = wire_line_col;

        if (need_shading) {
            const Vec3d n = normalize3d({
                static_cast<double>(ct.wnx) * z_scale_ratio,
                static_cast<double>(ct.wny) * z_scale_ratio,
                static_cast<double>(ct.wnz)
            });
            const float ndotl = static_cast<float>(std::max(0.0, dot3d(n, light_dir)));
            const float lambert = 0.46f + 0.54f * ndotl;

            if (color_mode == ColorMode3D::CutFill) {
                if (ct.cf_class == 2u) {
                    fill_col = shade_rgb(0xF5, 0x9E, 0x0B, lambert, 240);
                } else if (ct.cf_class == 1u) {
                    fill_col = shade_rgb(0xEF, 0x53, 0x50, lambert, 242);
                } else {
                    fill_col = shade_rgb(0x29, 0xB6, 0xF6, lambert, 242);
                }
                line_col = cutfill_line_col;
            } else if (color_mode == ColorMode3D::Elevation) {
                int r = 0, g = 0, b = 0;
                hypsometric_rgb(ct.elev_frac, r, g, b);
                fill_col = shade_rgb(r, g, b, lambert, 245);
                line_col = IM_COL32(0x10, 0x15, 0x1D, 85);
            } else if (color_mode == ColorMode3D::SlopeDrainage) {
                const double slope_pct = static_cast<double>(ct.slope_pct);
                if (slope_pct < 0.3) {
                    fill_col = shade_rgb(0x4E, 0x8E, 0xC2, lambert, 245); // 平缓易积水区
                } else if (slope_pct < 5.0) {
                    fill_col = shade_rgb(0x49, 0x9C, 0x6F, lambert, 242); // 良好排水缓坡
                } else if (slope_pct < 15.0) {
                    fill_col = shade_rgb(0xCC, 0x96, 0x3E, lambert, 242); // 中陡坡
                } else {
                    fill_col = shade_rgb(0xC4, 0x57, 0x46, lambert, 245); // 陡坎/冲刷风险区
                }
                line_col = IM_COL32(0x10, 0x15, 0x1D, 90);
            } else {
                // 制图三维地貌阴影渲染 (Swiss Cartographic Hillshade)
                const float hill = 0.28f + 0.72f * ndotl;
                fill_col = shade_rgb(0xC2, 0xBE, 0xB2, hill, 246);
                line_col = IM_COL32(0x28, 0x2C, 0x34, 48);
            }
        }

        if (!needs_clip) {
            push_projected_tri(v0, v1, v2, fill_col, line_col, ct.tri_idx);
        } else {
            Vec3d poly[4];
            const int cnt = clip_tri_halfspace(v0, v1, v2, safe_clip_axis, clip_norm_eff, poly);
            if (cnt >= 3) {
                push_projected_tri(poly[0], poly[1], poly[2], fill_col, line_col, ct.tri_idx);
                if (cnt == 4) {
                    push_projected_tri(poly[0], poly[2], poly[3], fill_col, line_col, ct.tri_idx);
                }
            }
        }
    }

    // 2. 半透明设计基准面（仅平场/斜面模式渲染平滑格网，并同步响应 X/Y/Z 剖切）
    if (show_design_plane && !result->is_compare && x_span > 1e-9 && y_span > 1e-9) {
        const double dx_max = (clip_active && safe_clip_axis == 0) ? std::min(xmax, clip_cutoff) : xmax;
        const double dy_max = (clip_active && safe_clip_axis == 1) ? std::min(ymax, clip_cutoff) : ymax;
        if (dx_max > xmin + 1e-9 && dy_max > ymin + 1e-9) {
            const int gx = 10, gy = 10;
            const ImU32 dfill = dark_mode ? IM_COL32(0x38, 0xBD, 0xF8, 48) : IM_COL32(0x02, 0x84, 0xC7, 45);
            const ImU32 dline = dark_mode ? IM_COL32(0x7D, 0xD3, 0xFC, 130) : IM_COL32(0x03, 0x69, 0xA1, 140);
            const bool clip_design_z = (clip_active && safe_clip_axis == 2);
            auto design_z_at = [&](double x, double y) noexcept -> double {
                if (project.settings.design_mode == DesignMode::Plane) {
                    return project.settings.design_plane.elevation(x, y);
                }
                return project.settings.design_elevation;
            };
            auto emit_design_tri = [&](const Vec3d& a, const Vec3d& b, const Vec3d& c) {
                if (!clip_design_z) {
                    push_projected_tri(a, b, c, dfill, dline, kDesignTriIdx);
                    return;
                }
                Vec3d poly[4];
                const int cnt = clip_tri_halfspace(a, b, c, 2, clip_norm_eff, poly);
                if (cnt >= 3) {
                    push_projected_tri(poly[0], poly[1], poly[2], dfill, dline, kDesignTriIdx);
                    if (cnt == 4) {
                        push_projected_tri(poly[0], poly[2], poly[3], dfill, dline, kDesignTriIdx);
                    }
                }
            };
            for (int iy = 0; iy < gy; ++iy) {
                const double y0 = ymin + (dy_max - ymin) * iy / gy;
                const double y1 = ymin + (dy_max - ymin) * (iy + 1) / gy;
                for (int ix = 0; ix < gx; ++ix) {
                    const double x0 = xmin + (dx_max - xmin) * ix / gx;
                    const double x1 = xmin + (dx_max - xmin) * (ix + 1) / gx;
                    const double z00 = design_z_at(x0, y0);
                    const double z10 = design_z_at(x1, y0);
                    const double z11 = design_z_at(x1, y1);
                    const double z01 = design_z_at(x0, y1);
                    if (!std::isfinite(z00) || !std::isfinite(z10) || !std::isfinite(z11) || !std::isfinite(z01)) {
                        continue;
                    }
                    const Vec3d p00 = to_norm(x0, y0, z00);
                    const Vec3d p10 = to_norm(x1, y0, z10);
                    const Vec3d p11 = to_norm(x1, y1, z11);
                    const Vec3d p01 = to_norm(x0, y1, z01);
                    emit_design_tri(p00, p10, p11);
                    emit_design_tri(p00, p11, p01);
                }
            }
        }
    }

    // 画家算法由远及近稳定基数排序渲染（关闭填面 AA 羽化以消除相邻面缝隙并减半顶点数、减少 7 倍索引数）
    sort_draw_indices();

    const ImDrawListFlags saved_dl_flags = dl->Flags;
    dl->Flags = saved_dl_flags & ~ImDrawListFlags_AntiAliasedFill;
    for (const auto& se : sort_keys_) {
        if (need_16bit_cap && dl->VtxBuffer.Size + 24 >= mesh_vtx_hard_limit) {
            break;
        }
        const auto& dt = draw_list_[se.idx];
        if (dt.fill_col != 0) {
            dl->AddTriangleFilled(dt.s0, dt.s1, dt.s2, dt.fill_col);
        }
        if (dt.tri_idx == kDesignTriIdx) {
            dl->AddLine(dt.s0, dt.s1, dt.line_col, 1.0f);
            dl->AddLine(dt.s1, dt.s2, dt.line_col, 1.0f);
        } else {
            if (draw_tin_wire) {
                dl->AddTriangle(dt.s0, dt.s1, dt.s2, dt.line_col, 1.0f);
            }
            ++last_rendered_tris_;
        }
    }
    dl->Flags = saved_dl_flags;

    // 2a. X/Y/Z 实时剖切指示平面（叠加于地形网格之上，平场 z_min==z_max 时保持可见厚度）
    if (clip_enabled) {
        const double min_z_vis = (inv_z_d > 1e-12) ? (0.06 / inv_z_d) : 0.0;
        const double z_pad = std::max(0.05 * z_span, min_z_vis);
        const double zb = z_lo - z_pad;
        const double zt = z_hi + z_pad;
        Vec3d c0, c1, c2, c3;
        if (safe_clip_axis == 0) {
            c0 = to_norm(clip_cutoff, ymin, zb);
            c1 = to_norm(clip_cutoff, ymax, zb);
            c2 = to_norm(clip_cutoff, ymax, zt);
            c3 = to_norm(clip_cutoff, ymin, zt);
        } else if (safe_clip_axis == 1) {
            c0 = to_norm(xmin, clip_cutoff, zb);
            c1 = to_norm(xmax, clip_cutoff, zb);
            c2 = to_norm(xmax, clip_cutoff, zt);
            c3 = to_norm(xmin, clip_cutoff, zt);
        } else {
            c0 = to_norm(xmin, ymin, clip_cutoff);
            c1 = to_norm(xmax, ymin, clip_cutoff);
            c2 = to_norm(xmax, ymax, clip_cutoff);
            c3 = to_norm(xmin, ymax, clip_cutoff);
        }
        const ImVec2 sc0 = project_only(c0);
        const ImVec2 sc1 = project_only(c1);
        const ImVec2 sc2 = project_only(c2);
        const ImVec2 sc3 = project_only(c3);
        if (is_finite_vec2(sc0) && is_finite_vec2(sc1) && is_finite_vec2(sc2) && is_finite_vec2(sc3)) {
            dl->AddQuadFilled(sc0, sc1, sc2, sc3, IM_COL32(0xE0, 0x9F, 0x3E, 22));
            dl->AddQuad(sc0, sc1, sc2, sc3, IM_COL32(0xE0, 0x9F, 0x3E, 220), 1.8f);
        }
    }

    // 2b. 三维视口悬停三角面拾取与工程浮窗
    if (hovered) {
        const ImVec2 mp = ImGui::GetIO().MousePos;
        if (is_finite_vec2(mp)) {
            auto in_tri_2d = [](ImVec2 p, ImVec2 a, ImVec2 b, ImVec2 c) noexcept -> bool {
                const float min_x = std::min({a.x, b.x, c.x});
                const float max_x = std::max({a.x, b.x, c.x});
                if (p.x < min_x || p.x > max_x) return false;
                const float min_y = std::min({a.y, b.y, c.y});
                const float max_y = std::max({a.y, b.y, c.y});
                if (p.y < min_y || p.y > max_y) return false;
                const float area2 = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
                if (std::abs(area2) < 1e-4f) return false;
                const float c1 = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
                const float c2 = (c.x - b.x) * (p.y - b.y) - (c.y - b.y) * (p.x - b.x);
                const float c3 = (a.x - c.x) * (p.y - c.y) - (a.y - c.y) * (p.x - c.x);
                const bool has_neg = (c1 < 0.0f) || (c2 < 0.0f) || (c3 < 0.0f);
                const bool has_pos = (c1 > 0.0f) || (c2 > 0.0f) || (c3 > 0.0f);
                return !(has_neg && has_pos);
            };
            for (size_t idx = sort_keys_.size(); idx-- > 0;) {
                const auto& dt = draw_list_[sort_keys_[idx].idx];
                if (dt.tri_idx == kDesignTriIdx || dt.tri_idx >= result->triangles.size()) continue;
                if (in_tri_2d(mp, dt.s0, dt.s1, dt.s2)) {
                    const auto& t = result->triangles[dt.tri_idx];
                    hovered_tri_id_ = t.id;
                    dl->AddTriangleFilled(dt.s0, dt.s1, dt.s2, IM_COL32(0xFF, 0xFF, 0xFF, 38));
                    dl->AddTriangle(dt.s0, dt.s1, dt.s2, IM_COL32(0xE6, 0xB8, 0x4C, 255), 2.5f);
                    const double avg_nat = (t.p0.z + t.p1.z + t.p2.z) / 3.0;
                    const bool valid_des = std::isfinite(t.p0.design_z) &&
                                           std::isfinite(t.p1.design_z) &&
                                           std::isfinite(t.p2.design_z);
                    const double avg_des = valid_des
                        ? ((t.p0.design_z + t.p1.design_z + t.p2.design_z) / 3.0)
                        : avg_nat;
                    const double safe_area = std::isfinite(t.area) ? t.area : 0.0;
                    const double safe_cut = std::isfinite(t.cut_volume) ? t.cut_volume : 0.0;
                    const double safe_fill = std::isfinite(t.fill_volume) ? t.fill_volume : 0.0;
                    const double slope_pct = compute_triangle_slope_pct(t);
                    ImGui::BeginTooltip();
                    ImGui::TextColored(rgba(0xE6, 0xB8, 0x4C), "3D 三角面 Δ#%d%s",
                                       t.id, t.is_mixed ? " [挖填混合]" : "");
                    ImGui::Text("面积: %.2f m²  |  局部坡度: %.1f%%", safe_area, slope_pct);
                    ImGui::Text("原地面均高: %.2f m  |  设计均高: %.2f m  (高差 %+.2f m)",
                                avg_nat, avg_des, avg_nat - avg_des);
                    ImGui::Text("块挖方: %.2f m³  |  块填方: %.2f m³", safe_cut, safe_fill);
                    ImGui::EndTooltip();
                    break;
                }
            }
        }
    }

    auto has_overlay_vtx_budget = [&]() noexcept -> bool {
        return !need_16bit_cap || (dl->VtxBuffer.Size + 32 < overlay_vtx_hard_limit);
    };

    // 2c. 三维工程专题叠层：土方调配弧线 / 线性廊道中心线与坡脚线 / 多级放坡基坑立体开挖框
    if (haul && !haul->flows.empty() && has_overlay_vtx_budget()) {
        const ImU32 hcol = IM_COL32(0xCC, 0xA0, 0x3E, 235);
        const size_t draw_cnt = std::min<size_t>(haul->flows.size(), 12);
        for (size_t i = 0; i < draw_cnt && has_overlay_vtx_budget(); ++i) {
            const auto& fl = haul->flows[i];
            const XY fallback_pts[2] = {fl.from_xy, fl.to_xy};
            const bool has_path = (fl.path.size() >= 2);
            const XY* wpts = has_path ? fl.path.data() : fallback_pts;
            const size_t npts = has_path ? fl.path.size() : 2;
            const size_t pstep = std::max<size_t>(1, (npts + 511) / 512);
            for (size_t k = 0; k + 1 < npts && has_overlay_vtx_budget(); k += pstep) {
                const size_t kn = std::min(k + pstep, npts - 1);
                if (!is_finite_xy(wpts[k].x, wpts[k].y) || !is_finite_xy(wpts[kn].x, wpts[kn].y)) {
                    continue;
                }
                const double arch0 = (k > 0) ? 0.8 : 0.35;
                const double arch1 = (kn < npts - 1) ? 0.8 : 0.35;
                add_clipped_line(to_norm_rel(wpts[k].x - cx, wpts[k].y - cy, arch0),
                                 to_norm_rel(wpts[kn].x - cx, wpts[kn].y - cy, arch1),
                                 hcol, 2.0f);
            }
        }
    }
    if (corridor && corridor->stations.size() >= 2 && has_overlay_vtx_budget()) {
        const ImU32 ccol = IM_COL32(0xD6, 0x9E, 0x36, 245);
        const ImU32 dcol = IM_COL32(0x5D, 0xA6, 0x9D, 210);
        const size_t nst = corridor->stations.size();
        const size_t st_step = std::max<size_t>(1, (nst + 1023) / 1024);
        for (size_t i = 0; i + 1 < nst && has_overlay_vtx_budget(); i += st_step) {
            const size_t in = std::min(i + st_step, nst - 1);
            const auto& s0 = corridor->stations[i];
            const auto& s1 = corridor->stations[in];
            if (is_finite_pt(s0.center.x, s0.center.y, s0.design_z) &&
                is_finite_pt(s1.center.x, s1.center.y, s1.design_z)) {
                add_clipped_line(to_norm(s0.center.x, s0.center.y, s0.design_z),
                                 to_norm(s1.center.x, s1.center.y, s1.design_z),
                                 ccol, 2.6f);
            }
            if (is_finite_pt(s0.left_daylight.x, s0.left_daylight.y, s0.ground_z) &&
                is_finite_pt(s1.left_daylight.x, s1.left_daylight.y, s1.ground_z)) {
                add_clipped_line(to_norm(s0.left_daylight.x, s0.left_daylight.y, s0.ground_z),
                                 to_norm(s1.left_daylight.x, s1.left_daylight.y, s1.ground_z),
                                 dcol, 1.5f);
            }
            if (is_finite_pt(s0.right_daylight.x, s0.right_daylight.y, s0.ground_z) &&
                is_finite_pt(s1.right_daylight.x, s1.right_daylight.y, s1.ground_z)) {
                add_clipped_line(to_norm(s0.right_daylight.x, s0.right_daylight.y, s0.ground_z),
                                 to_norm(s1.right_daylight.x, s1.right_daylight.y, s1.ground_z),
                                 dcol, 1.5f);
            }
        }
    }
    if (pit && pit->bottom_ring.size() >= 3 && std::isfinite(pit->avg_depth) && has_overlay_vtx_budget()) {
        const ImU32 pb_col = IM_COL32(0xCF, 0x6E, 0x45, 245);
        const ImU32 pt_col = IM_COL32(0xD6, 0x9E, 0x36, 220);
        const size_t nb = pit->bottom_ring.size();
        const double pit_bot_z = zmax - pit->avg_depth;
        const bool has_top = (pit->top_ring.size() == nb);
        if (std::isfinite(pit_bot_z)) {
            for (size_t i = 0; i < nb && has_overlay_vtx_budget(); ++i) {
                const auto& a = pit->bottom_ring[i];
                const auto& b = pit->bottom_ring[(i + 1) % nb];
                if (!is_finite_xy(a.x, a.y) || !is_finite_xy(b.x, b.y)) continue;
                const Vec3d ba = to_norm(a.x, a.y, pit_bot_z);
                const Vec3d bb = to_norm(b.x, b.y, pit_bot_z);
                add_clipped_line(ba, bb, pb_col, 2.4f);
                if (has_top) {
                    const auto& ta = pit->top_ring[i];
                    const auto& tb = pit->top_ring[(i + 1) % nb];
                    if (!is_finite_xy(ta.x, ta.y) || !is_finite_xy(tb.x, tb.y)) continue;
                    const Vec3d nta = to_norm(ta.x, ta.y, zmax);
                    const Vec3d ntb = to_norm(tb.x, tb.y, zmax);
                    add_clipped_line(nta, ntb, pt_col, 1.8f);
                    add_clipped_line(ba, nta, pt_col, 1.3f);
                }
            }
        }
    }
    if ((flood_enabled || (flood && std::isfinite(flood->flooded_area_m2) && flood->flooded_area_m2 > 0.0)) &&
        has_overlay_vtx_budget()) {
        const bool has_custom_wl = std::isfinite(flood_water_level) && (std::abs(flood_water_level) > 1e-4f);
        double wl = zmin + 0.45 * z_raw_span;
        if (has_custom_wl) {
            wl = static_cast<double>(flood_water_level);
        } else if (flood != nullptr && std::isfinite(flood->water_level_m)) {
            wl = flood->water_level_m;
        }
        const double fx_max = (clip_active && safe_clip_axis == 0) ? std::min(xmax, clip_cutoff) : xmax;
        const double fy_max = (clip_active && safe_clip_axis == 1) ? std::min(ymax, clip_cutoff) : ymax;
        const bool flood_z_visible = !(clip_active && safe_clip_axis == 2 && wl > clip_cutoff_hi);
        if (std::isfinite(wl) && flood_z_visible && fx_max >= xmin && fy_max >= ymin) {
            const ImVec2 w0 = project_only(to_norm(xmin, ymin, wl));
            const ImVec2 w1 = project_only(to_norm(fx_max, ymin, wl));
            const ImVec2 w2 = project_only(to_norm(fx_max, fy_max, wl));
            const ImVec2 w3 = project_only(to_norm(xmin, fy_max, wl));
            if (is_finite_vec2(w0) && is_finite_vec2(w1) && is_finite_vec2(w2) && is_finite_vec2(w3)) {
                dl->AddQuadFilled(w0, w1, w2, w3, IM_COL32(0x0E, 0xA5, 0xE9, 76));
                dl->AddQuad(w0, w1, w2, w3, IM_COL32(0x38, 0xBD, 0xF8, 225), 1.6f);
            }
            if (flood && !flood->shoreline_segments.empty()) {
                const ImU32 sh_col = IM_COL32(0x67, 0xE8, 0xF9, 240);
                const size_t nsh = flood->shoreline_segments.size();
                const size_t sh_step = std::max<size_t>(1, (nsh + 1999) / 2000);
                for (size_t si = 0; si < nsh && has_overlay_vtx_budget(); si += sh_step) {
                    const auto& sg = flood->shoreline_segments[si];
                    if (!is_finite_xy(sg.first.x, sg.first.y) || !is_finite_xy(sg.second.x, sg.second.y)) {
                        continue;
                    }
                    if (clip_active) {
                        if (safe_clip_axis == 0 && sg.first.x > clip_cutoff_hi && sg.second.x > clip_cutoff_hi) continue;
                        if (safe_clip_axis == 1 && sg.first.y > clip_cutoff_hi && sg.second.y > clip_cutoff_hi) continue;
                    }
                    add_clipped_line(to_norm(sg.first.x, sg.first.y, wl),
                                     to_norm(sg.second.x, sg.second.y, wl),
                                     sh_col, 1.8f);
                }
            }
        }
    }

    // 3. 三维坐标包络轴框与高程标尺（退化平场 z_min==z_max 时 Z 轴仍保持可见标尺高度）
    if (show_axes && (x_span > 1e-9 || y_span > 1e-9)) {
        const double z_axis_min_h = (inv_z_d > 1e-12) ? (0.28 / inv_z_d) : 0.0;
        const double z_axis_top = std::max(z_hi, z_lo + z_axis_min_h);
        const Vec3d no = to_norm(xmin, ymin, z_lo);
        const Vec3d nax = to_norm(xmax, ymin, z_lo);
        const Vec3d nay = to_norm(xmin, ymax, z_lo);
        const Vec3d naz = to_norm(xmin, ymin, z_axis_top);

        add_clipped_line(no, nax, IM_COL32(0xF8, 0x71, 0x71, 220), 1.8f);
        add_clipped_line(no, nay, IM_COL32(0x4A, 0xDE, 0x80, 220), 1.8f);
        add_clipped_line(no, naz, IM_COL32(0x60, 0xA5, 0xFA, 220), 1.8f);

        const ImVec2 ax = project_only(nax);
        const ImVec2 ay = project_only(nay);
        const ImVec2 az = project_only(naz);
        if (is_finite_vec2(ax)) {
            dl->AddText(ImVec2(ax.x + 4.0f, ax.y - 8.0f), IM_COL32(0xF8, 0x71, 0x71, 240), "X(东)");
        }
        if (is_finite_vec2(ay)) {
            dl->AddText(ImVec2(ay.x + 4.0f, ay.y - 8.0f), IM_COL32(0x4A, 0xDE, 0x80, 240), "Y(北)");
        }
        if (is_finite_vec2(az)) {
            char zbuf[96];
            std::snprintf(zbuf, sizeof(zbuf), "Z(%.1f~%.1fm)", zmin, zmax);
            dl->AddText(ImVec2(az.x + 4.0f, az.y - 12.0f), IM_COL32(0x60, 0xA5, 0xFA, 240), zbuf);
        }
    }

    // 4. 三维异常点与自适应补测推荐竖向靶标针
    double pin_lift = std::max(0.5, z_span * 0.14);
    if (inv_z_d > 1e-12) {
        pin_lift = std::clamp(pin_lift * inv_z_d, 0.06, 0.35) / inv_z_d;
    }
    if (health && !health->anomalies.empty() && has_overlay_vtx_budget()) {
        const ImU32 acol = IM_COL32(0xEF, 0x44, 0x44, 245);
        const size_t max_pins = std::min<size_t>(health->anomalies.size(), 256);
        for (size_t i = 0; i < max_pins && has_overlay_vtx_budget(); ++i) {
            const auto& a = health->anomalies[i];
            if (!is_finite_pt(a.x, a.y, a.z)) continue;
            const Vec3d nb = to_norm(a.x, a.y, a.z);
            const Vec3d nt = to_norm(a.x, a.y, a.z + pin_lift);
            const ImVec2 tip = project_only(nt);
            add_clipped_line(nb, nt, acol, 2.0f);
            if (is_finite_vec2(tip) &&
                tip.x >= canvas_p0.x - 16.0f && tip.x <= canvas_p1.x + 16.0f &&
                tip.y >= canvas_p0.y - 16.0f && tip.y <= canvas_p1.y + 16.0f) {
                dl->AddCircleFilled(tip, 4.5f, acol);
                dl->AddText(ImVec2(tip.x + 6.0f, tip.y - 7.0f), acol, a.point_id.c_str());
            }
        }
    }
    if (uncertainty && !uncertainty->recommendations.empty() && has_overlay_vtx_budget()) {
        const ImU32 rcol = IM_COL32(0xE8, 0x79, 0xF9, 245);
        const size_t max_recs = std::min<size_t>(uncertainty->recommendations.size(), 256);
        for (size_t i = 0; i < max_recs && has_overlay_vtx_budget(); ++i) {
            const auto& r = uncertainty->recommendations[i];
            if (!is_finite_pt(r.x, r.y, r.estimated_z)) continue;
            const Vec3d nb = to_norm(r.x, r.y, r.estimated_z);
            const Vec3d nt = to_norm(r.x, r.y, r.estimated_z + pin_lift);
            const ImVec2 tip = project_only(nt);
            add_clipped_line(nb, nt, rcol, 1.8f);
            if (is_finite_vec2(tip) &&
                tip.x >= canvas_p0.x - 16.0f && tip.x <= canvas_p1.x + 16.0f &&
                tip.y >= canvas_p0.y - 16.0f && tip.y <= canvas_p1.y + 16.0f) {
                dl->AddCircle(tip, 4.5f, rcol, 12, 1.8f);
                char rb[24];
                std::snprintf(rb, sizeof(rb), "#%d", r.rank);
                dl->AddText(ImVec2(tip.x + 6.0f, tip.y - 7.0f), rcol, rb);
            }
        }
    }
    if (multi_bench && multi_bench->bench_count >= 2 &&
        multi_bench->benches.size() >= 2 && !multi_bench->dividers.empty() &&
        has_overlay_vtx_budget()) {
        const ImU32 scol = IM_COL32(0xFA, 0xCC, 0x15, 245);
        const size_t max_div = std::min(multi_bench->dividers.size(), multi_bench->benches.size() - 1);
        for (size_t i = 0; i < max_div && has_overlay_vtx_budget(); ++i) {
            const auto& dv = multi_bench->dividers[i];
            const double zref = multi_bench->benches[i].elevation * 0.5 +
                                multi_bench->benches[i + 1].elevation * 0.5;
            if (!is_finite_pt(dv.start.x, dv.start.y, zref) || !is_finite_pt(dv.end.x, dv.end.y, zref)) {
                continue;
            }
            add_clipped_line(to_norm(dv.start.x, dv.start.y, zref),
                             to_norm(dv.end.x, dv.end.y, zref),
                             scol, 2.8f);
        }
    }

    // 5. 右上角毛玻璃三维着色模式自适应图例（完整覆盖 5 种 ColorMode3D，窄短视口自动避让左下 HUD）
    if (canvas_sz.x >= 220.0f && canvas_sz.y >= 130.0f) {
        const float lw = 138.0f, lh = 82.0f;
        const float lx = canvas_p1.x - lw - 12.0f, ly = canvas_p0.y + 12.0f;
        draw_glass_card(dl, ImVec2(lx, ly), ImVec2(lx + lw, ly + lh), dark_mode, 6.0f);
        const ImU32 tc = pal.text_primary_u32;
        if (color_mode == ColorMode3D::Elevation) {
            for (int k = 0; k < 20; ++k) {
                const float frac = 1.0f - static_cast<float>(k) / 19.0f;
                int rr = 0, gg = 0, bb = 0;
                hypsometric_rgb(frac, rr, gg, bb);
                dl->AddRectFilled(ImVec2(lx + 11.0f, ly + 10.0f + static_cast<float>(k) * 3.1f),
                                  ImVec2(lx + 24.0f, ly + 13.4f + static_cast<float>(k) * 3.1f),
                                  IM_COL32(rr, gg, bb, 255));
            }
            dl->AddRect(ImVec2(lx + 11.0f, ly + 10.0f), ImVec2(lx + 24.0f, ly + 72.0f), pal.hud_border_u32, 2.0f);
            char bmax[64], bmid[64], bmin[64];
            std::snprintf(bmax, sizeof(bmax), "%.1f m", zmax);
            std::snprintf(bmid, sizeof(bmid), "%.1f m", zmin * 0.5 + zmax * 0.5);
            std::snprintf(bmin, sizeof(bmin), "%.1f m", zmin);
            dl->AddText(ImVec2(lx + 32.0f, ly + 7.0f), tc, bmax);
            dl->AddText(ImVec2(lx + 32.0f, ly + 33.0f), pal.text_secondary_u32, bmid);
            dl->AddText(ImVec2(lx + 32.0f, ly + 58.0f), tc, bmin);
        } else if (color_mode == ColorMode3D::SlopeDrainage) {
            dl->AddRectFilled(ImVec2(lx + 10.0f, ly + 9.0f), ImVec2(lx + 21.0f, ly + 19.0f), pal.fill_u32, 2.5f);
            dl->AddText(ImVec2(lx + 28.0f, ly + 6.0f), tc, "<0.3% 积水");
            dl->AddRectFilled(ImVec2(lx + 10.0f, ly + 26.0f), ImVec2(lx + 21.0f, ly + 36.0f), pal.success_u32, 2.5f);
            dl->AddText(ImVec2(lx + 28.0f, ly + 23.0f), tc, "0.3~5% 良好");
            dl->AddRectFilled(ImVec2(lx + 10.0f, ly + 43.0f), ImVec2(lx + 21.0f, ly + 53.0f), pal.warning_u32, 2.5f);
            dl->AddText(ImVec2(lx + 28.0f, ly + 40.0f), tc, "5~15% 较陡");
            dl->AddRectFilled(ImVec2(lx + 10.0f, ly + 60.0f), ImVec2(lx + 21.0f, ly + 70.0f), pal.cut_u32, 2.5f);
            dl->AddText(ImVec2(lx + 28.0f, ly + 57.0f), tc, ">15% 陡坎");
        } else if (color_mode == ColorMode3D::Wireframe) {
            dl->AddLine(ImVec2(lx + 10.0f, ly + 24.0f), ImVec2(lx + 26.0f, ly + 24.0f), wire_line_col, 2.4f);
            dl->AddText(ImVec2(lx + 32.0f, ly + 16.0f), tc, "TIN 线框");
            dl->AddRectFilled(ImVec2(lx + 10.0f, ly + 46.0f), ImVec2(lx + 26.0f, ly + 58.0f), IM_COL32(0x38, 0xBD, 0xF8, 120), 2.0f);
            dl->AddRect(ImVec2(lx + 10.0f, ly + 46.0f), ImVec2(lx + 26.0f, ly + 58.0f), IM_COL32(0x7D, 0xD3, 0xFC, 230), 2.0f);
            dl->AddText(ImVec2(lx + 32.0f, ly + 44.0f), tc, "设计基准面");
        } else if (color_mode == ColorMode3D::Hillshade) {
            for (int k = 0; k < 20; ++k) {
                const float hill = 1.0f - 0.72f * (static_cast<float>(k) / 19.0f);
                dl->AddRectFilled(ImVec2(lx + 11.0f, ly + 10.0f + static_cast<float>(k) * 3.1f),
                                  ImVec2(lx + 24.0f, ly + 13.4f + static_cast<float>(k) * 3.1f),
                                  shade_rgb(0xC2, 0xBE, 0xB2, hill, 255));
            }
            dl->AddRect(ImVec2(lx + 11.0f, ly + 10.0f), ImVec2(lx + 24.0f, ly + 72.0f), pal.hud_border_u32, 2.0f);
            dl->AddText(ImVec2(lx + 32.0f, ly + 10.0f), tc, "向阳坡面");
            dl->AddText(ImVec2(lx + 32.0f, ly + 56.0f), tc, "背阴坡面");
        } else {
            dl->AddRectFilled(ImVec2(lx + 11.0f, ly + 12.0f), ImVec2(lx + 23.0f, ly + 24.0f), pal.cut_u32, 2.5f);
            dl->AddText(ImVec2(lx + 30.0f, ly + 10.0f), tc, "挖方 (Cut)");
            dl->AddRectFilled(ImVec2(lx + 11.0f, ly + 34.0f), ImVec2(lx + 23.0f, ly + 46.0f), pal.fill_u32, 2.5f);
            dl->AddText(ImVec2(lx + 30.0f, ly + 32.0f), tc, "填方 (Fill)");
            dl->AddRectFilled(ImVec2(lx + 11.0f, ly + 56.0f), ImVec2(lx + 23.0f, ly + 68.0f), pal.warning_u32, 2.5f);
            dl->AddText(ImVec2(lx + 30.0f, ly + 54.0f), tc, "挖填混合");
        }
    }

    // 左下角毛玻璃操作提示胶囊（窄屏 <= 760px 自动切换紧凑遥测样式，防右侧溢出截断）
    char hud[320];
    const double minor_xy = std::min(x_span, y_span);
    const double aspect_xy = (minor_xy > 1e-6) ? std::min(999.9, std::max(x_span, y_span) / minor_xy) : 1.0;
    const char* axis_ch = (safe_clip_axis == 0) ? "X" : ((safe_clip_axis == 1) ? "Y" : "Z");
    auto format_hud = [&](bool compact) {
        if (compact) {
            if (clip_enabled && aspect_xy >= 2.5) {
                std::snprintf(hud, sizeof(hud), "偏航%.0f° 俯仰%.0f° %.1fx | 剖切%s<=%.1fm | %.1f:1",
                              safe_yaw_deg, safe_pitch_deg, safe_z_exag, axis_ch, clip_cutoff, aspect_xy);
            } else if (clip_enabled) {
                std::snprintf(hud, sizeof(hud), "偏航%.0f° 俯仰%.0f° %.1fx | 剖切%s<=%.1fm",
                              safe_yaw_deg, safe_pitch_deg, safe_z_exag, axis_ch, clip_cutoff);
            } else if (aspect_xy >= 2.5) {
                std::snprintf(hud, sizeof(hud), "偏航%.0f° 俯仰%.0f° %.1fx | 纵横%.1f:1",
                              safe_yaw_deg, safe_pitch_deg, safe_z_exag, aspect_xy);
            } else {
                std::snprintf(hud, sizeof(hud), "偏航%.0f° 俯仰%.0f° 夸张%.1fx | 拖拽旋转",
                              safe_yaw_deg, safe_pitch_deg, safe_z_exag);
            }
            return;
        }
        if (clip_enabled && aspect_xy >= 2.5) {
            std::snprintf(hud, sizeof(hud),
                          "左键旋转 | 滚轮缩放 | 右键平移 | 双击重置  [偏航 %.0f° 俯仰 %.0f° %.1fx | 剖切 %s<=%.1fm | 纵横 %.1f:1]",
                          safe_yaw_deg, safe_pitch_deg, safe_z_exag, axis_ch, clip_cutoff, aspect_xy);
        } else if (clip_enabled) {
            std::snprintf(hud, sizeof(hud),
                          "左键旋转 | 滚轮缩放 | 右键平移 | 双击重置  [偏航 %.0f° 俯仰 %.0f° %.1fx | 剖切 %s<=%.1fm]",
                          safe_yaw_deg, safe_pitch_deg, safe_z_exag, axis_ch, clip_cutoff);
        } else if (aspect_xy >= 2.5) {
            std::snprintf(hud, sizeof(hud),
                          "左键旋转 | 滚轮缩放 | 右键平移 | 双击重置  [偏航 %.0f° 俯仰 %.0f° %.1fx | 纵横 %.1f:1]",
                          safe_yaw_deg, safe_pitch_deg, safe_z_exag, aspect_xy);
        } else {
            std::snprintf(hud, sizeof(hud),
                          "左键旋转 | 滚轮缩放 | 右键平移 | 双击重置  [偏航 %.0f° 俯仰 %.0f° 夸张 %.1fx]",
                          safe_yaw_deg, safe_pitch_deg, safe_z_exag);
        }
    };
    const bool start_compact = (canvas_sz.x <= 760.0f);
    format_hud(start_compact);
    ImVec2 hs = ImGui::CalcTextSize(hud);
    if (!start_compact && hs.x > canvas_sz.x - 24.0f) {
        format_hud(true);
        hs = ImGui::CalcTextSize(hud);
    }
    const ImVec2 hp{canvas_p0.x + 12.0f, canvas_p1.y - hs.y - 14.0f};
    const float hud_x1 = std::min(hp.x + hs.x + 10.0f, canvas_p1.x - 8.0f);
    draw_glass_card(dl, ImVec2(hp.x - 8.0f, hp.y - 5.0f), ImVec2(hud_x1, hp.y + hs.y + 5.0f), dark_mode, 5.0f);
    dl->PushClipRect(ImVec2(hp.x - 4.0f, hp.y - 2.0f), ImVec2(hud_x1 - 4.0f, hp.y + hs.y + 2.0f), true);
    dl->AddText(hp, pal.text_primary_u32, hud);
    dl->PopClipRect();

    dl->PopClipRect();
}

} // namespace tin::ui
