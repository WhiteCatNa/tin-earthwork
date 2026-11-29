#include "core/engineering.hpp"
#include "core/geometry.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <iomanip>
#include <limits>
#include <map>
#include <queue>
#include <sstream>
#include <stdexcept>

namespace tin {

namespace {

std::vector<double> eval_plane_on_poly(
    const std::vector<XY>& poly,
    const XY& p0, const XY& p1, const XY& p2,
    double v0, double v1, double v2) {
    std::vector<double> vals(poly.size(), 0.0);
    auto pl = linear_plane(p0, p1, p2, v0, v1, v2, 1e-18);
    if (!pl.has_value()) {
        double avg = (v0 + v1 + v2) / 3.0;
        std::fill(vals.begin(), vals.end(), avg);
        return vals;
    }
    auto [a, b, c] = *pl;
    for (size_t i = 0; i < poly.size(); ++i) {
        vals[i] = a * poly[i].x + b * poly[i].y + c;
    }
    return vals;
}

double integrate_above(const std::vector<XY>& poly, const std::vector<double>& vals, double threshold) {
    if (poly.size() < 3) return 0.0;
    std::vector<double> shifted(vals.size());
    bool any_pos = false;
    for (size_t i = 0; i < vals.size(); ++i) {
        shifted[i] = vals[i] - threshold;
        if (shifted[i] > 0.0) any_pos = true;
    }
    if (!any_pos) return 0.0;
    auto [clipped, cvals] = clip_by_sign(poly, shifted, true);
    if (clipped.size() < 3) return 0.0;
    auto [area, vol] = polygon_integral(clipped, cvals);
    (void)area;
    return std::max(0.0, vol);
}

XY polygon_centroid(const std::vector<XY>& poly) {
    if (poly.empty()) return {0.0, 0.0};
    double sx = 0.0, sy = 0.0;
    for (const auto& p : poly) {
        sx += p.x;
        sy += p.y;
    }
    double inv = 1.0 / static_cast<double>(poly.size());
    return {sx * inv, sy * inv};
}

std::string fmt1(double v) {
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1) << v;
    return oss.str();
}

} // namespace

