#include "core/analysis.hpp"
#include "core/geometry.hpp"
#include "core/parallel.hpp"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace tin {

namespace {

constexpr int MAX_GRID_CELLS = 200000;
constexpr double GRID_COVERAGE_WARN_RATIO = 0.995;

void validate_soil_factors(const SoilFactors& factors) {
    if (!std::isfinite(factors.loose) || factors.loose <= 0.0 ||
        !std::isfinite(factors.compact) || factors.compact <= 0.0) {
        throw std::runtime_error("可松性系数与压实系数必须是大于 0 的有限数值");
    }
}

inline void integrate_delta_z_interval(
    double v0, double v1, double ds, double& cut_area, double& fill_area) {
    if (!std::isfinite(v0) || !std::isfinite(v1) || !std::isfinite(ds) || ds <= 0.0) return;
    if ((v0 >= 0.0 && v1 >= 0.0) || (v0 <= 0.0 && v1 <= 0.0)) {
        double area = 0.5 * (std::abs(v0) + std::abs(v1)) * ds;
        if (!std::isfinite(area)) return;
        if (v0 + v1 >= 0.0) cut_area += area;
        else fill_area += area;
    } else {
        double a0 = std::abs(v0);
        double a1 = std::abs(v1);
        double scale = std::max(a0, a1);
        if (!std::isfinite(scale) || scale <= 0.0) return;
        double n0 = a0 / scale;
        double n1 = a1 / scale;
        double denom = n0 + n1;
        if (!std::isfinite(denom) || denom <= 0.0) return;
        double frac = std::clamp(n0 / denom, 0.0, 1.0);
        double s_cut = (v0 > 0.0) ? (ds * frac) : (ds * (1.0 - frac));
        double s_fill = ds - s_cut;
        double c_add = 0.5 * (v0 > 0.0 ? v0 : v1) * s_cut;
        double f_add = 0.5 * (v0 < 0.0 ? -v0 : -v1) * s_fill;
        if (std::isfinite(c_add)) cut_area += c_add;
        if (std::isfinite(f_add)) fill_area += f_add;
    }
}

struct AABB2D {
    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();

    bool contains(const XY& p) const noexcept {
        return p.x >= xmin && p.x <= xmax && p.y >= ymin && p.y <= ymax;
    }
    bool overlaps_segment(const XY& a, const XY& b, double tol = 0.0) const noexcept {
        return std::max(a.x, b.x) >= xmin - tol && std::min(a.x, b.x) <= xmax + tol &&
               std::max(a.y, b.y) >= ymin - tol && std::min(a.y, b.y) <= ymax + tol;
    }
    bool overlaps_box(const AABB2D& o) const noexcept {
        return xmax >= o.xmin && xmin <= o.xmax && ymax >= o.ymin && ymin <= o.ymax;
    }
};

AABB2D ring_aabb(const std::vector<XY>& ring) {
    AABB2D box;
    for (const auto& p : ring) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        box.xmin = std::min(box.xmin, p.x);
        box.xmax = std::max(box.xmax, p.x);
        box.ymin = std::min(box.ymin, p.y);
        box.ymax = std::max(box.ymax, p.y);
    }
    return box;
}

inline int safe_clamp_floor_int(double v, int lo, int hi) noexcept {
    if (!std::isfinite(v)) return (v > 0.0) ? hi : lo;
    double f = std::floor(v);
    if (!std::isfinite(f)) return (v > 0.0) ? hi : lo;
    if (f <= static_cast<double>(lo)) return lo;
    if (f >= static_cast<double>(hi)) return hi;
    return static_cast<int>(f);
}

inline int safe_clamp_ceil_int(double v, int lo, int hi) noexcept {
    if (!std::isfinite(v)) return (v > 0.0) ? hi : lo;
    double c = std::ceil(v);
    if (!std::isfinite(c)) return (v > 0.0) ? hi : lo;
    if (c <= static_cast<double>(lo)) return lo;
    if (c >= static_cast<double>(hi)) return hi;
    return static_cast<int>(c);
}

std::string format_grid_rc(int r, int c) {
    char buf[32];
    int n = std::snprintf(buf, sizeof(buf), "%d-%d", r, c);
    if (n <= 0) return {};
    return std::string(buf, static_cast<size_t>(std::min<int>(n, static_cast<int>(sizeof(buf) - 1))));
}

std::vector<std::vector<XY>> chain_segments_to_polylines(const std::vector<Segment>& segs) {
    if (segs.empty()) return {};
    using Key = std::pair<long long, long long>;
    struct KeyHash {
        size_t operator()(const Key& k) const noexcept {
            uint64_t a = static_cast<uint64_t>(k.first);
            uint64_t b = static_cast<uint64_t>(k.second);
            a = (a ^ (a >> 30)) * 0xbf58476d1ce4e5b9ULL;
            b = (b ^ (b >> 30)) * 0x94d049bb133111ebULL;
            return static_cast<size_t>(a ^ (b + 0x9e3779b97f4a7c15ULL + (a << 6) + (a >> 2)));
        }
    };
    double ref_x = 0.0, ref_y = 0.0;
    double max_span = 0.0;
    bool has_ref = false;
    for (const auto& s : segs) {
        if (!std::isfinite(s.first.x) || !std::isfinite(s.first.y) ||
            !std::isfinite(s.second.x) || !std::isfinite(s.second.y)) {
            continue;
        }
        if (!has_ref) {
            ref_x = s.first.x;
            ref_y = s.first.y;
            has_ref = true;
        }
        max_span = std::max(max_span, std::abs(s.first.x - ref_x));
        max_span = std::max(max_span, std::abs(s.first.y - ref_y));
        max_span = std::max(max_span, std::abs(s.second.x - ref_x));
        max_span = std::max(max_span, std::abs(s.second.y - ref_y));
    }
    if (!has_ref) return {};
    // 局部锚点偏移量化：消除 CGCS2000 8 位大坐标舍入损失并防止 llround 溢出
    double qscale = 1e6;
    if (max_span > 1e9) {
        qscale = 1e15 / max_span;
    }
    auto quantize = [ref_x, ref_y, qscale](const XY& p) -> Key {
        double qx = std::clamp((p.x - ref_x) * qscale, -4.5e18, 4.5e18);
        double qy = std::clamp((p.y - ref_y) * qscale, -4.5e18, 4.5e18);
        return {
            static_cast<long long>(std::llround(qx)),
            static_cast<long long>(std::llround(qy))
        };
    };

    std::unordered_map<Key, int, KeyHash> vertex_id;
    vertex_id.reserve(segs.size() + 16);
    std::vector<XY> coords;
    coords.reserve(segs.size() + 16);

    auto get_vid = [&](const XY& p) -> int {
        Key k = quantize(p);
        auto [it, inserted] = vertex_id.emplace(k, static_cast<int>(coords.size()));
        if (inserted) {
            coords.push_back(p);
        }
        return it->second;
    };

    std::vector<uint64_t> edge_keys;
    edge_keys.reserve(segs.size());
    for (const auto& s : segs) {
        if (!std::isfinite(s.first.x) || !std::isfinite(s.first.y) ||
            !std::isfinite(s.second.x) || !std::isfinite(s.second.y)) {
            continue;
        }
        int u = get_vid(s.first);
        int v = get_vid(s.second);
        if (u == v) continue;
        if (u > v) std::swap(u, v);
        edge_keys.push_back((static_cast<uint64_t>(static_cast<uint32_t>(u)) << 32) |
                            static_cast<uint64_t>(static_cast<uint32_t>(v)));
    }
    if (edge_keys.empty()) return {};

    std::sort(edge_keys.begin(), edge_keys.end());
    edge_keys.erase(std::unique(edge_keys.begin(), edge_keys.end()), edge_keys.end());

    const size_t nv = coords.size();
    const size_t ne = edge_keys.size();
    std::vector<int> deg(nv, 0);
    for (uint64_t ek : edge_keys) {
        int u = static_cast<int>(ek >> 32);
        int v = static_cast<int>(ek & 0xffffffffULL);
        ++deg[static_cast<size_t>(u)];
        ++deg[static_cast<size_t>(v)];
    }

    std::vector<size_t> head(nv + 1, 0);
    for (size_t i = 0; i < nv; ++i) {
        head[i + 1] = head[i] + static_cast<size_t>(deg[i]);
    }
    std::vector<int> adj_to(ne * 2);
    std::vector<size_t> adj_edge(ne * 2);
    std::vector<size_t> cursor = head;
    for (size_t e = 0; e < ne; ++e) {
        int u = static_cast<int>(edge_keys[e] >> 32);
        int v = static_cast<int>(edge_keys[e] & 0xffffffffULL);
        size_t pu = cursor[static_cast<size_t>(u)]++;
        adj_to[pu] = v;
        adj_edge[pu] = e;
        size_t pv = cursor[static_cast<size_t>(v)]++;
        adj_to[pv] = u;
        adj_edge[pv] = e;
    }

    std::vector<uint8_t> visited(ne, 0);
    std::vector<int> starts;
    starts.reserve(nv);
    for (size_t i = 0; i < nv; ++i) {
        if (deg[i] == 1) starts.push_back(static_cast<int>(i));
    }
    for (size_t i = 0; i < nv; ++i) {
        if (deg[i] > 1) starts.push_back(static_cast<int>(i));
    }

    std::vector<std::vector<XY>> polylines;
    for (int st : starts) {
        const size_t sb = head[static_cast<size_t>(st)];
        const size_t se = head[static_cast<size_t>(st) + 1];
        for (size_t idx = sb; idx < se; ++idx) {
            const size_t e0 = adj_edge[idx];
            if (visited[e0]) continue;
            visited[e0] = 1;

            int nb = adj_to[idx];
            std::vector<XY> path;
            path.reserve(16);
            path.push_back(coords[static_cast<size_t>(st)]);
            path.push_back(coords[static_cast<size_t>(nb)]);

            int prev = st;
            int cur = nb;
            while (true) {
                bool extended = false;
                const size_t cb = head[static_cast<size_t>(cur)];
                const size_t ce = head[static_cast<size_t>(cur) + 1];
                for (size_t j = cb; j < ce; ++j) {
                    int nxt = adj_to[j];
                    if (nxt == prev) continue;
                    size_t e2 = adj_edge[j];
                    if (!visited[e2]) {
                        visited[e2] = 1;
                        path.push_back(coords[static_cast<size_t>(nxt)]);
                        prev = cur;
                        cur = nxt;
                        extended = true;
                        break;
                    }
                }
                if (!extended) break;
            }
            if (path.size() >= 2) {
                polylines.push_back(std::move(path));
            }
        }
    }
    return polylines;
}

