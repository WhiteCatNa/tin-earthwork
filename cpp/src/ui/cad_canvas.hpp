#pragma once

#include "core/ai_optimizer.hpp"
#include "core/engineering.hpp"
#include "core/geometry.hpp"
#include "core/types.hpp"
#include "imgui.h"
#include <cstddef>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace tin::ui {

enum class CadToolMode {
    Select = 0,
    DrawBoundary,
    DrawHole,
    DrawBreakline,
    PickProfile,
    MeasureDist,
    MeasureArea,
    BoxQuery,
    QueryPoint
};

enum class MapShadingMode {
    CutFill = 0,
    DepthHeatmap,
    ElevationHypso,
    SlopeGradient,
    SolarSuitability
};

struct ElevationPin {
    XY pos;
    double nat_z = 0.0;
    double des_z = 0.0;
    double slope_pct = 0.0;
};

struct LayerVisibility {
    bool cut_fill = true;
    bool tin = true;
    bool zero_contour = true;
    bool contours = true;
    bool grid = true;
    bool points = true;
    bool point_labels = false;
    bool boundary = true;
    bool holes = true;
    bool breaklines = true;
    bool profile = true;
    bool sections = true;
    bool haul = true;
    bool slope = true;
    bool anomalies = true;
    bool survey_recs = true;
    bool stepped = true;
    bool runoff = false;
    bool trench = true;
    bool stockpile = true;
    bool viewshed = true;
    bool flood = true;
};

struct RenderStats {
    int frame_vtx_count = 0;
    int geom_vtx_cap = 0;
    size_t visible_triangles = 0;
    size_t visible_points = 0;
    bool tri_lod_active = false;
    bool point_lod_active = false;
    bool vtx_budget_clamped = false;
};

struct CadCanvasCallbacks {
    std::function<void(int tri_id)> on_triangle_selected;
    std::function<void(const XY& a, const XY& b)> on_profile_picked;
    std::function<void(const std::vector<XY>& pts, CadToolMode tool)> on_draft_committed;
    std::function<void(const std::string& msg)> on_status_hint;
};

class CadCanvas {
public:
    LayerVisibility layers;
    CadToolMode tool = CadToolMode::Select;
    MapShadingMode shading_mode = MapShadingMode::CutFill;
    bool dark_mode = true;
    bool osnap_enabled = true;
    std::vector<ElevationPin> query_pins;
    std::optional<RegionQueryResult> box_query_result;

    void fit_view(const std::vector<SurveyPoint>& points,
                  const std::vector<XY>& boundary,
                  const ImVec2& view_size = ImVec2(900.0f, 650.0f));

    void focus_triangle(const Triangle& tri);
    void focus_point(double x, double y, double target_span_m = 45.0);
    void clear_queries() {
        query_pins.clear();
        box_query_result.reset();
        box_dragging_ = false;
        box_eval_valid_ = false;
    }

    void render(const ProjectData& project,
                const CalculationResult* result,
                const std::optional<Segment>& profile_line,
                int& selected_tri_id,
                const CadCanvasCallbacks& callbacks,
                const HaulPlanResult* haul = nullptr,
                const SlopeGradingResult* slope = nullptr,
                const SiteHealthReport* health = nullptr,
                const UncertaintyReport* uncertainty = nullptr,
                const SteppedPlatformResult* stepped = nullptr,
                const MultiBenchResult* multi_bench = nullptr,
                const CorridorResult* corridor = nullptr,
                const PitResult* pit = nullptr,
                const RunoffAnalysisResult* runoff_res = nullptr,
                const PipeTrenchResult* trench = nullptr,
                const StockpileResult* stockpile = nullptr,
                const ViewshedResult* viewshed = nullptr,
                const FloodSimResult* flood = nullptr);

    // 交互绘制草稿控制
    void clear_draft();
    void commit_draft(const CadCanvasCallbacks& callbacks);
    const std::vector<XY>& draft_points() const { return draft_; }
    const std::vector<XY>& measure_points() const { return measure_pts_; }

    bool has_hover() const { return hover_valid_; }
    XY hover_world() const { return hover_world_; }
    double pixels_per_meter() const { return px_per_m_; }
    ImVec2 last_view_origin() const { return last_view_origin_; }
    ImVec2 last_view_size() const { return last_view_size_; }
    bool has_view_size() const { return has_view_size_; }
    void request_fit_view() { pending_fit_ = true; }
    const RenderStats& last_render_stats() const { return last_stats_; }