StrataResult compute_strata_volumes(
    const CalculationResult& tin_result,
    StrataMode mode,
    const std::vector<double>& boundaries_in,
    const std::vector<std::string>& layer_names) {

    std::vector<double> bnds;
    for (double b : boundaries_in) {
        if (!std::isfinite(b)) continue;
        if (mode == StrataMode::ByDepth && b <= 1e-9) continue;
        bnds.push_back(b);
    }
    std::sort(bnds.begin(), bnds.end());
    bnds.erase(std::unique(bnds.begin(), bnds.end(), [](double a, double b) {
        return std::abs(a - b) < 1e-9;
    }), bnds.end());

    const size_t n_layers = bnds.size() + 1;
    const double inf = std::numeric_limits<double>::infinity();

    StrataResult out;
    out.mode = mode;
    out.boundaries = bnds;
    out.total_cut = tin_result.total_cut;
    out.total_fill = tin_result.total_fill;
    out.layers.resize(n_layers);

    for (size_t i = 0; i < n_layers; ++i) {
        auto& lr = out.layers[i];
        if (mode == StrataMode::ByDepth) {
            lr.lower_bound = (i == 0) ? 0.0 : bnds[i - 1];
            lr.upper_bound = (i + 1 == n_layers) ? inf : bnds[i];
            if (i < layer_names.size() && !layer_names[i].empty()) {
                lr.name = layer_names[i];
            } else if (i + 1 == n_layers) {
                lr.name = "深层 > " + fmt1(lr.lower_bound) + " m";
            } else {
                lr.name = "深度 " + fmt1(lr.lower_bound) + " ~ " + fmt1(lr.upper_bound) + " m";
            }
        } else {
            lr.lower_bound = (i == 0) ? -inf : bnds[i - 1];
            lr.upper_bound = (i + 1 == n_layers) ? inf : bnds[i];
            if (i < layer_names.size() && !layer_names[i].empty()) {
                lr.name = layer_names[i];
            } else if (i == 0) {
                lr.name = "标高 < " + fmt1(lr.upper_bound) + " m";
            } else if (i + 1 == n_layers) {
                lr.name = "标高 >= " + fmt1(lr.lower_bound) + " m";
            } else {
                lr.name = "标高 " + fmt1(lr.lower_bound) + " ~ " + fmt1(lr.upper_bound) + " m";
            }
        }
    }

    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || t.area <= 0.0) continue;
        XY p0{t.p0.x, t.p0.y};
        XY p1{t.p1.x, t.p1.y};
        XY p2{t.p2.x, t.p2.y};
        std::vector<XY> full_tri = {p0, p1, p2};

        auto accumulate_part = [&](const std::vector<XY>& poly, double target_vol, bool is_cut) {
            if (target_vol <= 1e-12 || poly.size() < 3) return;
            auto z_nat = eval_plane_on_poly(poly, p0, p1, p2, t.p0.z, t.p1.z, t.p2.z);
            auto z_des = eval_plane_on_poly(poly, p0, p1, p2, t.p0.design_z, t.p1.design_z, t.p2.design_z);

            std::vector<double> layer_vols(n_layers, 0.0);
            if (mode == StrataMode::ByDepth) {
                std::vector<double> depth(poly.size());
                for (size_t k = 0; k < poly.size(); ++k) {
                    depth[k] = is_cut ? (z_nat[k] - z_des[k]) : (z_des[k] - z_nat[k]);
                }
                std::vector<double> above(bnds.size() + 1, 0.0);
                above[0] = integrate_above(poly, depth, 0.0);
                for (size_t b = 0; b < bnds.size(); ++b) {
                    above[b + 1] = integrate_above(poly, depth, bnds[b]);
                }
                for (size_t i = 0; i < n_layers; ++i) {
                    double hi_v = (i + 1 < above.size()) ? above[i + 1] : 0.0;
                    layer_vols[i] = std::max(0.0, above[i] - hi_v);
                }
            } else {
                // 精确伸缩恒等式：在挖方多边形(z_nat >= z_des)上，每高程带体积 = ∫(F(z_nat) - F(z_des)) dA
                const auto& z_hi_surf = is_cut ? z_nat : z_des;
                const auto& z_lo_surf = is_cut ? z_des : z_nat;
                std::vector<double> diff_total(poly.size());
                for (size_t k = 0; k < poly.size(); ++k) {
                    diff_total[k] = std::max(0.0, z_hi_surf[k] - z_lo_surf[k]);
                }
                double v_tot = integrate_above(poly, diff_total, 0.0);
                std::vector<double> above_b(bnds.size(), 0.0);
                for (size_t b = 0; b < bnds.size(); ++b) {
                    double a_hi = integrate_above(poly, z_hi_surf, bnds[b]);
                    double a_lo = integrate_above(poly, z_lo_surf, bnds[b]);
                    above_b[b] = std::max(0.0, a_hi - a_lo);
                }
                for (size_t i = 0; i < n_layers; ++i) {
                    double v_ge_lo = (i == 0) ? v_tot : above_b[i - 1];
                    double v_ge_hi = (i + 1 == n_layers) ? 0.0 : above_b[i];
                    layer_vols[i] = std::max(0.0, v_ge_lo - v_ge_hi);
                }
            }

            double sum_lv = 0.0;
            for (double v : layer_vols) sum_lv += v;
            double scale = (sum_lv > 1e-12) ? (target_vol / sum_lv) : 0.0;
            for (size_t i = 0; i < n_layers; ++i) {
                if (is_cut) out.layers[i].cut_volume += layer_vols[i] * scale;
                else out.layers[i].fill_volume += layer_vols[i] * scale;
            }
        };

        if (t.cut_volume > 1e-12) {
            const auto& cpoly = !t.cut_polygon.empty() ? t.cut_polygon : full_tri;
            accumulate_part(cpoly, t.cut_volume, true);
        }
        if (t.fill_volume > 1e-12) {
            const auto& fpoly = !t.fill_polygon.empty() ? t.fill_polygon : full_tri;
            accumulate_part(fpoly, t.fill_volume, false);
        }
    }

    for (auto& lr : out.layers) {
        lr.cut_ratio = (out.total_cut > 1e-9) ? (lr.cut_volume / out.total_cut) : 0.0;
        lr.fill_ratio = (out.total_fill > 1e-9) ? (lr.fill_volume / out.total_fill) : 0.0;
    }
    return out;
}