// 通用压实挖填平衡根求解（Ks'=1 一步解析+残差精修；Ks'≠1 均值缩窄+Illinois 割线保护二分）
template <typename EvalFn>
double solve_compacted_balance_root(
    double bracket_min,
    double bracket_max,
    double h_init,
    const SoilFactors& factors,
    EvalFn&& eval_at,
    const char* zero_area_msg,
    const char* unbracketed_msg) {

    if (!std::isfinite(bracket_min) || !std::isfinite(bracket_max) || !std::isfinite(h_init)) {
        throw std::runtime_error(unbracketed_msg);
    }
    const double compact = factors.compact;
    auto eval_checked = [&](double h) -> CalculationResult {
        if (!std::isfinite(h)) {
            throw std::runtime_error(unbracketed_msg);
        }
        auto r = eval_at(h);
        if (!std::isfinite(r.computed_area) || r.computed_area <= 0.0) {
            throw std::runtime_error(zero_area_msg);
        }
        if (!std::isfinite(r.total_cut) || !std::isfinite(r.total_fill) || !std::isfinite(r.net_volume)) {
            throw std::runtime_error(unbracketed_msg);
        }
        return r;
    };

    auto gap_from = [&](const CalculationResult& r) -> double {
        double fill_nat = r.total_fill / compact;
        if (std::isfinite(fill_nat)) {
            return r.total_cut - fill_nat;
        }
        return compact * r.total_cut - r.total_fill;
    };

    auto ref = eval_checked(h_init);
    double h_lin = h_init + ref.net_volume / ref.computed_area;
    if (!std::isfinite(h_lin)) {
        throw std::runtime_error(unbracketed_msg);
    }

    if (std::abs(compact - 1.0) < 1e-12) {
        auto check_res = eval_checked(h_lin);
        double residual = check_res.net_volume / check_res.computed_area;
        if (std::isfinite(residual) && std::abs(residual) > 1e-9) {
            double h_refined = h_lin + residual;
            if (std::isfinite(h_refined)) {
                h_lin = h_refined;
            }
        }
        return h_lin;
    }

    const double span = std::max(0.0, bracket_max - bracket_min);
    const double scale = std::max(std::abs(bracket_min), std::abs(bracket_max));
    const double margin = std::max({1.0, span * 1e-3, scale * 1e-6});
    double lo = bracket_min - margin;
    double hi = bracket_max + margin;
    if (!std::isfinite(lo) || !std::isfinite(hi) || !(lo < hi)) {
        throw std::runtime_error(unbracketed_msg);
    }

    // 先用 Ks'=1 解析均高收窄区间，通常一次即减半括号并显著加速收敛（与 Python balance.py 口径一致）
    double h_mid = std::clamp(h_lin, lo, hi);
    double g_mid = gap_from(eval_checked(h_mid));
    if (!std::isfinite(g_mid)) {
        throw std::runtime_error(unbracketed_msg);
    }
    if (std::abs(g_mid) <= 1e-12) {
        return h_mid;
    }

    double glo = 0.0, ghi = 0.0;
    if (g_mid > 0.0) {
        lo = h_mid;
        glo = g_mid;
        ghi = gap_from(eval_checked(hi));
        if (!std::isfinite(ghi) || ghi > 0.0) {
            throw std::runtime_error(unbracketed_msg);
        }
        if (ghi == 0.0) return hi;
    } else {
        hi = h_mid;
        ghi = g_mid;
        glo = gap_from(eval_checked(lo));
        if (!std::isfinite(glo) || glo < 0.0) {
            throw std::runtime_error(unbracketed_msg);
        }
        if (glo == 0.0) return lo;
    }

    // Illinois 割线-二分混合求根：严格单调保界 + 超线性收敛，带 ULP 停机保护防死循环
    int last_moved = 0;
    double glo_eff = glo;
    double ghi_eff = ghi;
    for (int iter = 0; iter < 80; ++iter) {
        const double h_tol = 1e-10 * std::max(1.0, std::max(std::abs(lo), std::abs(hi)));
        if (hi - lo <= h_tol) break;

        double cand = 0.5 * (lo + hi);
        if ((iter % 3) != 2 && std::isfinite(glo_eff) && std::isfinite(ghi_eff)) {
            double denom = glo_eff - ghi_eff;
            if (std::isfinite(denom) && denom > 1e-30) {
                double sec = lo + (hi - lo) * (glo_eff / denom);
                const double guard = 0.05 * (hi - lo);
                if (std::isfinite(sec) && sec > lo + guard && sec < hi - guard) {
                    cand = sec;
                }
            }
        }
        if (cand <= lo || cand >= hi) {
            cand = 0.5 * (lo + hi);
            if (cand <= lo || cand >= hi) break;
        }

        double gcand = gap_from(eval_checked(cand));
        if (!std::isfinite(gcand)) {
            throw std::runtime_error(unbracketed_msg);
        }
        if (std::abs(gcand) < 1e-9) {
            return cand;
        }
        if (gcand > 0.0) {
            lo = cand;
            glo_eff = gcand;
            if (last_moved == -1) ghi_eff *= 0.5;
            last_moved = -1;
        } else {
            hi = cand;
            ghi_eff = gcand;
            if (last_moved == 1) glo_eff *= 0.5;
            last_moved = 1;
        }
    }
    return 0.5 * (lo + hi);
}

PlaneBalanceResult solve_balance_plane_on_probe(
    TINEarthworkCalculator& probe,
    const std::vector<Breakline>& breaklines,
    double x0, double y0,
    double h_init, double res_min, double res_max,
    double slope_x, double slope_y,
    const SoilFactors& factors,
    bool plane_already_set) {

    double bracket_min = res_min;
    double bracket_max = res_max;
    for (const auto& bl : breaklines) {
        for (const auto& bp : bl.points) {
            if (std::isfinite(bp.x) && std::isfinite(bp.y) && std::isfinite(bp.z)) {
                double tilted = (slope_x / 100.0) * (bp.x - x0) + (slope_y / 100.0) * (bp.y - y0);
                double diff = bp.z - tilted;
                if (std::isfinite(diff)) {
                    bracket_min = std::min(bracket_min, diff);
                    bracket_max = std::max(bracket_max, diff);
                }
            }
        }
    }

    bool first_call = plane_already_set;
    double h_bal = solve_compacted_balance_root(
        bracket_min, bracket_max, h_init, factors,
        [&](double h) {
            if (first_call && h == h_init) {
                first_call = false;
            } else {
                first_call = false;
                probe.set_design_plane(PlaneDesign{x0, y0, h, slope_x, slope_y});
            }
            return probe.calculate_volumes();
        },
        "计算范围内有效面积为 0，无法求解平衡斜面",
        "无法在当前坡度下求得挖填平衡基准高程");

    PlaneDesign final_plane{x0, y0, h_bal, slope_x, slope_y};
    probe.set_design_plane(final_plane);
    auto final_res = probe.calculate_volumes();

    return PlaneBalanceResult{
        final_plane,
        final_res.total_cut,
        final_res.total_fill,
        final_res.net_volume,
        final_res.computed_area
    };
}

} // namespace

BalanceResult solve_balance_elevation(const TINEarthworkCalculator& calculator, const SoilFactors& factors) {
    if (calculator.is_compare()) {
        throw std::runtime_error("两期对比模式没有设计面，不能求零平衡标高");
    }
    if (calculator.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能求解平衡高程");
    }
    validate_soil_factors(factors);

    std::vector<SurveyPoint> clean;
    clean.reserve(calculator.points().size());
    double z_min = std::numeric_limits<double>::infinity();
    double z_max = -std::numeric_limits<double>::infinity();
    double z_sum = 0.0;
    for (const auto& p : calculator.points()) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
            throw std::runtime_error("测点坐标或高程包含非数字值，无法求解平衡高程");
        }
        clean.push_back(SurveyPoint{p.id, p.x, p.y, p.z, 0.0, 0.0, false});
        z_min = std::min(z_min, p.z);
        z_max = std::max(z_max, p.z);
        z_sum += p.z;
    }
    double z_mean = z_sum / static_cast<double>(clean.size());

    TINEarthworkCalculator probe(z_mean);
    probe.set_num_threads(calculator.num_threads());
    probe.add_points(clean);
    probe.set_breaklines(calculator.breaklines());
    probe.set_boundary(calculator.boundary());
    probe.set_holes(calculator.holes(), true);
    if (calculator.max_edge_length() > 0.0) {
        probe.set_max_edge_length(calculator.max_edge_length());
    }
    probe.build_tin();

    double bracket_min = z_min;
    double bracket_max = z_max;
    for (const auto& bl : calculator.breaklines()) {
        for (const auto& bp : bl.points) {
            if (std::isfinite(bp.z)) {
                bracket_min = std::min(bracket_min, bp.z);
                bracket_max = std::max(bracket_max, bp.z);
            }
        }
    }

    bool first_call = true;
    double h_balance = solve_compacted_balance_root(
        bracket_min, bracket_max, z_mean, factors,
        [&](double h) {
            if (first_call && h == z_mean) {
                first_call = false;
            } else {
                first_call = false;
                probe.set_design_elevation(h);
            }
            return probe.calculate_volumes();
        },
        "计算范围内有效面积为 0，无法求解平衡高程",
        "无法在测点高程范围内求得平衡标高");

    probe.set_design_elevation(h_balance);
    auto final_res = probe.calculate_volumes();

    return BalanceResult{
        h_balance,
        final_res.total_cut,
        final_res.total_fill,
        final_res.net_volume,
        final_res.computed_area,
        z_min,
        z_max,
        z_mean
    };
}

double suggest_grid_spacing(double width, double height) {
    if (!std::isfinite(width) || !std::isfinite(height) || width <= 0.0 || height <= 0.0) {
        return 5.0;
    }
    for (double s : {5.0, 10.0, 20.0, 50.0, 100.0}) {
        double cells = std::ceil(width / s) * std::ceil(height / s);
        if (cells <= 2500.0) return s;
    }
    return 200.0;
}

