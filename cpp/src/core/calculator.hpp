#pragma once

#include "core/delaunay.hpp"
#include "core/types.hpp"
#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <tuple>
#include <vector>

namespace tin {

class TINEarthworkCalculator {
public:
    explicit TINEarthworkCalculator(double design_elevation = 0.0);

    void add_points(const std::vector<SurveyPoint>& points);
    void set_design_elevation(double elevation);
    void set_design_elevations(const std::map<std::string, double>& overrides, double default_elev);
    void set_design_plane(const PlaneDesign& plane, const std::map<std::string, double>& overrides = {});
    void set_compare_points(const std::vector<SurveyPoint>& points);
    void set_boundary(const std::vector<XY>& boundary);
    void set_holes(const std::vector<std::vector<XY>>& holes, bool validate = true);
    void set_breaklines(const std::vector<Breakline>& breaklines);
    void set_max_edge_length(double length);
    void set_soil_factors(const SoilFactors& factors);
    void set_num_threads(unsigned threads) { num_threads_ = threads; }
    unsigned num_threads() const { return num_threads_; }

    void build_tin();
    void build_from_mesh(const std::vector<SurveyPoint>& vertex_points, const std::vector<TriIndex>& simplices);
    CalculationResult calculate_volumes();
    CalculationResult run_full_calculation(std::optional<double> design_elevation = std::nullopt);

    // 曲面插值与裁剪辅助（供方格网、等高线、纵断面复用）
    void prepare_surface_index() const;
    std::tuple<double, double, bool> sample_surface(double x, double y, bool extrapolate = false) const;
    std::vector<XY> coverage_polygon() const;
    std::vector<Segment> clip_to_region(int tri_id, const XY& start, const XY& end) const;
    std::vector<Segment> level_segments(bool use_design, double level) const;

    const std::vector<SurveyPoint>& points() const { return points_; }
    const std::vector<SurveyPoint>& compare_points() const { return compare_points_; }
    const std::vector<XY>& boundary() const { return boundary_; }
    const std::vector<std::vector<XY>>& holes() const { return holes_; }
    const std::vector<Breakline>& breaklines() const { return breaklines_; }
    const std::vector<Triangle>& triangles() const { return triangles_; }
    const std::vector<int>& vertex_to_input_index() const { return unique_to_input_idx_; }
    const XY& local_origin() const { return origin_; }
    const std::map<int, std::vector<XY>>& clipped_regions() const { return regions_; }
    const std::map<int, std::vector<std::vector<XY>>>& clipped_hole_regions() const { return hole_regions_; }
    double max_edge_length() const { return max_edge_length_; }
    const SoilFactors& soil_factors() const { return soil_factors_; }
    bool is_compare() const { return !compare_points_.empty(); }
    bool has_tin() const { return !tin_a_.empty(); }

private:
    void clear_mesh_state();
    void apply_design();
    void sync_tin_a_design();
    std::vector<Segment> clip_local_to_region(int tri_id, const XY& ls, const XY& le) const;
    std::vector<int> unique_point_indices(
        const std::vector<SurveyPoint>& pts,
        const std::string& label,
        XY* out_min_xy = nullptr,
        bool check_finite = false,
        bool check_design = true);
    bool triangulate_design(
        std::vector<SurveyPoint>& out_pts,
        std::vector<Triangle>* prealloc_result_tris = nullptr,
        XY* out_local_span = nullptr);
    void triangulate_compare(std::vector<SurveyPoint>& out_pts, std::vector<XY>& out_local, std::vector<TriIndex>& out_tris);
    bool prepare_clip_geometry(
        const std::vector<XY>& local,
        const std::vector<TriIndex>& simplices,
        std::vector<uint8_t>& outside,
        std::vector<uint8_t>& clipped_flag,
        const XY* known_local_span = nullptr);
    void classify(
        const std::vector<SurveyPoint>& pts,
        const std::vector<XY>& local,
        const std::vector<TriIndex>& simplices,
        bool triangles_preallocated = false,
        const XY* known_local_span = nullptr);
    void finalize_calculation_result(CalculationResult& result, double elapsed_ms) const;
    void calculate_triangle(Triangle& tri) const;
    void subtract_holes(Triangle& tri) const;
    std::vector<XY> prepare_boundary() const;
    std::vector<std::vector<XY>> prepare_holes(const std::vector<XY>& ring) const;
    XY to_global(const XY& p) const { return {p.x + origin_.x, p.y + origin_.y}; }

    enum class ActiveDesignMode {
        FromTin,
        Flat,
        Plane
    };

    double design_elevation_ = 0.0;
    double cached_design_min_ = 0.0;
    double cached_design_max_ = 0.0;
    bool design_minmax_valid_ = false;
    ActiveDesignMode active_design_mode_ = ActiveDesignMode::FromTin;
    std::optional<PlaneDesign> design_plane_;
    std::map<std::string, double> design_overrides_;
    std::vector<SurveyPoint> points_;
    std::vector<SurveyPoint> compare_points_;
    std::vector<XY> boundary_;
    std::vector<std::vector<XY>> holes_;
    bool validate_holes_ = true;
    std::vector<Breakline> breaklines_;
    double max_edge_length_ = 0.0;
    SoilFactors soil_factors_;
    unsigned num_threads_ = 0; // 0 = 自动依据 hardware_concurrency 选 1..4 线程

    XY origin_{0.0, 0.0};
    double eps_ = 1e-9;
    double boundary_area_ = 0.0;
    double hole_area_ = 0.0;
    std::optional<double> overlap_ratio_;
    std::vector<XY> ring_;
    std::vector<std::vector<XY>> hole_rings_;
    std::map<int, std::vector<XY>> regions_;
    std::map<int, std::vector<std::vector<XY>>> hole_regions_;

    std::vector<SurveyPoint> extra_points_;
    std::vector<int> unique_to_input_idx_;
    std::vector<Triangle> triangles_;
    std::vector<std::vector<XY>> trimmed_triangles_;
    std::vector<std::vector<XY>> breakline_polylines_;
    std::vector<std::string> warnings_;

    TinSurface tin_a_;
    TinSurface tin_b_;
};

} // namespace tin