HaulPlanResult compute_haul_plan(
    const CalculationResult& tin_result,
    int grid_cols,
    int grid_rows,
    const HaulCostParams& cost_params) {

    grid_cols = std::clamp(grid_cols, 1, 12);
    grid_rows = std::clamp(grid_rows, 1, 12);

    HaulPlanResult out;
    out.grid_cols = grid_cols;
    out.grid_rows = grid_rows;
    out.total_cut = tin_result.total_cut;
    out.total_fill = tin_result.total_fill;

    double xmin = 1e30, xmax = -1e30, ymin = 1e30, ymax = -1e30;
    bool any_tri = false;
    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || t.area <= 0.0) continue;
        any_tri = true;
        for (const auto* p : {&t.p0, &t.p1, &t.p2}) {
            xmin = std::min(xmin, p->x);
            xmax = std::max(xmax, p->x);
            ymin = std::min(ymin, p->y);
            ymax = std::max(ymax, p->y);
        }
    }
    if (!any_tri) return out;

    double dx = std::max(xmax - xmin, 1e-6);
    double dy = std::max(ymax - ymin, 1e-6);
    double compact = std::max(tin_result.soil_balance.factors.compact, 1e-6);

    struct ZoneAcc {
        double cut = 0.0, fill = 0.0;
        double cx = 0.0, cy = 0.0;
        double fx = 0.0, fy = 0.0;
    };
    std::vector<ZoneAcc> acc(static_cast<size_t>(grid_rows * grid_cols));

    auto locate_zone = [&](const XY& pt) -> int {
        int c = static_cast<int>(std::floor((pt.x - xmin) / dx * grid_cols));
        int r = static_cast<int>(std::floor((pt.y - ymin) / dy * grid_rows));
        c = std::clamp(c, 0, grid_cols - 1);
        r = std::clamp(r, 0, grid_rows - 1);
        return r * grid_cols + c;
    };

    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || t.area <= 0.0) continue;
        XY tri_c{(t.p0.x + t.p1.x + t.p2.x) / 3.0, (t.p0.y + t.p1.y + t.p2.y) / 3.0};
        if (t.cut_volume > 1e-12) {
            XY c = !t.cut_polygon.empty() ? polygon_centroid(t.cut_polygon) : tri_c;
            int idx = locate_zone(c);
            acc[idx].cut += t.cut_volume;
            acc[idx].cx += t.cut_volume * c.x;
            acc[idx].cy += t.cut_volume * c.y;
        }
        if (t.fill_volume > 1e-12) {
            XY c = !t.fill_polygon.empty() ? polygon_centroid(t.fill_polygon) : tri_c;
            int idx = locate_zone(c);
            acc[idx].fill += t.fill_volume;
            acc[idx].fx += t.fill_volume * c.x;
            acc[idx].fy += t.fill_volume * c.y;
        }
    }

    for (int r = 0; r < grid_rows; ++r) {
        for (int c = 0; c < grid_cols; ++c) {
            int idx = r * grid_cols + c;
            const auto& a = acc[idx];
            if (a.cut <= 1e-9 && a.fill <= 1e-9) continue;
            HaulZone z;
            z.id = static_cast<int>(out.zones.size());
            z.row = r + 1;
            z.col = c + 1;
            z.name = "Z" + std::to_string(r + 1) + "-" + std::to_string(c + 1);
            z.cut_volume = a.cut;
            z.fill_volume = a.fill;
            double fill_nat = a.fill / compact;
            z.internal_balance = std::min(a.cut, fill_nat);
            z.net_surplus = a.cut - fill_nat;
            z.cut_centroid = (a.cut > 1e-9) ? XY{a.cx / a.cut, a.cy / a.cut}
                                            : XY{xmin + (c + 0.5) * dx / grid_cols, ymin + (r + 0.5) * dy / grid_rows};
            z.fill_centroid = (a.fill > 1e-9) ? XY{a.fx / a.fill, a.fy / a.fill}
                                              : XY{xmin + (c + 0.5) * dx / grid_cols, ymin + (r + 0.5) * dy / grid_rows};
            out.internal_balanced += z.internal_balance;
            out.zones.push_back(std::move(z));
        }
    }

    // 供需分区列表（自然方）
    std::vector<int> sup_ids, dem_ids;
    std::vector<double> sup_rem, dem_rem;
    for (const auto& z : out.zones) {
        if (z.net_surplus > 1e-6) {
            sup_ids.push_back(z.id);
            sup_rem.push_back(z.net_surplus);
        } else if (z.net_surplus < -1e-6) {
            dem_ids.push_back(z.id);
            dem_rem.push_back(-z.net_surplus);
        }
    }

    const size_t ns = sup_ids.size();
    const size_t nd = dem_ids.size();
    std::vector<std::vector<double>> dist(ns, std::vector<double>(nd, 0.0));
    std::vector<std::vector<double>> alloc(ns, std::vector<double>(nd, 0.0));

    for (size_t s = 0; s < ns; ++s) {
        const auto& zs = out.zones[sup_ids[s]];
        for (size_t d = 0; d < nd; ++d) {
            const auto& zd = out.zones[dem_ids[d]];
            dist[s][d] = std::hypot(zs.cut_centroid.x - zd.fill_centroid.x,
                                    zs.cut_centroid.y - zd.fill_centroid.y);
        }
    }

    // 精确最小费用最大流（Successive Shortest Path + SPFA），保证全局 LP 最优且零负权增广圈
    if (ns > 0 && nd > 0) {
        const int SRC = static_cast<int>(ns + nd);
        const int SNK = SRC + 1;
        const int V = SNK + 1;
        constexpr double FLOW_EPS = 1e-10;
        constexpr double COST_EPS = 1e-10;
        constexpr double INF_CAP = 1e30;

        struct FlowEdge {
            int to = 0;
            int rev = 0;
            double cap = 0.0;
            double cost = 0.0;
        };
        std::vector<std::vector<FlowEdge>> graph(V);
        auto add_edge = [&](int u, int v, double cap, double cost) {
            int ru = static_cast<int>(graph[v].size());
            int rv = static_cast<int>(graph[u].size());
            graph[u].push_back({v, ru, cap, cost});
            graph[v].push_back({u, rv, 0.0, -cost});
        };

        for (size_t s = 0; s < ns; ++s) {
            add_edge(SRC, static_cast<int>(s), sup_rem[s], 0.0);
        }
        std::vector<std::vector<int>> pair_edge_idx(ns, std::vector<int>(nd, -1));
        for (size_t s = 0; s < ns; ++s) {
            for (size_t d = 0; d < nd; ++d) {
                pair_edge_idx[s][d] = static_cast<int>(graph[s].size());
                add_edge(static_cast<int>(s), static_cast<int>(ns + d), INF_CAP, dist[s][d]);
            }
        }
        for (size_t d = 0; d < nd; ++d) {
            add_edge(static_cast<int>(ns + d), SNK, dem_rem[d], 0.0);
        }

        std::vector<double> dvec(V);
        std::vector<int> prev_v(V), prev_e(V);
        std::vector<bool> in_q(V);
        std::queue<int> q;

        while (true) {
            std::fill(dvec.begin(), dvec.end(), std::numeric_limits<double>::infinity());
            std::fill(prev_v.begin(), prev_v.end(), -1);
            std::fill(in_q.begin(), in_q.end(), false);
            while (!q.empty()) q.pop();

            dvec[SRC] = 0.0;
            q.push(SRC);
            in_q[SRC] = true;

            while (!q.empty()) {
                int u = q.front();
                q.pop();
                in_q[u] = false;
                for (int ei = 0; ei < static_cast<int>(graph[u].size()); ++ei) {
                    const auto& e = graph[u][ei];
                    if (e.cap <= FLOW_EPS) continue;
                    double ndist = dvec[u] + e.cost;
                    if (ndist + COST_EPS < dvec[e.to]) {
                        dvec[e.to] = ndist;
                        prev_v[e.to] = u;
                        prev_e[e.to] = ei;
                        if (!in_q[e.to]) {
                            q.push(e.to);
                            in_q[e.to] = true;
                        }
                    }
                }
            }

            if (!std::isfinite(dvec[SNK]) || prev_v[SNK] == -1) break;

            double push = INF_CAP;
            for (int v = SNK; v != SRC; v = prev_v[v]) {
                const auto& e = graph[prev_v[v]][prev_e[v]];
                push = std::min(push, e.cap);
            }
            if (push <= FLOW_EPS) break;

            for (int v = SNK; v != SRC; v = prev_v[v]) {
                auto& e = graph[prev_v[v]][prev_e[v]];
                e.cap -= push;
                graph[v][e.rev].cap += push;
            }
        }

        for (size_t s = 0; s < ns; ++s) {
            for (size_t d = 0; d < nd; ++d) {
                const auto& fwd = graph[s][pair_edge_idx[s][d]];
                double sent = graph[ns + d][fwd.rev].cap;
                if (sent > 1e-9) {
                    alloc[s][d] = sent;
                    sup_rem[s] = std::max(0.0, sup_rem[s] - sent);
                    dem_rem[d] = std::max(0.0, dem_rem[d] - sent);
                }
            }
        }
    }

    for (size_t s = 0; s < ns; ++s) {
        out.export_surplus += sup_rem[s];
        const auto& zs = out.zones[sup_ids[s]];
        for (size_t d = 0; d < nd; ++d) {
            if (alloc[s][d] <= 1e-6) continue;
            const auto& zd = out.zones[dem_ids[d]];
            HaulFlow fl;
            fl.from_zone_id = zs.id;
            fl.to_zone_id = zd.id;
            fl.from_name = zs.name;
            fl.to_name = zd.name;
            fl.from_xy = zs.cut_centroid;
            fl.to_xy = zd.fill_centroid;
            fl.volume = alloc[s][d];
            fl.distance = dist[s][d];
            out.cross_zone_hauled += fl.volume;
            out.total_work_m3_m += fl.volume * fl.distance;
            out.flows.push_back(std::move(fl));
        }
    }
    for (size_t d = 0; d < nd; ++d) {
        out.borrow_deficit += dem_rem[d];
    }

    std::sort(out.flows.begin(), out.flows.end(), [](const HaulFlow& a, const HaulFlow& b) {
        return a.volume > b.volume;
    });

    if (out.cross_zone_hauled > 1e-9) {
        out.avg_haul_distance = out.total_work_m3_m / out.cross_zone_hauled;
    }

    double loose = tin_result.soil_balance.factors.loose;
    out.estimated_cost =
        out.total_cut * cost_params.cut_unit_cost +
        out.total_fill * cost_params.fill_unit_cost +
        (out.total_work_m3_m / 100.0) * cost_params.haul_per_m3_100m +
        (out.export_surplus * loose) * cost_params.export_unit_cost +
        out.borrow_deficit * cost_params.borrow_unit_cost;

    return out;
}