GridCheckResult run_grid_check(
    const TINEarthworkCalculator& calculator,
    const CalculationResult& tin_result,
    double spacing) {

    if (!std::isfinite(spacing) || spacing <= 0.0) {
        throw std::runtime_error("方格边长必须是大于 0 的数字");
    }
    const auto cov = normalize_ring(calculator.coverage_polygon());
    if (cov.size() < 3 || std::abs(signed_area(cov)) <= 1e-12) {
        throw std::runtime_error("计算边界内没有测点覆盖，无法铺设方格网");
    }
    // 计算范围与 Python grid_check.py 严格一致：计算边界 ∩ 测点覆盖凸包
    std::vector<XY> region = cov;
    if (!calculator.boundary().empty()) {
        auto b_norm = normalize_ring(calculator.boundary());
        if (b_norm.size() < 3 || std::abs(signed_area(b_norm)) <= 1e-12) {
            throw std::runtime_error("计算边界无效，无法铺设方格网");
        }
        if (ring_self_intersects(b_norm)) {
            throw std::runtime_error("计算边界自相交，无法铺设方格网");
        }
        region = clip_convex_polygons(b_norm, cov);
        if (region.size() < 3 || std::abs(signed_area(region)) <= 1e-12) {
            throw std::runtime_error("计算边界内没有测点覆盖，无法铺设方格网");
        }
    }

    double xmin = region[0].x, xmax = region[0].x;
    double ymin = region[0].y, ymax = region[0].y;
    for (const auto& p : region) {
        xmin = std::min(xmin, p.x); xmax = std::max(xmax, p.x);
        ymin = std::min(ymin, p.y); ymax = std::max(ymax, p.y);
    }
    if (!std::isfinite(xmin / spacing) || !std::isfinite(ymin / spacing) ||
        !std::isfinite((xmax - xmin) / spacing) || !std::isfinite((ymax - ymin) / spacing)) {
        throw std::runtime_error("方格边长过小，超出可计算范围，请加大边长");
    }

    double x0 = std::floor(xmin / spacing + 1e-9) * spacing;
    double y0 = std::floor(ymin / spacing + 1e-9) * spacing;
    if (!std::isfinite(x0) || !std::isfinite(y0)) {
        throw std::runtime_error("方格边长过小，超出可计算范围，请加大边长");
    }
    double cols_d = std::max(1.0, std::ceil((xmax - x0) / spacing - 1e-9));
    double rows_d = std::max(1.0, std::ceil((ymax - y0) / spacing - 1e-9));
    if (!std::isfinite(cols_d) || !std::isfinite(rows_d) ||
        cols_d > static_cast<double>(MAX_GRID_CELLS) ||
        rows_d > static_cast<double>(MAX_GRID_CELLS) ||
        rows_d * cols_d > static_cast<double>(MAX_GRID_CELLS)) {
        throw std::runtime_error("方格边长过小，生成方格数超过上限，请加大边长");
    }
    int cols = static_cast<int>(cols_d);
    int rows = static_cast<int>(rows_d);

    int nr = rows + 1;
    int nc = cols + 1;
    const size_t n_corners = static_cast<size_t>(nr) * static_cast<size_t>(nc);
    const size_t nc_sz = static_cast<size_t>(nc);
    const size_t max_cells = static_cast<size_t>(rows) * static_cast<size_t>(cols);

    // 保守预筛与计算范围相交或位于其内部的方格（局部坐标 O(周长 + 格数)，与 Python grid_check.py 一致）
    // 消除不规则/斜向廊道场地在计算范围外对大量冗余角点触发 O(N_pts) 外推的性能退化
    std::vector<XY> local_region;
    local_region.reserve(region.size());
    for (const auto& p : region) {
        local_region.push_back({p.x - x0, p.y - y0});
    }
    const double extent = std::max({static_cast<double>(cols) * spacing, static_cast<double>(rows) * spacing, 1.0});
    const double edge_eps = extent * 1e-8;
    std::vector<uint8_t> edge_hit(max_cells, 0);
    const size_t reg_n = local_region.size();
    for (size_t i = 0; i < reg_n; ++i) {
        const XY& a = local_region[i];
        const XY& b = local_region[(i + 1 == reg_n) ? 0 : (i + 1)];
        int c0 = safe_clamp_floor_int((std::min(a.x, b.x) - edge_eps) / spacing, 0, cols - 1);
        int c1 = safe_clamp_floor_int((std::max(a.x, b.x) + edge_eps) / spacing, 0, cols - 1);
        int r0 = safe_clamp_floor_int((std::min(a.y, b.y) - edge_eps) / spacing, 0, rows - 1);
        int r1 = safe_clamp_floor_int((std::max(a.y, b.y) + edge_eps) / spacing, 0, rows - 1);
        double dx = b.x - a.x;
        double dy = b.y - a.y;
        double len = std::hypot(dx, dy);
        if (len <= 1e-12) {
            for (int r = r0; r <= r1; ++r) {
                for (int c = c0; c <= c1; ++c) {
                    edge_hit[static_cast<size_t>(r) * static_cast<size_t>(cols) + static_cast<size_t>(c)] = 1;
                }
            }
            continue;
        }
        double nx = -dy / len;
        double ny = dx / len;
        double thresh = 0.5 * spacing * (std::abs(nx) + std::abs(ny)) + edge_eps;
        if (std::abs(nx) <= 1e-9) {
            for (int r = r0; r <= r1; ++r) {
                for (int c = c0; c <= c1; ++c) {
                    edge_hit[static_cast<size_t>(r) * static_cast<size_t>(cols) + static_cast<size_t>(c)] = 1;
                }
            }
        } else {
            double half_x = thresh / std::abs(nx);
            double inv_nx = ny / nx;
            for (int r = r0; r <= r1; ++r) {
                double cy = (static_cast<double>(r) + 0.5) * spacing;
                double cx_mid = a.x - (cy - a.y) * inv_nx;
                int lo_c = safe_clamp_floor_int((cx_mid - half_x) / spacing, c0, c1 + 1);
                int hi_c = safe_clamp_ceil_int((cx_mid + half_x) / spacing, c0 - 1, c1);
                const size_t row_off = static_cast<size_t>(r) * static_cast<size_t>(cols);
                for (int c = lo_c; c <= hi_c; ++c) {
                    edge_hit[row_off + static_cast<size_t>(c)] = 1;
                }
            }
        }
    }

    std::vector<uint8_t> active_cell = edge_hit;
    const unsigned mask_threads = detail::resolve_thread_count(
        calculator.num_threads(), static_cast<size_t>(rows), 16);
    detail::parallel_for_chunks(static_cast<size_t>(rows), mask_threads, [&](unsigned /*tid*/, size_t r_begin, size_t r_end) {
        for (size_t r = r_begin; r < r_end; ++r) {
            const double cy = (static_cast<double>(r) + 0.5) * spacing;
            const size_t row_off = r * static_cast<size_t>(cols);
            for (int c = 0; c < cols; ++c) {
                const size_t idx = row_off + static_cast<size_t>(c);
                if (active_cell[idx]) continue;
                const double cx = (static_cast<double>(c) + 0.5) * spacing;
                if (point_in_ring({cx, cy}, local_region)) {
                    active_cell[idx] = 1;
                }
            }
        }
    });

    std::vector<uint8_t> active_corner(n_corners, 0);
    for (int r = 0; r < rows; ++r) {
        const size_t c_row = static_cast<size_t>(r) * static_cast<size_t>(cols);
        const size_t v_row0 = static_cast<size_t>(r) * nc_sz;
        const size_t v_row1 = static_cast<size_t>(r + 1) * nc_sz;
        for (int c = 0; c < cols; ++c) {
            if (!active_cell[c_row + static_cast<size_t>(c)]) continue;
            const size_t cs = static_cast<size_t>(c);
            active_corner[v_row0 + cs] = 1;
            active_corner[v_row0 + cs + 1] = 1;
            active_corner[v_row1 + cs] = 1;
            active_corner[v_row1 + cs + 1] = 1;
        }
    }

    GridCheckResult out;
    out.spacing = spacing;
    out.origin = {x0, y0};
    out.rows = rows;
    out.cols = cols;
    out.corners.resize(n_corners);

    calculator.prepare_surface_index();
    const unsigned grid_threads = detail::resolve_thread_count(
        calculator.num_threads(), static_cast<size_t>(nr), 16);
    detail::parallel_for_chunks(static_cast<size_t>(nr), grid_threads, [&](unsigned /*tid*/, size_t r_begin, size_t r_end) {
        for (size_t r = r_begin; r < r_end; ++r) {
            const int ri = static_cast<int>(r);
            const double y = y0 + spacing * static_cast<double>(ri);
            const size_t row_off = r * nc_sz;
            for (int c = 0; c < nc; ++c) {
                const size_t idx = row_off + static_cast<size_t>(c);
                const double x = x0 + spacing * static_cast<double>(c);
                const auto [nat_in, des_in, ext_in] = calculator.sample_surface(x, y, false);
                (void)ext_in;
                const bool covered = std::isfinite(nat_in) && std::isfinite(des_in);
                double nat = nat_in, des = des_in;
                if (!covered && active_corner[idx]) {
                    const auto [nat_ex, des_ex, ext_ex] = calculator.sample_surface(x, y, true);
                    (void)ext_ex;
                    nat = nat_ex;
                    des = des_ex;
                }
                out.corners[idx] =
                    GridCorner{format_grid_rc(ri + 1, c + 1), ri + 1, c + 1, x, y, nat, des, !covered};
            }
        }
    });

    std::vector<int> vertex_index(n_corners, -1);
    std::vector<SurveyPoint> vertex_points;
    vertex_points.reserve(n_corners);
    for (size_t idx = 0; idx < n_corners; ++idx) {
        if (!active_corner[idx]) continue;
        const auto& corner = out.corners[idx];
        if (corner.valid()) {
            vertex_index[idx] = static_cast<int>(vertex_points.size());
            vertex_points.push_back(SurveyPoint{
                {}, corner.x, corner.y, corner.natural, corner.design, corner.natural - corner.design, true
            });
        }
    }

    struct CellLoc { int r, c; };
    std::vector<CellLoc> valid_cells;
    valid_cells.reserve(max_cells);
    std::vector<TriIndex> all_tris;
    all_tris.reserve(max_cells * 2);

    for (int r = 0; r < rows; ++r) {
        const size_t c_row = static_cast<size_t>(r) * static_cast<size_t>(cols);
        const size_t row0 = static_cast<size_t>(r) * nc_sz;
        const size_t row1 = static_cast<size_t>(r + 1) * nc_sz;
        for (int c = 0; c < cols; ++c) {
            if (!active_cell[c_row + static_cast<size_t>(c)]) continue;
            const size_t cs = static_cast<size_t>(c);
            int i_ll = vertex_index[row0 + cs];
            int i_lr = vertex_index[row0 + cs + 1];
            int i_ur = vertex_index[row1 + cs + 1];
            int i_ul = vertex_index[row1 + cs];
            if (i_ll >= 0 && i_lr >= 0 && i_ur >= 0 && i_ul >= 0) {
                valid_cells.push_back({r, c});
                all_tris.push_back({i_ll, i_lr, i_ur});
                all_tris.push_back({i_ll, i_ur, i_ul});
            } else {
                ++out.skipped_cells;
            }
        }
    }
    if (valid_cells.empty()) {
        throw std::runtime_error("方格网内没有有效方格，请调整边长或检查计算范围");
    }

    // 构造方格网不计方量区域：将挖空区裁剪到测点覆盖凸包内避免越界双重扣减，并同步扣除被剔除的长边三角形（与 Python grid_check.py 一致）
    std::vector<std::vector<XY>> excluded_areas;
    auto push_excluded = [&](const std::vector<XY>& raw_poly) {
        auto norm = normalize_ring(raw_poly);
        if (norm.size() >= 3 && std::abs(signed_area(norm)) > 1e-9 && !ring_self_intersects(norm)) {
            excluded_areas.push_back(std::move(norm));
        }
    };
    for (const auto& hole : calculator.holes()) {
        if (hole.size() < 3) continue;
        auto norm_h = normalize_ring(hole);
        if (norm_h.size() < 3) continue;
        push_excluded(clip_convex_polygons(norm_h, cov));
    }
    if (!calculator.is_compare() && !tin_result.trimmed_triangles.empty()) {
        const AABB2D reg_box = ring_aabb(region);
        for (const auto& tri : tin_result.trimmed_triangles) {
            if (tri.size() < 3) continue;
            if (!reg_box.overlaps_box(ring_aabb(tri))) continue;
            auto norm_tri = normalize_ring(tri);
            if (norm_tri.size() < 3) continue;
            push_excluded(clip_convex_polygons(region, norm_tri));
        }
    }

    TINEarthworkCalculator mesh;
    mesh.set_num_threads(calculator.num_threads());
    mesh.set_boundary(region);
    if (!excluded_areas.empty()) {
        mesh.set_holes(excluded_areas, false);
    }
    mesh.build_from_mesh(vertex_points, all_tris);
    auto mesh_result = mesh.calculate_volumes();

    const size_t n_cells = valid_cells.size();
    out.cells.reserve(n_cells);
    if (mesh_result.triangles.size() >= n_cells * 2) {
        for (size_t k = 0; k < n_cells; ++k) {
            const auto& t1 = mesh_result.triangles[k * 2];
            const auto& t2 = mesh_result.triangles[k * 2 + 1];
            double area = (t1.is_boundary ? 0.0 : t1.area) + (t2.is_boundary ? 0.0 : t2.area);
            if (area <= 0.0) continue;
            double cut = (t1.is_boundary ? 0.0 : t1.cut_volume) + (t2.is_boundary ? 0.0 : t2.cut_volume);
            double fill = (t1.is_boundary ? 0.0 : t1.fill_volume) + (t2.is_boundary ? 0.0 : t2.fill_volume);
            bool clipped = t1.is_clipped || t2.is_clipped || t1.is_boundary || t2.is_boundary;
            int r = valid_cells[k].r, c = valid_cells[k].c;
            GridCell cell;
            cell.name = format_grid_rc(r + 1, c + 1);
            cell.row = r + 1;
            cell.col = c + 1;
            cell.x0 = x0 + spacing * c;
            cell.y0 = y0 + spacing * r;
            cell.x1 = cell.x0 + spacing;
            cell.y1 = cell.y0 + spacing;
            cell.area = area;
            cell.cut = cut;
            cell.fill = fill;
            cell.clipped = clipped;
            out.cells.push_back(std::move(cell));
        }
    }

    out.total_cut = mesh_result.total_cut;
    out.total_fill = mesh_result.total_fill;
    out.computed_area = mesh_result.computed_area;

    if (calculator.is_compare() && !tin_result.trimmed_triangles.empty()) {
        out.warnings.push_back("两期对比时，方格网校核没有扣除剔除的长边三角形，与 TIN 法的面积会有差异。");
    }
    if (tin_result.computed_area > 0.0 && out.computed_area < tin_result.computed_area * GRID_COVERAGE_WARN_RATIO) {
        double missing = tin_result.computed_area - out.computed_area;
        std::ostringstream os;
        os << "方格网少计 " << std::fixed << std::setprecision(1) << missing << " m²（"
           << (missing / tin_result.computed_area * 100.0) << "%）：部分边角方格未完整计入";
        out.warnings.push_back(os.str());
    }
    return out;
}

