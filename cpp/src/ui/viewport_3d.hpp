#pragma once

#include "core/ai_optimizer.hpp"
#include "core/engineering.hpp"
#include "core/types.hpp"
#include "imgui.h"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace tin::ui {

enum class ColorMode3D {
    CutFill = 0,      // 挖填着色（红挖青填 + 光照）
    Elevation = 1,    // 测绘高程色谱（蓝绿黄棕 + 光照）
    Wireframe = 2,    // 经典 CAD 绿线框三角网
    SlopeDrainage = 3,// 坡度与积水风险分级着色 (v4.4)
    Hillshade = 4     // 制图地貌三维阴影渲染 (v8.3)
};

// 原生 Direct3D 11 / ImDrawList 交互式 3D 地形与挖填透视视口
class Viewport3D {
public:
    ColorMode3D color_mode = ColorMode3D::CutFill;
    float yaw_deg = -42.0f;
    float pitch_deg = 34.0f;
    float zoom = 1.0f;
    float z_exaggeration = 6.0f;
    bool show_wireframe = true;
    bool show_design_plane = true;
    bool show_axes = true;
    bool dark_mode = true;
    bool clip_enabled = false;
    int clip_axis = 0;       // 0=X轴剖切, 1=Y轴剖切, 2=Z轴剖切
    float clip_ratio = 0.75f;
    bool flood_enabled = false;
    float flood_water_level = 0.0f;

    void reset_isometric();
    void set_top_view();
    void set_side_view();
    void fit_long_axis(double x_span, double y_span);

    void render(const ProjectData& project,
                const CalculationResult* result,
                const SiteHealthReport* health = nullptr,
                const UncertaintyReport* uncertainty = nullptr,
                const MultiBenchResult* multi_bench = nullptr,
                const HaulPlanResult* haul = nullptr,
                const CorridorResult* corridor = nullptr,
                const PitResult* pit = nullptr,
                const FloodSimResult* flood = nullptr);

    int hovered_tri_id() const { return hovered_tri_id_; }
    std::size_t rendered_tri_count() const { return last_rendered_tris_; }
    bool is_lod_active() const { return cache_.lod_active; }
    bool project_world_point(double wx, double wy, double wz,
                             ImVec2& out_screen, double* out_depth = nullptr) const;

private:
    struct DrawTri {
        ImVec2 s0{0.0f, 0.0f};
        ImVec2 s1{0.0f, 0.0f};
        ImVec2 s2{0.0f, 0.0f};
        ImU32 fill_col = 0;
        ImU32 line_col = 0;
        std::uint32_t tri_idx = 0;
    };

    struct SortEntry {
        std::uint32_t key = 0;
        std::uint32_t idx = 0;
    };

    struct CachedTri {
        double rx0 = 0.0, ry0 = 0.0, rz0 = 0.0;
        double rx1 = 0.0, ry1 = 0.0, rz1 = 0.0;
        double rx2 = 0.0, ry2 = 0.0, rz2 = 0.0;
        float wnx = 0.0f, wny = 0.0f, wnz = 1.0f;
        float slope_pct = 0.0f;
        float elev_frac = 0.5f;
        std::uint32_t tri_idx = 0;
        std::uint8_t cf_class = 0; // 0=fill, 1=cut, 2=mixed
    };

    struct SceneFingerprint {
        const CalculationResult* result_ptr = nullptr;
        const Triangle* tri_data = nullptr;
        std::size_t tri_size = 0;
        int triangle_count = 0;
        std::uint64_t computed_area_bits = 0;
        std::uint64_t total_cut_bits = 0;
        std::uint64_t total_fill_bits = 0;
        std::uint64_t design_min_bits = 0;
        std::uint64_t design_max_bits = 0;
        std::uint64_t elapsed_ms_bits = 0;
        bool is_compare = false;
        std::uint64_t sample_hash = 0;

        bool operator==(const SceneFingerprint& o) const noexcept {
            return result_ptr == o.result_ptr &&
                   tri_data == o.tri_data &&
                   tri_size == o.tri_size &&
                   triangle_count == o.triangle_count &&
                   computed_area_bits == o.computed_area_bits &&
                   total_cut_bits == o.total_cut_bits &&
                   total_fill_bits == o.total_fill_bits &&
                   design_min_bits == o.design_min_bits &&
                   design_max_bits == o.design_max_bits &&
                   elapsed_ms_bits == o.elapsed_ms_bits &&
                   is_compare == o.is_compare &&
                   sample_hash == o.sample_hash;
        }
    };

    struct SceneCache {
        bool valid = false;
        SceneFingerprint fp{};
        bool has_valid_bounds = false;
        bool lod_active = false;
        std::size_t valid_tri_count = 0;
        double xmin = 0.0, xmax = 0.0;
        double ymin = 0.0, ymax = 0.0;
        double zmin = 0.0, zmax = 0.0;
        double cx = 0.0, cy = 0.0, cz = 0.0;
        double x_span = 0.0, y_span = 0.0;
        double z_raw_span = 0.0, z_lo = 0.0, z_hi = 0.0, z_clip_span = 0.0;
        std::vector<CachedTri> tris;
    };

    struct ProjectionState {
        bool valid = false;
        double cx = 0.0, cy = 0.0, cz = 0.0;
        double inv_xy = 0.0, inv_z = 0.0;
        double cyaw = 1.0, syaw = 0.0;
        double cpitch = 1.0, spitch = 0.0;
        double scale = 1.0;
        double center_x = 0.0, center_y = 0.0;
    };

    void ensure_scene_cache(const CalculationResult& result);
    void sort_draw_indices();

    ImVec2 pan_px_{0.0f, 0.0f};
    int hovered_tri_id_ = -1;
    std::size_t last_rendered_tris_ = 0;
    SceneCache cache_;
    ProjectionState last_proj_;
    std::vector<DrawTri> draw_list_;
    std::vector<SortEntry> sort_keys_;
    std::vector<SortEntry> sort_scratch_;
};

} // namespace tin::ui