SlopeGradingResult compute_slope_grading(
    const TINEarthworkCalculator& calculator,
    double cut_ratio,
    double fill_ratio,
    double sample_step) {

    if (cut_ratio <= 0.0 || fill_ratio <= 0.0) {
        throw std::runtime_error("挖方/填方放坡坡比必须大于 0");
    }
    if (!calculator.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行放坡设计");
    }
    sample_step = std::max(0.5, sample_step);

    std::vector<XY> ring = calculator.boundary().size() >= 3
                               ? normalize_ring(calculator.boundary())
                               : normalize_ring(calculator.coverage_polygon());
    if (ring.size() < 3) {
        throw std::runtime_error("缺少有效平台边界，无法进行周边放坡");
    }
    // 确保逆时针方向（内部在左侧，外法向量为 (dy, -dx)）
    if (signed_area(ring) < 0.0) {
        std::reverse(ring.begin(), ring.end());
    }

    SlopeGradingResult out;
    out.cut_ratio = cut_ratio;
    out.fill_ratio = fill_ratio;
    out.platform_ring = ring;

    struct EdgeSample {
        XY base;
        XY daylight;
        double width = 0.0;
        double height = 0.0; // >0 挖方边坡, <0 填方边坡
    };

    const size_t n = ring.size();
    int tick_counter = 0;

    for (size_t i = 0; i < n; ++i) {
        XY a = ring[i];
        XY b = ring[(i + 1) % n];
        double ex = b.x - a.x;
        double ey = b.y - a.y;
        double elen = std::hypot(ex, ey);
        if (elen <= 1e-6) continue;
        out.perimeter += elen;

        XY normal{ey / elen, -ex / elen}; // 指向平台外侧
        int segs = std::max(1, static_cast<int>(std::ceil(elen / sample_step)));
        std::vector<EdgeSample> samples(static_cast<size_t>(segs + 1));

        for (int k = 0; k <= segs; ++k) {
            double t = static_cast<double>(k) / static_cast<double>(segs);
            XY p{a.x + t * ex, a.y + t * ey};
            auto [zn0, zd0, _ok0] = calculator.sample_surface(p.x, p.y, true);
            (void)_ok0;
            if (!std::isfinite(zn0) || !std::isfinite(zd0)) {
                samples[k] = {p, p, 0.0, 0.0};
                continue;
            }
            double h0 = zn0 - zd0;
            bool is_cut = (h0 >= 0.0);
            double m = is_cut ? cut_ratio : fill_ratio;
            double w = std::abs(h0) * m;
            double h_eff = h0;

            // 沿外法向迭代求解坡面与自然地面的交线（最多 6 次阻尼不动点迭代）
            for (int it = 0; it < 6 && w > 1e-4; ++it) {
                XY q{p.x + normal.x * w, p.y + normal.y * w};
                auto [zn_q, _zd_q, _ok_q] = calculator.sample_surface(q.x, q.y, true);
                (void)_zd_q;
                (void)_ok_q;
                if (!std::isfinite(zn_q)) break;
                double dh = is_cut ? (zn_q - zd0) : (zd0 - zn_q);
                double w_next = std::clamp(std::max(0.0, dh) * m, 0.0, 200.0);
                w = 0.5 * w + 0.5 * w_next;
                h_eff = is_cut ? std::max(0.0, dh) : -std::max(0.0, dh);
            }

            XY dl{p.x + normal.x * w, p.y + normal.y * w};
            samples[k] = {p, dl, w, h_eff};
            out.max_slope_width = std::max(out.max_slope_width, w);
        }

        for (int k = 0; k < segs; ++k) {
            const auto& s0 = samples[k];
            const auto& s1 = samples[k + 1];
            double ds = elen / static_cast<double>(segs);
            out.slope_footprint_area += 0.5 * (s0.width + s1.width) * ds;

            double a0 = 0.5 * s0.width * std::abs(s0.height);
            double a1 = 0.5 * s1.width * std::abs(s1.height);
            double seg_vol = 0.5 * (a0 + a1) * ds;
            if (s0.height + s1.height >= 0.0) out.slope_cut_volume += seg_vol;
            else out.slope_fill_volume += seg_vol;

            out.daylight_ring.push_back(s0.daylight);
            if (s0.width > 0.2) {
                // 经典 CASS 示坡线：长短交替垂直短线
                double ratio = (tick_counter % 2 == 0) ? 0.92 : 0.48;
                XY tip{s0.base.x + (s0.daylight.x - s0.base.x) * ratio,
                       s0.base.y + (s0.daylight.y - s0.base.y) * ratio};
                out.slope_ticks.push_back({s0.base, tip});
                ++tick_counter;
            }
        }
    }

    return out;
}