double suggest_contour_interval(double z_min, double z_max) {
    if (!std::isfinite(z_min) || !std::isfinite(z_max)) return 1.0;
    double span = std::max(z_max - z_min, 1e-9);
    for (double step : {0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0}) {
        if (span / step <= 20.0) return step;
    }
    return 50.0;
}

ContourSet extract_elevation_contours(const CalculationResult& result, double interval, int major_step) {
    if (!std::isfinite(interval)) {
        throw std::runtime_error("等高距必须是有限数值");
    }

    std::vector<const Triangle*> active;
    active.reserve(result.triangles.size());
    double z_min = std::numeric_limits<double>::infinity();
    double z_max = -std::numeric_limits<double>::infinity();
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary) continue;
        if (!std::isfinite(tri.p0.x) || !std::isfinite(tri.p0.y) || !std::isfinite(tri.p0.z) ||
            !std::isfinite(tri.p1.x) || !std::isfinite(tri.p1.y) || !std::isfinite(tri.p1.z) ||
            !std::isfinite(tri.p2.x) || !std::isfinite(tri.p2.y) || !std::isfinite(tri.p2.z)) continue;
        active.push_back(&tri);
        z_min = std::min({z_min, tri.p0.z, tri.p1.z, tri.p2.z});
        z_max = std::max({z_max, tri.p0.z, tri.p1.z, tri.p2.z});
    }
    ContourSet out;
    out.major_step = major_step;
    if (active.empty() || !std::isfinite(z_min) || !std::isfinite(z_max) || z_max < z_min) {
        out.interval = (interval > 0.0) ? interval : 1.0;
        return out;
    }
    if (interval <= 0.0) {
        interval = suggest_contour_interval(z_min, z_max);
    }
    out.interval = interval;
    if (z_max <= z_min) {
        return out;
    }

    double lo_scaled = z_min / interval;
    double hi_scaled = z_max / interval;
    if (!std::isfinite(lo_scaled) || !std::isfinite(hi_scaled)) {
        throw std::runtime_error("等高距过小，超出可计算范围，请加大等高距");
    }
    double first_kd = std::ceil(lo_scaled - 1e-9);
    double last_kd = std::floor(hi_scaled + 1e-9);
    if (!std::isfinite(first_kd) || !std::isfinite(last_kd) ||
        std::abs(first_kd) > 1e15 || std::abs(last_kd) > 1e15 ||
        (last_kd - first_kd + 1.0) > 400.0) {
        throw std::runtime_error("等高距过小，等高线条数超过 400 条限制");
    }
    long long first_k = static_cast<long long>(first_kd);
    long long last_k = static_cast<long long>(last_kd);
    if (last_k < first_k) {
        return out;
    }

    std::vector<XY> ring;
    if (result.boundary_points.size() >= 3) {
        ring = normalize_ring(result.boundary_points);
    }
    std::vector<std::vector<XY>> holes;
    std::vector<AABB2D> hole_boxes;
    holes.reserve(result.holes.size());
    hole_boxes.reserve(result.holes.size());
    for (const auto& h : result.holes) {
        if (h.size() >= 3) {
            auto nh = normalize_ring(h);
            if (nh.size() >= 3) {
                hole_boxes.push_back(ring_aabb(nh));
                holes.push_back(std::move(nh));
            }
        }
    }

    const size_t n_levels = static_cast<size_t>(last_k - first_k + 1);
    std::vector<std::vector<Segment>> level_segs(n_levels);

    const double nudge = std::max(interval * 1e-9, std::numeric_limits<double>::min() * 1e6);
    const double inv_interval = 1.0 / interval;
    const bool has_clip_geom = !ring.empty() || !holes.empty();
    static constexpr int kEdges[3][2] = {{0, 1}, {1, 2}, {2, 0}};

    std::vector<Segment> pieces;
    std::vector<Segment> next_pieces;
    pieces.reserve(4);
    next_pieces.reserve(4);

    // 单遍扫描三角形并仅遍历其自身高程跨度命中的等高线层级，避免 O(L * T) 全网重复扫描
    for (const Triangle* tri : active) {
        const double tz0 = tri->p0.z;
        const double tz1 = tri->p1.z;
        const double tz2 = tri->p2.z;
        const double tmin = std::min({tz0, tz1, tz2});
        const double tmax = std::max({tz0, tz1, tz2});
        if (tmax <= tmin) continue;

        double t_lo_d = std::floor(tmin * inv_interval) - 1.0;
        double t_hi_d = std::ceil(tmax * inv_interval) + 1.0;
        long long k_lo = (t_lo_d > static_cast<double>(first_k)) ? static_cast<long long>(t_lo_d) : first_k;
        long long k_hi = (t_hi_d < static_cast<double>(last_k)) ? static_cast<long long>(t_hi_d) : last_k;
        if (k_lo > k_hi) continue;

        const XY pts[3] = {{tri->p0.x, tri->p0.y}, {tri->p1.x, tri->p1.y}, {tri->p2.x, tri->p2.y}};
        const bool need_clip = tri->is_clipped && has_clip_geom;

        for (long long k = k_lo; k <= k_hi; ++k) {
            const double level = static_cast<double>(k) * interval;
            double zs[3] = {tz0 - level, tz1 - level, tz2 - level};
            if (std::min({zs[0], zs[1], zs[2]}) > 0.0 || std::max({zs[0], zs[1], zs[2]}) < 0.0) continue;
            for (int i = 0; i < 3; ++i) {
                if (std::abs(zs[i]) <= nudge) zs[i] = nudge;
            }
            XY hits[3];
            int nhit = 0;
            for (int e = 0; e < 3; ++e) {
                int a = kEdges[e][0], b = kEdges[e][1];
                if ((zs[a] > 0.0) != (zs[b] > 0.0)) {
                    // 规范边端点方向求交，保证共享边两侧三角形得到逐位一致交点（与 Python contours.py 一致）
                    if (pts[b].x < pts[a].x || (pts[b].x == pts[a].x && pts[b].y < pts[a].y)) {
                        std::swap(a, b);
                    }
                    double denom = zs[a] - zs[b];
                    if (denom == 0.0 || !std::isfinite(denom)) continue;
                    double t = std::clamp(zs[a] / denom, 0.0, 1.0);
                    hits[nhit++] = {
                        pts[a].x + t * (pts[b].x - pts[a].x),
                        pts[a].y + t * (pts[b].y - pts[a].y)
                    };
                }
            }
            if (nhit != 2 || hits[0] == hits[1]) continue;

            auto& segs = level_segs[static_cast<size_t>(k - first_k)];
            if (!need_clip) {
                segs.push_back({hits[0], hits[1]});
                continue;
            }

            pieces.clear();
            if (!ring.empty()) {
                pieces = clip_segment_to_ring(hits[0], hits[1], ring, true);
            } else {
                pieces.push_back({hits[0], hits[1]});
            }
            if (!holes.empty() && !pieces.empty()) {
                for (size_t hi_idx = 0; hi_idx < holes.size(); ++hi_idx) {
                    const auto& hole = holes[hi_idx];
                    const auto& hbox = hole_boxes[hi_idx];
                    next_pieces.clear();
                    for (const auto& s : pieces) {
                        if (!hbox.overlaps_segment(s.first, s.second, 1e-6)) {
                            next_pieces.push_back(s);
                            continue;
                        }
                        auto sub = clip_segment_to_ring(s.first, s.second, hole, false);
                        next_pieces.insert(next_pieces.end(), sub.begin(), sub.end());
                    }
                    pieces.swap(next_pieces);
                    if (pieces.empty()) break;
                }
            }
            segs.insert(segs.end(), pieces.begin(), pieces.end());
        }
    }

    size_t total_major = 0;
    size_t total_minor = 0;
    for (size_t idx = 0; idx < n_levels; ++idx) {
        long long k = first_k + static_cast<long long>(idx);
        bool is_major = (major_step > 0) && (k % major_step == 0);
        if (is_major) total_major += level_segs[idx].size();
        else total_minor += level_segs[idx].size();
    }
    out.major_segments.reserve(total_major);
    out.minor_segments.reserve(total_minor);

    for (size_t idx = 0; idx < n_levels; ++idx) {
        const auto& segs = level_segs[idx];
        if (segs.empty()) continue;
        long long k = first_k + static_cast<long long>(idx);
        double level = static_cast<double>(k) * interval;
        bool is_major = (major_step > 0) && (k % major_step == 0);
        if (is_major) {
            out.major_segments.insert(out.major_segments.end(), segs.begin(), segs.end());
        } else {
            out.minor_segments.insert(out.minor_segments.end(), segs.begin(), segs.end());
        }
        for (auto& poly : chain_segments_to_polylines(segs)) {
            out.lines.push_back(ContourLine{level, is_major, std::move(poly)});
        }
    }
    return out;
}