    // 精确逻辑坐标 <-> 世界坐标双向变换（纯 double 运算，1x / 1.25x / 1.5x DPI 及 CGCS2000 7~8 位大坐标下逆变换精度 < 1e-10 m）
    XY world_to_screen_exact(double wx, double wy) const;
    XY screen_to_world_exact(double sx, double sy) const;
    ImVec2 world_to_screen_pos(double wx, double wy) const;
    XY screen_to_world_pos(const ImVec2& sp) const;

private:
    double safe_scale() const;
    ImVec2 world_to_screen(double wx, double wy, const ImVec2& origin, const ImVec2& size) const;
    XY screen_to_world(const ImVec2& sp, const ImVec2& origin, const ImVec2& size) const;
    double nice_step(double target_world) const;
    std::optional<SurveyPoint> find_snap_point(
        const ImVec2& mouse, const std::vector<SurveyPoint>& pts,
        const ImVec2& origin, const ImVec2& size, float radius_px = 14.0f) const;

    double center_x_ = 0.0;
    double center_y_ = 0.0;
    double px_per_m_ = 4.0;
    bool view_initialized_ = false;
    bool has_view_size_ = false;
    bool pending_fit_ = false;
    ImVec2 last_view_origin_{0.0f, 0.0f};
    ImVec2 last_view_size_{900.0f, 650.0f};

    bool hover_valid_ = false;
    XY hover_world_{0.0, 0.0};

    std::vector<XY> draft_;
    std::vector<XY> measure_pts_;
    std::optional<XY> profile_first_;

    bool panning_ = false;
    bool pan_moved_ = false;
    int pan_button_ = -1;
    ImVec2 pan_start_mouse_{0.0f, 0.0f};
    double pan_start_cx_ = 0.0;
    double pan_start_cy_ = 0.0;

    bool box_dragging_ = false;
    XY box_start_world_{0.0, 0.0};
    XY box_cur_world_{0.0, 0.0};
    XY box_last_eval_world_{0.0, 0.0};
    bool box_eval_valid_ = false;

    CadToolMode prev_tool_ = CadToolMode::Select;
    int dragging_draft_idx_ = -1;
    bool draft_drag_moved_ = false;
    ImVec2 draft_drag_start_mouse_{0.0f, 0.0f};
    XY draft_drag_orig_{0.0, 0.0};

    TriangleSpatialIndex tri_index_;
    const CalculationResult* indexed_result_ = nullptr;
    size_t indexed_tri_count_ = 0;
    double indexed_elapsed_ms_ = -1.0;
    uint64_t indexed_tri_sig_ = 0;
    double cached_tri_z_lo_ = 0.0;
    double cached_tri_z_hi_ = 1.0;
    double cached_tri_max_dz_ = 0.5;

    PointSpatialIndex pt_index_;
    const SurveyPoint* indexed_pts_ptr_ = nullptr;
    size_t indexed_pts_count_ = 0;
    uint64_t indexed_pts_sig_ = 0;
    double cached_pts_zmin_ = 0.0;
    double cached_pts_zmax_ = 1.0;
    double cached_pts_xmin_ = 0.0;
    double cached_pts_xmax_ = 0.0;
    double cached_pts_ymin_ = 0.0;
    double cached_pts_ymax_ = 0.0;
    bool cached_pts_xy_valid_ = false;

    uint64_t cached_measure_tri_sig_ = 0;
    uint64_t cached_measure_poly_sig_ = 0;
    double cached_measure_cut_ = 0.0;
    double cached_measure_fill_ = 0.0;
    RenderStats last_stats_{};

    // 每帧复用的临时绘制缓冲（避免热路径反复堆分配）
    std::vector<ImVec2> poly_scratch_;
    std::vector<ImVec2> ear_scratch_;
    std::vector<XY> clip_scratch_a_;
    std::vector<XY> clip_scratch_b_;
    std::vector<XY> measure_scratch_;
    std::vector<uint8_t> label_grid_scratch_;
    std::vector<size_t> vis_tri_scratch_;
    std::vector<size_t> vis_pt_scratch_;
    std::vector<ImU32> tile_grid_scratch_;
    std::vector<uint8_t> pt_occ_scratch_;
};

// 渲染右侧「纵断面图」独立 GPU 交互图窗
void render_profile_chart(const ProfileResult* profile, bool dark_mode, float height = 280.0f);

} // namespace tin::ui