CorridorResult compute_corridor_earthwork(
    const TINEarthworkCalculator& calculator,
    const std::vector<XY>& alignment,
    const CorridorParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    if (!calculator.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行线性廊道算量");
    }
    if (alignment.size() < 2) {
        throw std::runtime_error("线性廊道中线至少需要 2 个折点");
    }

    double step = std::max(1.0, params.station_step);
    double W = std::max(1.0, params.road_width);
    double mc = std::max(0.05, params.cut_slope);
    double mf = std::max(0.05, params.fill_slope);
    double max_g = std::max(0.0, std::abs(params.max_grade_pct));
    double compact = std::max(0.5, calculator.soil_factors().compact);

    struct BaseSample {
        double s = 0.0;
        XY center;
        XY normal;
        double ground_z = 0.0;
    };
    std::vector<BaseSample> base_samples;

    // 沿多段线中线等桩号采样原地面高程（兼顾横坡左右路肩平均高程）
    double total_len = 0.0;
    std::vector<double> cum_s(alignment.size(), 0.0);
    for (size_t i = 1; i < alignment.size(); ++i) {
        total_len += std::hypot(alignment[i].x - alignment[i - 1].x,
                                alignment[i].y - alignment[i - 1].y);
        cum_s[i] = total_len;
    }
    if (total_len <= 1e-6) {
        throw std::runtime_error("廊道中线总长度过短，无法生成断面");
    }

    auto sample_along = [&](double s_target, XY& out_c, XY& out_n) {
        s_target = std::clamp(s_target, 0.0, total_len);
        for (size_t i = 1; i < alignment.size(); ++i) {
            if (s_target <= cum_s[i] + 1e-9 || i + 1 == alignment.size()) {
                double seg_len = std::max(1e-9, cum_s[i] - cum_s[i - 1]);
                double u = std::clamp((s_target - cum_s[i - 1]) / seg_len, 0.0, 1.0);
                double dx = (alignment[i].x - alignment[i - 1].x) / seg_len;
                double dy = (alignment[i].y - alignment[i - 1].y) / seg_len;
                out_c = {alignment[i - 1].x + u * (alignment[i].x - alignment[i - 1].x),
                         alignment[i - 1].y + u * (alignment[i].y - alignment[i - 1].y)};
                out_n = {-dy, dx};
                return;
            }
        }
        out_c = alignment.back();
        out_n = {0.0, 1.0};
    };

    for (double s = 0.0; s < total_len - 1e-6; s += step) {
        XY c{}, n{};
        sample_along(s, c, n);
        auto [zc, _dc, _okc] = calculator.sample_surface(c.x, c.y, true);
        (void)_dc; (void)_okc;
        if (!std::isfinite(zc)) continue;
        double hw = 0.5 * W;
        auto [zl, _dl, _okl] = calculator.sample_surface(c.x + n.x * hw, c.y + n.y * hw, true);
        auto [zr, _dr, _okr] = calculator.sample_surface(c.x - n.x * hw, c.y - n.y * hw, true);
        (void)_dl; (void)_okl; (void)_dr; (void)_okr;
        double gz = zc;
        if (std::isfinite(zl) && std::isfinite(zr)) {
            gz = 0.5 * zc + 0.25 * zl + 0.25 * zr;
        }
        base_samples.push_back({s, c, n, gz});
    }
    {
        XY c{}, n{};
        sample_along(total_len, c, n);
        auto [zc, _dc, _okc] = calculator.sample_surface(c.x, c.y, true);
        (void)_dc; (void)_okc;
        if (std::isfinite(zc)) {
            double hw = 0.5 * W;
            auto [zl, _dl, _okl] = calculator.sample_surface(c.x + n.x * hw, c.y + n.y * hw, true);
            auto [zr, _dr, _okr] = calculator.sample_surface(c.x - n.x * hw, c.y - n.y * hw, true);
            (void)_dl; (void)_okl; (void)_dr; (void)_okr;
            double gz = (std::isfinite(zl) && std::isfinite(zr)) ? (0.5 * zc + 0.25 * zl + 0.25 * zr) : zc;
            base_samples.push_back({total_len, c, n, gz});
        }
    }
    if (base_samples.size() < 2) {
        throw std::runtime_error("有效廊道采样断面不足 2 个");
    }

    auto eval_line = [&](double h0, double g_pct, CorridorResult* fill_out) -> double {
        double g_slope = g_pct / 100.0;
        double tot_cut = 0.0, tot_fill = 0.0, cum = 0.0;
        double max_m = 0.0, min_m = 0.0;
        double prev_ca = 0.0, prev_fa = 0.0, prev_s = base_samples[0].s, prev_cum = 0.0;

        if (fill_out) {
            fill_out->stations.clear();
            fill_out->stations.reserve(base_samples.size());
            fill_out->balance_chainages.clear();
        }

        for (size_t i = 0; i < base_samples.size(); ++i) {
            const auto& bs = base_samples[i];
            double dz = h0 + g_slope * bs.s;
            double h = bs.ground_z - dz;
            double ca = 0.0, fa = 0.0, hw = 0.5 * W;
            if (h >= 0.0) {
                ca = h * (W + mc * h);
                hw = 0.5 * W + mc * h;
            } else {
                double hf = -h;
                fa = hf * (W + mf * hf);
                hw = 0.5 * W + mf * hf;
            }
            double sc = 0.0, sf = 0.0;
            if (i > 0) {
                double ds = bs.s - prev_s;
                sc = 0.5 * (prev_ca + ca) * ds;
                sf = 0.5 * (prev_fa + fa) * ds;
                tot_cut += sc;
                tot_fill += sf;
                cum += sc - sf / compact;
                max_m = std::max(max_m, cum);
                min_m = std::min(min_m, cum);
                if (fill_out && ((prev_cum < -1e-6 && cum >= 0.0) || (prev_cum > 1e-6 && cum <= 0.0))) {
                    double den = cum - prev_cum;
                    double frac = (std::abs(den) > 1e-12) ? (-prev_cum / den) : 0.5;
                    fill_out->balance_chainages.push_back(prev_s + std::clamp(frac, 0.0, 1.0) * ds);
                }
            }
            if (fill_out) {
                int km = static_cast<int>(std::floor(bs.s / 1000.0));
                double rem = bs.s - km * 1000.0;
                char sname[32];
                std::snprintf(sname, sizeof(sname), "K%d+%05.1f", km, rem);
                CorridorStation st;
                st.name = sname;
                st.chainage = bs.s;
                st.center = bs.center;
                st.left_daylight = {bs.center.x + bs.normal.x * hw, bs.center.y + bs.normal.y * hw};
                st.right_daylight = {bs.center.x - bs.normal.x * hw, bs.center.y - bs.normal.y * hw};
                st.ground_z = bs.ground_z;
                st.design_z = dz;
                st.cut_area = ca;
                st.fill_area = fa;
                st.seg_cut_vol = sc;
                st.seg_fill_vol = sf;
                st.cum_mass = cum;
                fill_out->stations.push_back(std::move(st));
            }
            prev_ca = ca;
            prev_fa = fa;
            prev_s = bs.s;
            prev_cum = cum;
        }
        if (fill_out) {
            fill_out->total_length = total_len;
            fill_out->start_elevation = h0;
            fill_out->grade_pct = g_pct;
            fill_out->total_cut = tot_cut;
            fill_out->total_fill = tot_fill;
            fill_out->net_volume = tot_cut - tot_fill / compact;
            fill_out->max_mass_haul = max_m;
            fill_out->min_mass_haul = min_m;
        }
        double bal_pen = 0.35 * std::abs(tot_cut - tot_fill / compact);
        return (tot_cut + tot_fill) + bal_pen;
    };

    // 计算原地面均值及线性回归纵坡
    double sum_s = 0.0, sum_z = 0.0, sum_ss = 0.0, sum_sz = 0.0;
    for (const auto& bs : base_samples) {
        sum_s += bs.s;
        sum_z += bs.ground_z;
        sum_ss += bs.s * bs.s;
        sum_sz += bs.s * bs.ground_z;
    }
    double nb = static_cast<double>(base_samples.size());
    double s_mean = sum_s / nb;
    double z_mean = sum_z / nb;
    double denom_s = std::max(1e-9, sum_ss - nb * s_mean * s_mean);
    double g_ls_pct = std::clamp(((sum_sz - nb * s_mean * z_mean) / denom_s) * 100.0, -max_g, max_g);
    double h_ls = z_mean - (g_ls_pct / 100.0) * s_mean;

    CorridorResult flat_res;
    eval_line(z_mean, 0.0, &flat_res);
    double base_flat_vol = flat_res.total_cut + flat_res.total_fill;

    double opt_h0 = params.start_elevation;
    double opt_g = std::clamp(params.grade_pct, -max_g, max_g);
    if (params.auto_optimize_grade) {
        opt_h0 = h_ls;
        opt_g = g_ls_pct;
        double best_obj = eval_line(opt_h0, opt_g, nullptr);
        double flat_obj = eval_line(z_mean, 0.0, nullptr);
        if (flat_obj < best_obj) {
            best_obj = flat_obj;
            opt_h0 = z_mean;
            opt_g = 0.0;
        }
        double step_h = std::max(0.25, 0.08 * std::max(1.0, flat_res.total_length * 0.02));
        double step_g = std::max(0.2, 0.25 * max_g);
        for (int round = 0; round < 6; ++round) {
            bool imp = false;
            const std::array<std::pair<double, double>, 4> dirs = {{
                {step_h, 0.0}, {-step_h, 0.0}, {0.0, step_g}, {0.0, -step_g}
            }};
            for (const auto& [dh, dg] : dirs) {
                double nh = opt_h0 + dh;
                double ng = std::clamp(opt_g + dg, -max_g, max_g);
                double o = eval_line(nh, ng, nullptr);
                if (o + 1e-6 < best_obj) {
                    best_obj = o;
                    opt_h0 = nh;
                    opt_g = ng;
                    imp = true;
                }
            }
            if (!imp) {
                step_h *= 0.45;
                step_g *= 0.45;
            }
        }
    }

    CorridorResult out;
    eval_line(opt_h0, opt_g, &out);
    out.baseline_flat_volume = base_flat_vol;
    double cur_vol = out.total_cut + out.total_fill;
    out.savings_pct_vs_flat = (base_flat_vol > 1e-6)
                                  ? ((base_flat_vol - cur_vol) / base_flat_vol * 100.0)
                                  : 0.0;
    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "廊道全长 " << out.total_length << "m（纵坡 " << std::setprecision(2) << out.grade_pct
        << "%，起高 " << out.start_elevation << "m）：挖方 "
        << std::setprecision(1) << out.total_cut << " m³ / 填方 " << out.total_fill
        << " m³（较平坡降方 " << out.savings_pct_vs_flat << "%，耗时 "
        << std::setprecision(2) << out.elapsed_ms << " ms）";
    out.summary = oss.str();
    return out;
}

} // namespace tin