ProfileResult sample_profile(
    TINEarthworkCalculator& calculator, const XY& start, const XY& end, int samples) {

    if (!std::isfinite(start.x) || !std::isfinite(start.y) ||
        !std::isfinite(end.x) || !std::isfinite(end.y)) {
        throw std::runtime_error("剖面起终点坐标包含非有限数值");
    }
    double dx = end.x - start.x, dy = end.y - start.y;
    double length = std::hypot(dx, dy);
    if (!std::isfinite(length) || length <= 1e-9) {
        throw std::runtime_error("剖面起点和终点重合，请选择不同的两点");
    }
    if (!calculator.has_tin()) {
        calculator.build_tin();
    }
    calculator.prepare_surface_index();

    int count = std::clamp(samples, 2, 20000);
    const size_t count_sz = static_cast<size_t>(count);
    ProfileResult out;
    out.start = start;
    out.end = end;
    out.length = length;
    out.is_compare = calculator.is_compare();
    out.distances.resize(count_sz);
    out.natural_z.resize(count_sz);
    out.design_z.resize(count_sz);
    out.delta_z.resize(count_sz);

    const double nan = std::numeric_limits<double>::quiet_NaN();
    std::vector<XY> bound_norm;
    AABB2D bound_box;
    if (calculator.boundary().size() >= 3) {
        bound_norm = normalize_ring(calculator.boundary());
        if (bound_norm.size() >= 3) bound_box = ring_aabb(bound_norm);
        else bound_norm.clear();
    }
    std::vector<std::vector<XY>> holes_norm;
    std::vector<AABB2D> hole_boxes;
    holes_norm.reserve(calculator.holes().size());
    hole_boxes.reserve(calculator.holes().size());
    for (const auto& h : calculator.holes()) {
        if (h.size() >= 3) {
            auto nh = normalize_ring(h);
            if (nh.size() >= 3) {
                hole_boxes.push_back(ring_aabb(nh));
                holes_norm.push_back(std::move(nh));
            }
        }
    }

    auto point_allowed = [&](const XY& p) -> bool {
        if (!bound_norm.empty()) {
            if (!bound_box.contains(p) || !point_in_ring(p, bound_norm)) return false;
        }
        for (size_t hi = 0; hi < holes_norm.size(); ++hi) {
            if (hole_boxes[hi].contains(p) && point_in_ring(p, holes_norm[hi])) return false;
        }
        return true;
    };

    const double denom_steps = static_cast<double>(count - 1);
    const double eps_t = std::min(1e-6 / length, 1e-4);
    for (int i = 0; i < count; ++i) {
        const size_t idx = static_cast<size_t>(i);
        double t = static_cast<double>(i) / denom_steps;
        double x = start.x + t * dx;
        double y = start.y + t * dy;
        out.distances[idx] = t * length;

        bool allowed = point_allowed({x, y});
        double qx = x, qy = y;
        if (!allowed && (i == 0 || i == count - 1)) {
            // 剖面端点恰好落在右/上边界边线时射线法半开约定返回 false，向剖面内侧微退复核避免丢失首尾段积分
            double nt = (i == 0) ? eps_t : (1.0 - eps_t);
            double nx = start.x + nt * dx;
            double ny = start.y + nt * dy;
            if (point_allowed({nx, ny})) {
                allowed = true;
                qx = nx;
                qy = ny;
            }
        }
        if (!allowed) {
            out.natural_z[idx] = nan;
            out.design_z[idx] = nan;
            out.delta_z[idx] = nan;
            continue;
        }

        auto [nat, des, ext] = calculator.sample_surface(qx, qy, false);
        (void)ext;
        if ((!std::isfinite(nat) || !std::isfinite(des)) && (i == 0 || i == count - 1)) {
            double nt = (i == 0) ? eps_t : (1.0 - eps_t);
            double nx = start.x + nt * dx;
            double ny = start.y + nt * dy;
            if (point_allowed({nx, ny})) {
                auto [nb, db, eb] = calculator.sample_surface(nx, ny, false);
                (void)eb;
                nat = nb;
                des = db;
            }
        }
        out.natural_z[idx] = nat;
        out.design_z[idx] = des;
        if (std::isfinite(nat) && std::isfinite(des)) {
            double dz = nat - des;
            out.delta_z[idx] = dz;
            if (dz > out.max_cut_depth) out.max_cut_depth = dz;
            if (-dz > out.max_fill_depth) out.max_fill_depth = -dz;
        } else {
            out.delta_z[idx] = nan;
        }
    }

    for (size_t i = 0; i + 1 < count_sz; ++i) {
        integrate_delta_z_interval(
            out.delta_z[i], out.delta_z[i + 1],
            out.distances[i + 1] - out.distances[i],
            out.cut_area, out.fill_area);
    }
    return out;
}

PlaneBalanceResult solve_balance_plane(
    const TINEarthworkCalculator& calculator,
    double x0, double y0, double slope_x, double slope_y,
    const SoilFactors& factors) {

    if (calculator.is_compare()) {
        throw std::runtime_error("两期对比模式没有设计面，不能求平衡斜面");
    }
    if (calculator.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能求解平衡斜面");
    }
    if (!std::isfinite(x0) || !std::isfinite(y0) ||
        !std::isfinite(slope_x) || !std::isfinite(slope_y)) {
        throw std::runtime_error("设计斜面基准点或坡度包含非有限数值");
    }
    validate_soil_factors(factors);

    std::vector<SurveyPoint> clean;
    clean.reserve(calculator.points().size());
    double res_min = std::numeric_limits<double>::infinity();
    double res_max = -std::numeric_limits<double>::infinity();
    double res_sum = 0.0;
    for (const auto& p : calculator.points()) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
            throw std::runtime_error("测点坐标或高程包含非数字值，无法求解平衡斜面");
        }
        clean.push_back(SurveyPoint{p.id, p.x, p.y, p.z, 0.0, 0.0, false});
        double tilted = (slope_x / 100.0) * (p.x - x0) + (slope_y / 100.0) * (p.y - y0);
        double diff = p.z - tilted;
        if (!std::isfinite(diff)) {
            throw std::runtime_error("设计斜面坡度或偏移量过大，数值溢出");
        }
        res_min = std::min(res_min, diff);
        res_max = std::max(res_max, diff);
        res_sum += diff;
    }
    double h_init = res_sum / static_cast<double>(clean.size());
    if (!std::isfinite(h_init) || !std::isfinite(res_min) || !std::isfinite(res_max)) {
        throw std::runtime_error("无法在当前坡度下求得挖填平衡基准高程");
    }

    TINEarthworkCalculator probe(h_init);
    probe.set_num_threads(calculator.num_threads());
    probe.add_points(clean);
    probe.set_breaklines(calculator.breaklines());
    probe.set_boundary(calculator.boundary());
    probe.set_holes(calculator.holes(), true);
    if (calculator.max_edge_length() > 0.0) {
        probe.set_max_edge_length(calculator.max_edge_length());
    }
    probe.set_design_plane(PlaneDesign{x0, y0, h_init, slope_x, slope_y});
    probe.build_tin();

    return solve_balance_plane_on_probe(
        probe, calculator.breaklines(), x0, y0, h_init, res_min, res_max,
        slope_x, slope_y, factors, /*plane_already_set=*/true);
}

PlaneBalanceResult solve_best_fit_plane(
    const TINEarthworkCalculator& calculator,
    const SoilFactors& factors) {

    if (calculator.is_compare()) {
        throw std::runtime_error("两期对比模式不支持求解最小二乘最优斜面");
    }
    if (calculator.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能求解最优斜面");
    }
    validate_soil_factors(factors);

    // 先构建计算域 TIN，在每个有效三角形上用三边中点 3 点二阶高斯积分求精确面积加权最小二乘平面
    TINEarthworkCalculator probe(0.0);
    probe.set_num_threads(calculator.num_threads());
    std::vector<SurveyPoint> clean;
    clean.reserve(calculator.points().size());
    for (const auto& p : calculator.points()) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
            throw std::runtime_error("测点坐标或高程包含非数字值，无法求解最优斜面");
        }
        clean.push_back(SurveyPoint{p.id, p.x, p.y, p.z, 0.0, 0.0, false});
    }
    probe.add_points(clean);
    probe.set_breaklines(calculator.breaklines());
    probe.set_boundary(calculator.boundary());
    probe.set_holes(calculator.holes(), true);
    if (calculator.max_edge_length() > 0.0) {
        probe.set_max_edge_length(calculator.max_edge_length());
    }
    auto res = probe.run_full_calculation();
    if (!std::isfinite(res.computed_area) || res.computed_area <= 0.0) {
        throw std::runtime_error("计算范围内有效面积为 0，无法求解最优斜面");
    }

    // 在局部坐标下按实际裁剪域 (+1) 与挖空片段 (-1) 两趟精确中心矩积分（含高程 zc 中心化），消除 CGCS2000 与高海拔大基数抵消误差，与 Python balance.py 严格一致
    const XY origin = probe.local_origin();
    const auto& clipped_regions = probe.clipped_regions();
    const auto& clipped_holes = probe.clipped_hole_regions();
    const bool has_clipped_regions = !clipped_regions.empty();
    const bool has_clipped_holes = !clipped_holes.empty();

    auto eval_poly_z_anchored = [](const std::vector<XY>& poly,
                                   const XY& lp0, const XY& lp1, const XY& lp2,
                                   double z0, double z1, double z2,
                                   std::vector<double>& out_z) {
        out_z.resize(poly.size());
        auto z_plane = linear_plane(
            {0.0, 0.0},
            {lp1.x - lp0.x, lp1.y - lp0.y},
            {lp2.x - lp0.x, lp2.y - lp0.y},
            z0, z1, z2, 1e-18);
        if (!z_plane.has_value()) {
            double z_avg = (z0 + z1 + z2) / 3.0;
            std::fill(out_z.begin(), out_z.end(), z_avg);
        } else {
            const auto [pa, pb, pc] = *z_plane;
            for (size_t i = 0; i < poly.size(); ++i) {
                out_z[i] = pa * (poly[i].x - lp0.x) + pb * (poly[i].y - lp0.y) + pc;
            }
        }
    };

    auto accum_poly_first_moments = [](const std::vector<XY>& poly, const std::vector<double>& zs,
                                       double sign,
                                       double& sum_a, double& sum_ax, double& sum_ay, double& sum_az) {
        if (poly.size() < 3 || zs.size() != poly.size()) return;
        double pa = 0.0, pax = 0.0, pay = 0.0, paz = 0.0;
        const XY& p0 = poly[0];
        const double z0 = zs[0];
        for (size_t i = 1; i + 1 < poly.size(); ++i) {
            const XY& p1 = poly[i];
            const XY& p2 = poly[i + 1];
            double a = 0.5 * ((p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y));
            if (a == 0.0) continue;
            pa += a;
            pax += a * ((p0.x + p1.x + p2.x) / 3.0);
            pay += a * ((p0.y + p1.y + p2.y) / 3.0);
            paz += a * ((z0 + zs[i] + zs[i + 1]) / 3.0);
        }
        if (pa < 0.0) {
            pa = -pa;
            pax = -pax;
            pay = -pay;
            paz = -paz;
        }
        sum_a += sign * pa;
        sum_ax += sign * pax;
        sum_ay += sign * pay;
        sum_az += sign * paz;
    };

    std::vector<double> poly_z;
    poly_z.reserve(16);

    double sum_a = 0.0, sum_ax = 0.0, sum_ay = 0.0, sum_az = 0.0;
    for (const auto& t : res.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        const XY lp0{t.p0.x - origin.x, t.p0.y - origin.y};
        const XY lp1{t.p1.x - origin.x, t.p1.y - origin.y};
        const XY lp2{t.p2.x - origin.x, t.p2.y - origin.y};

        auto reg_it = has_clipped_regions ? clipped_regions.find(t.id) : clipped_regions.end();
        if (reg_it != clipped_regions.end() && reg_it->second.size() >= 3) {
            eval_poly_z_anchored(reg_it->second, lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, poly_z);
            accum_poly_first_moments(reg_it->second, poly_z, 1.0, sum_a, sum_ax, sum_ay, sum_az);
        } else {
            double full_a = 0.5 * std::abs((lp1.x - lp0.x) * (lp2.y - lp0.y) - (lp2.x - lp0.x) * (lp1.y - lp0.y));
            sum_a += full_a;
            sum_ax += full_a * ((lp0.x + lp1.x + lp2.x) / 3.0);
            sum_ay += full_a * ((lp0.y + lp1.y + lp2.y) / 3.0);
            sum_az += full_a * ((t.p0.z + t.p1.z + t.p2.z) / 3.0);
        }
        if (has_clipped_holes) {
            auto hole_it = clipped_holes.find(t.id);
            if (hole_it != clipped_holes.end()) {
                for (const auto& hp : hole_it->second) {
                    eval_poly_z_anchored(hp, lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, poly_z);
                    accum_poly_first_moments(hp, poly_z, -1.0, sum_a, sum_ax, sum_ay, sum_az);
                }
            }
        }
    }
    if (!std::isfinite(sum_a) || !std::isfinite(sum_ax) || !std::isfinite(sum_ay) ||
        !std::isfinite(sum_az) || sum_a <= 0.0) {
        throw std::runtime_error("计算范围内有效面积为 0，无法求解最优斜面");
    }
    const double xc = sum_ax / sum_a;
    const double yc = sum_ay / sum_a;
    const double zc = sum_az / sum_a;
    const double x0 = origin.x + xc;
    const double y0 = origin.y + yc;

    // 2x2 中心协方差法方程 [cxx cxy; cxy cyy] [a; b] = [cxz; cyz]
    double cxx = 0.0, cxy = 0.0, cyy = 0.0, cxz = 0.0, cyz = 0.0;

    auto accum_tri_cov = [&](const XY& p0, const XY& p1, const XY& p2,
                             double z0, double z1, double z2, double signed_w) {
        const double mx[3] = {
            0.5 * (p0.x + p1.x) - xc,
            0.5 * (p1.x + p2.x) - xc,
            0.5 * (p2.x + p0.x) - xc
        };
        const double my[3] = {
            0.5 * (p0.y + p1.y) - yc,
            0.5 * (p1.y + p2.y) - yc,
            0.5 * (p2.y + p0.y) - yc
        };
        const double mz[3] = {
            0.5 * (z0 + z1) - zc,
            0.5 * (z1 + z2) - zc,
            0.5 * (z2 + z0) - zc
        };
        cxx += signed_w * (mx[0] * mx[0] + mx[1] * mx[1] + mx[2] * mx[2]);
        cxy += signed_w * (mx[0] * my[0] + mx[1] * my[1] + mx[2] * my[2]);
        cyy += signed_w * (my[0] * my[0] + my[1] * my[1] + my[2] * my[2]);
        cxz += signed_w * (mx[0] * mz[0] + mx[1] * mz[1] + mx[2] * mz[2]);
        cyz += signed_w * (my[0] * mz[0] + my[1] * mz[1] + my[2] * mz[2]);
    };

    auto accum_poly_cov = [&](const std::vector<XY>& poly, const std::vector<double>& zs, double sign) {
        if (poly.size() < 3 || zs.size() != poly.size()) return;
        double pa = 0.0;
        double pxx = 0.0, pxy = 0.0, pyy = 0.0, pxz = 0.0, pyz = 0.0;
        const XY& p0 = poly[0];
        const double z0 = zs[0];
        for (size_t i = 1; i + 1 < poly.size(); ++i) {
            const XY& p1 = poly[i];
            const XY& p2 = poly[i + 1];
            double a = 0.5 * ((p1.x - p0.x) * (p2.y - p0.y) - (p2.x - p0.x) * (p1.y - p0.y));
            if (a == 0.0) continue;
            pa += a;
            double w = a / 3.0;
            const double z1 = zs[i];
            const double z2 = zs[i + 1];
            const double mx[3] = {
                0.5 * (p0.x + p1.x) - xc,
                0.5 * (p1.x + p2.x) - xc,
                0.5 * (p2.x + p0.x) - xc
            };
            const double my[3] = {
                0.5 * (p0.y + p1.y) - yc,
                0.5 * (p1.y + p2.y) - yc,
                0.5 * (p2.y + p0.y) - yc
            };
            const double mz[3] = {
                0.5 * (z0 + z1) - zc,
                0.5 * (z1 + z2) - zc,
                0.5 * (z2 + z0) - zc
            };
            pxx += w * (mx[0] * mx[0] + mx[1] * mx[1] + mx[2] * mx[2]);
            pxy += w * (mx[0] * my[0] + mx[1] * my[1] + mx[2] * my[2]);
            pyy += w * (my[0] * my[0] + my[1] * my[1] + my[2] * my[2]);
            pxz += w * (mx[0] * mz[0] + mx[1] * mz[1] + mx[2] * mz[2]);
            pyz += w * (my[0] * mz[0] + my[1] * mz[1] + my[2] * mz[2]);
        }
        double sgn = (pa < 0.0) ? -sign : sign;
        cxx += sgn * pxx;
        cxy += sgn * pxy;
        cyy += sgn * pyy;
        cxz += sgn * pxz;
        cyz += sgn * pyz;
    };

    for (const auto& t : res.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        const XY lp0{t.p0.x - origin.x, t.p0.y - origin.y};
        const XY lp1{t.p1.x - origin.x, t.p1.y - origin.y};
        const XY lp2{t.p2.x - origin.x, t.p2.y - origin.y};

        auto reg_it = has_clipped_regions ? clipped_regions.find(t.id) : clipped_regions.end();
        auto hole_it = has_clipped_holes ? clipped_holes.find(t.id) : clipped_holes.end();
        const bool has_reg = (reg_it != clipped_regions.end() && reg_it->second.size() >= 3);
        const bool has_hol = (hole_it != clipped_holes.end() && !hole_it->second.empty());

        if (!has_reg && !has_hol) {
            double full_a = 0.5 * std::abs((lp1.x - lp0.x) * (lp2.y - lp0.y) - (lp2.x - lp0.x) * (lp1.y - lp0.y));
            accum_tri_cov(lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, full_a / 3.0);
            continue;
        }

        if (has_reg) {
            eval_poly_z_anchored(reg_it->second, lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, poly_z);
            accum_poly_cov(reg_it->second, poly_z, 1.0);
        } else {
            double full_a = 0.5 * std::abs((lp1.x - lp0.x) * (lp2.y - lp0.y) - (lp2.x - lp0.x) * (lp1.y - lp0.y));
            accum_tri_cov(lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, full_a / 3.0);
        }

        if (has_hol) {
            for (const auto& hp : hole_it->second) {
                eval_poly_z_anchored(hp, lp0, lp1, lp2, t.p0.z, t.p1.z, t.p2.z, poly_z);
                accum_poly_cov(hp, poly_z, -1.0);
            }
        }
    }

    const double det = cxx * cyy - cxy * cxy;
    if (!std::isfinite(cxx) || !std::isfinite(cxy) || !std::isfinite(cyy) ||
        !std::isfinite(cxz) || !std::isfinite(cyz) || !std::isfinite(det) ||
        cxx <= 0.0 || cyy <= 0.0 || std::abs(det) <= 1e-12 * std::max(cxx * cyy, 1e-30)) {
        throw std::runtime_error("计算范围过于狭长，无法确定最优斜面的坡度");
    }
    const double slope_x_rad = (cyy * cxz - cxy * cyz) / det;
    const double slope_y_rad = (cxx * cyz - cxy * cxz) / det;
    if (!std::isfinite(slope_x_rad) || !std::isfinite(slope_y_rad)) {
        throw std::runtime_error("计算范围过于狭长，无法确定最优斜面的坡度");
    }
    const double slope_x_pct = slope_x_rad * 100.0;
    const double slope_y_pct = slope_y_rad * 100.0;

    // 复用已构建完成的 probe 拓扑直接求解调平基准高程，避免重复构网
    double res_min = std::numeric_limits<double>::infinity();
    double res_max = -std::numeric_limits<double>::infinity();
    for (const auto& p : clean) {
        double tilted = (slope_x_pct / 100.0) * (p.x - x0) + (slope_y_pct / 100.0) * (p.y - y0);
        double diff = p.z - tilted;
        if (!std::isfinite(diff)) {
            throw std::runtime_error("最优斜面残差数值溢出");
        }
        res_min = std::min(res_min, diff);
        res_max = std::max(res_max, diff);
    }

    return solve_balance_plane_on_probe(
        probe, calculator.breaklines(), x0, y0, zc, res_min, res_max,
        slope_x_pct, slope_y_pct, factors, /*plane_already_set=*/false);
}

SectionMethodResult run_sections_ex(
    TINEarthworkCalculator& calculator,
    const SectionOptions& opts) {

    const double spacing = opts.spacing;
    if (!std::isfinite(spacing) || spacing <= 0.0) {
        throw std::runtime_error("断面间距必须大于 0");
    }
    if (!std::isfinite(opts.azimuth_deg) || !std::isfinite(opts.start_station_m) ||
        std::abs(opts.start_station_m) > 1e12) {
        throw std::runtime_error("断面方位角或起始里程包含非有限或越界数值");
    }
    if (!calculator.has_tin()) {
        calculator.build_tin();
    }

    const auto cov = normalize_ring(calculator.coverage_polygon());
    if (cov.size() < 3 || std::abs(signed_area(cov)) <= 1e-12) {
        throw std::runtime_error("无法确定有效测区范围，无法切分平行断面");
    }
    std::vector<XY> region = cov;
    if (!calculator.boundary().empty()) {
        auto b_norm = normalize_ring(calculator.boundary());
        if (b_norm.size() < 3 || std::abs(signed_area(b_norm)) <= 1e-12) {
            throw std::runtime_error("计算边界无效，无法切分平行断面");
        }
        if (ring_self_intersects(b_norm)) {
            throw std::runtime_error("计算边界自相交，无法切分平行断面");
        }
        region = clip_convex_polygons(b_norm, cov);
        if (region.size() < 3 || std::abs(signed_area(region)) <= 1e-12) {
            throw std::runtime_error("计算边界内没有测点覆盖，无法切分平行断面");
        }
    }
    std::vector<std::vector<XY>> holes_norm;
    std::vector<AABB2D> hole_boxes;
    holes_norm.reserve(calculator.holes().size());
    hole_boxes.reserve(calculator.holes().size());
    for (const auto& h : calculator.holes()) {
        if (h.size() >= 3) {
            auto nh = normalize_ring(h);
            if (nh.size() >= 3) {
                hole_boxes.push_back(ring_aabb(nh));
                holes_norm.push_back(std::move(nh));
            }
        }
    }

    constexpr double kPi = 3.14159265358979323846;
    double deg_mod = std::fmod(opts.azimuth_deg, 360.0);
    if (deg_mod < 0.0) deg_mod += 360.0;
    double rad = deg_mod * kPi / 180.0;
    double ux = std::cos(rad), uy = std::sin(rad);   // 推进方向（里程轴）
    if (std::abs(ux) < 1e-15) ux = 0.0;
    if (std::abs(uy) < 1e-15) uy = 0.0;
    double ulen = std::hypot(ux, uy);
    if (ulen > 0.0) { ux /= ulen; uy /= ulen; }
    if (opts.reverse_direction) {
        ux = -ux;
        uy = -uy;
    }
    double vx = -uy, vy = ux;                        // 断面横向轴

    // 以局部原点锚定投影轴，消除 CGCS2000 8 位大坐标旋转反算舍入误差
    const double anchor_x = region[0].x;
    const double anchor_y = region[0].y;
    double s_min = std::numeric_limits<double>::infinity();
    double s_max = -std::numeric_limits<double>::infinity();
    double t_min = std::numeric_limits<double>::infinity();
    double t_max = -std::numeric_limits<double>::infinity();
    for (const auto& p : region) {
        double lx = p.x - anchor_x;
        double ly = p.y - anchor_y;
        double s = lx * ux + ly * uy;
        double t = lx * vx + ly * vy;
        s_min = std::min(s_min, s);
        s_max = std::max(s_max, s);
        t_min = std::min(t_min, t);
        t_max = std::max(t_max, t);
    }

    double span_s = s_max - s_min;
    double span_t = t_max - t_min;
    if (!std::isfinite(span_s) || !std::isfinite(span_t) || span_s <= 1e-6 || span_t <= 1e-6) {
        throw std::runtime_error("测区尺寸退化，无法生成有效横断面");
    }

    // 构造桩号序列：支持起点绝对里程与整桩号网格锚定
    double max_steps_d = std::floor(span_s / spacing);
    if (!std::isfinite(max_steps_d) || max_steps_d > 500.0) {
        throw std::runtime_error("断面数量超过 500 条，请增大断面间距");
    }
    int max_steps = static_cast<int>(max_steps_d);

    std::vector<double> offsets;
    offsets.reserve(static_cast<size_t>(max_steps) + 3);
    if (opts.anchor_to_spacing_grid) {
        double scaled_start = (opts.start_station_m + 1e-6) / spacing;
        if (!std::isfinite(scaled_start)) {
            throw std::runtime_error("断面间距过小，起始里程锚定溢出");
        }
        offsets.push_back(0.0);
        double first_abs = std::ceil(scaled_start) * spacing;
        double first_off = first_abs - opts.start_station_m;
        for (int step = 0; step <= max_steps + 2; ++step) {
            double off = first_off + static_cast<double>(step) * spacing;
            if (off >= span_s - 1e-3) break;
            if (off > 1e-3) offsets.push_back(off);
        }
        if (offsets.empty() || (span_s - offsets.back()) > 1e-3) {
            offsets.push_back(span_s);
        }
    } else {
        for (int k = 0; k <= max_steps; ++k) {
            offsets.push_back(static_cast<double>(k) * spacing);
        }
        if (offsets.empty() || (span_s - offsets.back()) > 1e-3) {
            offsets.push_back(span_s);
        }
    }

    auto fmt_station = [](double abs_s) {
        if (!std::isfinite(abs_s)) return std::string("K0+000");
        bool neg = abs_s < -1e-9;
        double val = std::min(std::abs(abs_s), 1e14);
        long long total_tenths = static_cast<long long>(std::llround(val * 10.0));
        long long km = total_tenths / 10000LL;
        int rem_tenths = static_cast<int>(total_tenths % 10000LL);
        int whole_m = rem_tenths / 10;
        int tenths = rem_tenths % 10;
        std::ostringstream oss;
        if (neg && total_tenths > 0) oss << "-";
        oss << "K" << km << "+" << std::setw(3) << std::setfill('0') << whole_m;
        if (tenths > 0) {
            oss << "." << tenths;
        }
        return oss.str();
    };

    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double margin_t = std::max(1.0, 0.01 * span_t);
    const double shrink_s = std::min(1e-5, span_s * 1e-5);
    const int base_samples = std::clamp(opts.samples_per_section, 16, 4096);

    struct SectionScratch {
        std::vector<Segment> clipped;
        std::vector<Segment> next_clipped;
        std::vector<Segment> valid_segs;
    };

    auto eval_section_at = [&](double off, bool include_profile, SectionScratch& sc) -> SectionStation {
        double s = s_min + off;
        if (off <= 1e-9) s += shrink_s;
        else if (std::abs(off - span_s) <= 1e-9) s -= shrink_s;

        // 略微外延横断面直线再做严格多边形/挖空裁剪，避免边界端恰好落在 t=0/1 漏交及边口悬空丢宽
        XY line_a{anchor_x + s * ux + (t_min - margin_t) * vx, anchor_y + s * uy + (t_min - margin_t) * vy};
        XY line_b{anchor_x + s * ux + (t_max + margin_t) * vx, anchor_y + s * uy + (t_max + margin_t) * vy};

        sc.clipped = clip_segment_to_ring(line_a, line_b, region, true);
        for (size_t hi = 0; hi < holes_norm.size(); ++hi) {
            if (sc.clipped.empty()) break;
            const auto& hole = holes_norm[hi];
            const auto& hbox = hole_boxes[hi];
            sc.next_clipped.clear();
            for (const auto& seg : sc.clipped) {
                if (!hbox.overlaps_segment(seg.first, seg.second, 1e-6)) {
                    sc.next_clipped.push_back(seg);
                    continue;
                }
                auto parts = clip_segment_to_ring(seg.first, seg.second, hole, false);
                sc.next_clipped.insert(sc.next_clipped.end(), parts.begin(), parts.end());
            }
            sc.clipped.swap(sc.next_clipped);
        }

        // 过滤零长片段并按局部横向轴 t 升序排列
        sc.valid_segs.clear();
        sc.valid_segs.reserve(sc.clipped.size());
        double total_valid_w = 0.0;
        for (auto seg : sc.clipped) {
            double ta = (seg.first.x - anchor_x) * vx + (seg.first.y - anchor_y) * vy;
            double tb = (seg.second.x - anchor_x) * vx + (seg.second.y - anchor_y) * vy;
            if (ta > tb) std::swap(seg.first, seg.second);
            double len = std::hypot(seg.second.x - seg.first.x, seg.second.y - seg.first.y);
            if (len > 1e-9) {
                sc.valid_segs.push_back(seg);
                total_valid_w += len;
            }
        }
        std::sort(sc.valid_segs.begin(), sc.valid_segs.end(), [&](const Segment& a, const Segment& b) {
            double ta = (a.first.x - anchor_x) * vx + (a.first.y - anchor_y) * vy;
            double tb = (b.first.x - anchor_x) * vx + (b.first.y - anchor_y) * vy;
            return ta < tb;
        });

        SectionStation st;
        st.offset = off;
        if (include_profile) {
            st.name = fmt_station(opts.start_station_m + off);
            st.profile.is_compare = calculator.is_compare();
        }

        if (sc.valid_segs.empty() || total_valid_w <= 1e-9) {
            if (include_profile) {
                double shrink_t = std::min(1e-5, span_t * 1e-5);
                st.start = {anchor_x + s * ux + (t_min + shrink_t) * vx, anchor_y + s * uy + (t_min + shrink_t) * vy};
                st.end = {anchor_x + s * ux + (t_max - shrink_t) * vx, anchor_y + s * uy + (t_max - shrink_t) * vy};
                st.profile.start = st.start;
                st.profile.end = st.end;
                st.profile.length = std::hypot(st.end.x - st.start.x, st.end.y - st.start.y);
            }
            return st;
        }

        st.start = sc.valid_segs.front().first;
        st.end = sc.valid_segs.back().second;
        st.valid_width = total_valid_w;
        if (include_profile) {
            st.profile.start = st.start;
            st.profile.end = st.end;
            st.profile.length = std::hypot(st.end.x - st.start.x, st.end.y - st.start.y);
            const size_t est_n = static_cast<size_t>(base_samples) + sc.valid_segs.size() * 17;
            st.profile.distances.reserve(est_n);
            st.profile.natural_z.reserve(est_n);
            st.profile.design_z.reserve(est_n);
            st.profile.delta_z.reserve(est_n);
        }

        for (size_t si = 0; si < sc.valid_segs.size(); ++si) {
            const auto& seg = sc.valid_segs[si];
            double sdx = seg.second.x - seg.first.x;
            double sdy = seg.second.y - seg.first.y;
            double slen = std::hypot(sdx, sdy);
            if (slen <= 1e-9) continue;

            double d0 = (seg.first.x - st.start.x) * vx + (seg.first.y - st.start.y) * vy;
            if (include_profile && si > 0 && !st.profile.distances.empty()) {
                double mid_dist = 0.5 * (st.profile.distances.back() + d0);
                st.profile.distances.push_back(mid_dist);
                st.profile.natural_z.push_back(nan);
                st.profile.design_z.push_back(nan);
                st.profile.delta_z.push_back(nan);
            }

            int km = std::max(16, static_cast<int>(std::llround(static_cast<double>(base_samples) * (slen / total_valid_w))));
            const double eps_in = std::min(1e-6, 1e-4 * slen);
            const double denom_km = static_cast<double>(km - 1);

            size_t seg_start_idx = st.profile.distances.size();
            double prev_dist = 0.0;
            double prev_dz = nan;

            for (int j = 0; j < km; ++j) {
                double frac = static_cast<double>(j) / denom_km;
                double qfrac = frac;
                if (j == 0) qfrac = eps_in / slen;
                else if (j == km - 1) qfrac = 1.0 - eps_in / slen;

                double qx = seg.first.x + qfrac * sdx;
                double qy = seg.first.y + qfrac * sdy;
                const auto [nat_raw, des_raw, ext1] = calculator.sample_surface(qx, qy, false);
                (void)ext1;
                double nat = nat_raw;
                double des = des_raw;
                if ((!std::isfinite(nat) || !std::isfinite(des)) && (j == 0 || j == km - 1)) {
                    // 极少数边界顶点处于包络边微差处，向段内略退再试
                    double backup = std::min(1e-3, 1e-2 * slen) / slen;
                    double bfrac = (j == 0) ? backup : (1.0 - backup);
                    const auto [nb, db, ext2] = calculator.sample_surface(
                        seg.first.x + bfrac * sdx, seg.first.y + bfrac * sdy, false);
                    (void)ext2;
                    nat = nb;
                    des = db;
                }

                double cur_dist = d0 + frac * slen;
                bool valid_sample = std::isfinite(nat) && std::isfinite(des);
                double cur_dz = valid_sample ? (nat - des) : nan;

                if (include_profile) {
                    st.profile.distances.push_back(cur_dist);
                    st.profile.natural_z.push_back(nat);
                    st.profile.design_z.push_back(des);
                    st.profile.delta_z.push_back(cur_dz);
                    if (valid_sample) {
                        if (cur_dz > st.profile.max_cut_depth) st.profile.max_cut_depth = cur_dz;
                        if (-cur_dz > st.profile.max_fill_depth) st.profile.max_fill_depth = -cur_dz;
                    }
                } else {
                    if (j > 0) {
                        integrate_delta_z_interval(
                            prev_dz, cur_dz, cur_dist - prev_dist,
                            st.profile.cut_area, st.profile.fill_area);
                    }
                    prev_dist = cur_dist;
                    prev_dz = cur_dz;
                }
            }

            if (include_profile) {
                // 对该裁剪段内部逐小区间做含零线解析剖分的梯形面积积分
                for (size_t k = seg_start_idx; k + 1 < st.profile.distances.size(); ++k) {
                    integrate_delta_z_interval(
                        st.profile.delta_z[k], st.profile.delta_z[k + 1],
                        st.profile.distances[k + 1] - st.profile.distances[k],
                        st.profile.cut_area, st.profile.fill_area);
                }
            }
        }

        st.cut_area = st.profile.cut_area;
        st.fill_area = st.profile.fill_area;
        st.max_cut = st.profile.max_cut_depth;
        st.max_fill = st.profile.max_fill_depth;
        return st;
    };

    calculator.prepare_surface_index();

    const size_t n_stations = offsets.size();
    const size_t n_mids = (opts.use_prismoidal && n_stations > 1) ? (n_stations - 1) : 0;

    SectionMethodResult res;
    res.spacing = spacing;
    res.azimuth_deg = opts.azimuth_deg;
    res.total_length = span_s;
    res.start_station_m = opts.start_station_m;
    res.used_prismoidal = opts.use_prismoidal;
    res.stations.resize(n_stations);

    std::vector<double> mid_cut_area(n_mids, 0.0);
    std::vector<double> mid_fill_area(n_mids, 0.0);

    const size_t total_evals = n_stations + n_mids;
    const unsigned sec_threads = detail::resolve_thread_count(
        calculator.num_threads(), total_evals, 12);
    detail::parallel_for_chunks(total_evals, sec_threads, [&](unsigned /*tid*/, size_t begin, size_t end) {
        SectionScratch sc;
        for (size_t idx = begin; idx < end; ++idx) {
            if (idx < n_stations) {
                res.stations[idx] = eval_section_at(offsets[idx], /*include_profile=*/true, sc);
            } else {
                const size_t m = idx - n_stations;
                const double mid_off = 0.5 * (offsets[m] + offsets[m + 1]);
                SectionStation mid = eval_section_at(mid_off, /*include_profile=*/false, sc);
                mid_cut_area[m] = mid.cut_area;
                mid_fill_area[m] = mid.fill_area;
            }
        }
    });

    // 累加各段土方工程量：平均断面法或中截面棱柱体公式 V = (L/6)*(A1 + 4*Am + A2)（严格顺序累加保证位级确定性）
    for (size_t i = 1; i < n_stations; ++i) {
        double ds = res.stations[i].offset - res.stations[i - 1].offset;
        if (ds <= 0.0) continue;
        double vc = 0.0, vf = 0.0;
        if (opts.use_prismoidal) {
            vc = (ds / 6.0) * (res.stations[i - 1].cut_area + 4.0 * mid_cut_area[i - 1] + res.stations[i].cut_area);
            vf = (ds / 6.0) * (res.stations[i - 1].fill_area + 4.0 * mid_fill_area[i - 1] + res.stations[i].fill_area);
        } else {
            vc = 0.5 * (res.stations[i - 1].cut_area + res.stations[i].cut_area) * ds;
            vf = 0.5 * (res.stations[i - 1].fill_area + res.stations[i].fill_area) * ds;
        }
        res.stations[i].seg_cut_vol = vc;
        res.stations[i].seg_fill_vol = vf;
        res.total_cut += vc;
        res.total_fill += vf;
    }
    return res;
}

SectionMethodResult run_sections(
    TINEarthworkCalculator& calculator,
    double spacing,
    double azimuth_deg,
    int samples_per_section) {

    SectionOptions opts;
    opts.spacing = spacing;
    opts.azimuth_deg = azimuth_deg;
    opts.samples_per_section = samples_per_section;
    return run_sections_ex(calculator, opts);
}

} // namespace tin
