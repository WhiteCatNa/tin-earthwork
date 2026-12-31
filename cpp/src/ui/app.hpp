#pragma once

#include "core/ai_assistant.hpp"
#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/calculator.hpp"
#include "core/engineering.hpp"
#include "core/types.hpp"
#include "ui/cad_canvas.hpp"
#include "ui/theme.hpp"
#include "ui/viewport_3d.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace tin::ui {

// 数据导入状态机（与 Python R4 完整性语义对齐）
enum class ImportState {
    Idle = 0,
    Loading,
    Loaded,
    Error
};

// 南方CASS 10/11 风格全功能 TIN 土方算量桌面工作站主控类
class CassApp {
public:
    CassApp(NativeWindowHandle hwnd, const ThemeFonts& fonts);
    ~CassApp();

    CassApp(const CassApp&) = delete;
    CassApp& operator=(const CassApp&) = delete;
    CassApp(CassApp&&) = delete;
    CassApp& operator=(CassApp&&) = delete;

    // 每帧渲染（覆盖全窗口工作区：菜单栏 + 工具栏 + 左侧屏幕菜单 + 中央CAD视口 + 右侧属性页 + 命令行 + 状态栏）
    void render();

    // 数据与工程控制（同时供交互界面与 --demo / CLI 自动化调用）
    bool load_points_from_path(const std::string& utf8_path);
    bool load_compare_from_path(const std::string& utf8_path);
    bool load_project_from_path(const std::string& utf8_path);
    bool save_project_to_path(const std::string& utf8_path);
    bool load_boundary_from_path(const std::string& utf8_path);
    bool load_breaklines_dxf_from_path(const std::string& utf8_path);
    bool load_landxml_from_path(const std::string& utf8_path);
    bool load_dem_asc_from_path(const std::string& utf8_path);

    // 异步导入与算量控制（代数令牌防过期覆写 + 取消安全 + 析构安全回收）
    bool start_async_import_points(const std::string& utf8_path);
    bool start_async_import_compare(const std::string& utf8_path);
    bool start_async_load_project(const std::string& utf8_path);
    bool start_async_calculation();
    bool poll_async_tasks();
    void cancel_async_tasks();
    void wait_async_tasks();
    bool is_async_busy() const;

    // 工程状态机与完整性查询
    ImportState import_state() const { return import_state_; }
    const std::string& last_import_error() const { return last_import_error_; }
    const std::string& loaded_points_source() const { return loaded_points_source_; }
    void dismiss_import_error();
    bool is_dirty() const { return current_revision_ != saved_revision_; }
    bool is_result_stale() const { return result_stale_; }
    const std::optional<std::string>& current_project_path() const { return current_project_path_; }
    const ValidationIssues& issues() const { return issues_; }
    std::size_t import_skipped_count() const {
        return import_format_errors_.size() + import_missing_values_.size();
    }
    std::size_t undo_count() const { return undo_stack_.size(); }
    std::size_t redo_count() const { return redo_stack_.size(); }
    const std::string& status_text() const { return status_text_; }
    bool swap_compare_points_action();

    void generate_rect_boundary(double margin = 0.0);
    void generate_auto_outline();
    void clear_boundary();
    bool undo();
    bool redo();
    void enable_grid_check(bool enabled, double spacing = 15.0);
    void enable_contours(bool enabled, double interval = 0.0);
    void set_design_elevation(double elev);

    bool run_calculation();
    bool solve_balance_h0();
    bool solve_best_fit_plane_action();
    bool solve_balance_plane_action();
    bool run_sections_action(double spacing = 20.0, double azimuth_deg = 0.0);
    void set_section_prismoidal(bool enabled) { section_prismoidal_ = enabled; }
    bool section_prismoidal() const { return section_prismoidal_; }
    bool compute_strata_action();
    bool compute_haul_action();
    bool compute_slope_action();
    bool run_grade_optimization_action();
    bool apply_optimized_plane_action();
    bool run_anomaly_diagnosis_action();
    bool clean_anomalies_action();
    bool run_uncertainty_action();
    bool run_significance_action();
    bool run_thinning_action(double tol_m = 0.15);
    bool run_drainage_action(double min_slope_pct = 0.3);
    bool run_sensitivity_action();
    bool run_pareto_action();
    bool apply_pareto_plan_action(size_t idx);
    bool run_stepped_platform_action(double wall_cost_per_m2 = -1.0);
    bool run_multi_bench_action(int max_benches = -1);
    bool apply_multi_bench_action();
    bool run_fleet_estimate_action(double target_days = -1.0);
    bool run_corridor_action();
    bool run_pit_action();
    bool run_runoff_action();
    bool run_wall_compare_action();
    bool run_geo_strata_action();
    bool run_bishop_stability_action();
    bool run_stormwater_action();
    bool run_carbon_action();
    bool run_storage_curve_action();
    bool run_pad_grading_action();
    bool run_stakeout_action();
    bool run_helmert_demo_action();
    bool run_trench_action();
    bool run_progress_audit_action();
    bool run_stockpile_action();
    bool run_viewshed_action();
    bool run_solar_action();
    bool run_flood_sim_action();
    bool run_phasing_action();
    bool run_borehole_action();
    bool load_preset_scenario(int scenario_idx);
    bool apply_coord_transform(double dx, double dy, double dz, bool swap_xy);
    bool run_ai_full_workflow_action();
    void set_3d_view(bool enabled);
    void set_3d_color_mode(ColorMode3D mode);
    Viewport3D& viewport_3d() { return viewport_3d_; }
    const Viewport3D& viewport_3d() const { return viewport_3d_; }
    CadCanvas& canvas() { return canvas_; }
    void set_measure_sigma(double sigma_m) {
        measure_sigma_ = (std::isfinite(sigma_m) && sigma_m >= 0.0) ? sigma_m : 0.03;
    }
    void set_corr_length(double corr_m) {
        corr_length_m_ = (std::isfinite(corr_m) && corr_m >= 0.0) ? corr_m : 0.0;
    }
    void set_recommend_count(int n) {
        recommend_count_ = std::clamp(n, 3, 20);
    }
    void set_screen_menu_visible(bool visible) { show_screen_menu_ = visible; }
    bool screen_menu_visible() const { return show_screen_menu_; }
    void set_soil_factors(double loose, double compact) {
        if (std::isfinite(loose) && loose >= 0.1) project_.settings.soil_factors.loose = loose;
        if (std::isfinite(compact) && compact >= 0.1) project_.settings.soil_factors.compact = compact;
    }
    void set_haul_grid(int cols, int rows) {
        haul_cols_ = std::clamp(cols, 2, 8);
        haul_rows_ = std::clamp(rows, 2, 8);
    }
    void set_bishop_params(const BishopSlopeParams& p) { bishop_params_ = p; }
    const BishopSlopeParams& bishop_params() const { return bishop_params_; }
    void select_section(int idx);
    void clear_console_log() { console_lines_.clear(); }
    void set_tool_mode(CadToolMode mode);
    bool generate_quick_profile(bool horizontal = true);

    void set_inspector_tab(int idx);
    void set_dark_mode(bool dark);
    void set_selected_triangle(int tri_id);
    int first_mixed_triangle_id() const;
    void zoom_extents();

    const CalculationResult* result() const { return result_ ? &(*result_) : nullptr; }
    const GradeOptimizationResult* grade_opt_result() const { return grade_opt_result_ ? &(*grade_opt_result_) : nullptr; }
    const SiteHealthReport* health_report() const { return health_report_ ? &(*health_report_) : nullptr; }
    const UncertaintyReport* uncertainty_report() const { return uncertainty_report_ ? &(*uncertainty_report_) : nullptr; }
    const JacobianUncertaintyReport* jacobian_report() const { return jacobian_report_ ? &(*jacobian_report_) : nullptr; }
    const SignificanceReport* significance_report() const { return significance_report_ ? &(*significance_report_) : nullptr; }
    const ThinningResult* thinning_result() const { return thinning_result_ ? &(*thinning_result_) : nullptr; }
    const DrainageReport* drainage_report() const { return drainage_report_ ? &(*drainage_report_) : nullptr; }
    const SensitivityCurveResult* sensitivity_result() const { return sensitivity_result_ ? &(*sensitivity_result_) : nullptr; }
    const GradeParetoResult* pareto_result() const { return pareto_result_ ? &(*pareto_result_) : nullptr; }
    const SteppedPlatformResult* stepped_result() const { return stepped_result_ ? &(*stepped_result_) : nullptr; }
    const MultiBenchResult* multi_bench_result() const { return multi_bench_result_ ? &(*multi_bench_result_) : nullptr; }
    const FleetEstimateResult* fleet_result() const { return fleet_result_ ? &(*fleet_result_) : nullptr; }
    const CorridorResult* corridor_result() const { return corridor_result_ ? &(*corridor_result_) : nullptr; }
    const PitResult* pit_result() const { return pit_result_ ? &(*pit_result_) : nullptr; }
    const HaulPlanResult* haul_result() const { return haul_result_ ? &(*haul_result_) : nullptr; }
    const DepthHistogramResult* depth_histogram() const { return depth_hist_ ? &(*depth_hist_) : nullptr; }
    const RunoffAnalysisResult* runoff_result() const { return runoff_result_ ? &(*runoff_result_) : nullptr; }
    const WallCompareResult* wall_compare_result() const { return wall_result_ ? &(*wall_result_) : nullptr; }
    const GeoStrataResult* geo_strata_result() const { return geo_strata_result_ ? &(*geo_strata_result_) : nullptr; }
    const BishopStabilityResult* bishop_result() const { return bishop_result_ ? &(*bishop_result_) : nullptr; }
    const StormwaterDesignResult* stormwater_result() const { return stormwater_result_ ? &(*stormwater_result_) : nullptr; }
    const CarbonBalanceResult* carbon_result() const { return carbon_result_ ? &(*carbon_result_) : nullptr; }
    const StorageCurveResult* storage_result() const { return storage_result_ ? &(*storage_result_) : nullptr; }
    const BuildingPadResult* pad_result() const { return pad_result_ ? &(*pad_result_) : nullptr; }
    const StakeoutTableResult* stakeout_result() const { return stakeout_result_ ? &(*stakeout_result_) : nullptr; }
    const HelmertTransformResult* helmert_result() const { return helmert_result_ ? &(*helmert_result_) : nullptr; }
    const PipeTrenchResult* trench_result() const { return trench_result_ ? &(*trench_result_) : nullptr; }
    const ProgressAuditResult* progress_result() const { return progress_result_ ? &(*progress_result_) : nullptr; }
    const StockpileResult* stockpile_result() const { return stockpile_result_ ? &(*stockpile_result_) : nullptr; }
    const ViewshedResult* viewshed_result() const { return viewshed_result_ ? &(*viewshed_result_) : nullptr; }
    const SolarSuitabilityResult* solar_result() const { return solar_result_ ? &(*solar_result_) : nullptr; }
    const FloodSimResult* flood_result() const { return flood_result_ ? &(*flood_result_) : nullptr; }
    const PhasingPlanResult* phasing_result() const { return phasing_result_ ? &(*phasing_result_) : nullptr; }
    const BoreholeBedrockResult* borehole_result() const { return borehole_result_ ? &(*borehole_result_) : nullptr; }
    const DiagnosisSummary* diagnosis_summary() const { return diagnosis_summary_ ? &(*diagnosis_summary_) : nullptr; }
    const ProjectData& project() const { return project_; }
    double min_z() const { return min_nat_z_; }
    double max_z() const { return max_nat_z_; }
    double avg_z() const { return avg_nat_z_; }

    // CAD 控制台输出
    void log_cmd(const std::string& line);
    void execute_command(const std::string& raw_cmd);

private:
    void render_menu_bar();
    void render_quick_toolbar();
    void render_left_screen_menu(float width, float height);
    void render_center_viewport(float width, float height);
    void render_kpi_strip();
    void render_layer_strip();
    void render_right_inspector(float width, float height);
    void render_tab_params();
    void render_tab_points();
    void render_tab_summary();
    void render_tab_profile();
    void render_tab_boundary();
    void render_tab_engineering();
    void render_tab_ai();
    void render_command_console(float height);
    void render_status_bar(float height);
    void render_modals();

    void configure_calculator(TINEarthworkCalculator& calc) const;
    void update_point_stats();
    void sync_project_name_buffer();
    void push_undo_snapshot(bool include_points = false, bool include_compare = false);
    void reset_derived_results(bool clear_profile = true);
    void handle_draft_committed(const std::vector<XY>& pts, CadToolMode tool);
    void handle_profile_picked(const XY& a, const XY& b);
    void mark_dirty(bool mark_result_stale = true);
    bool has_degenerate_boundary(std::string* reason = nullptr) const;
    bool commit_loaded_points(std::vector<SurveyPoint> pts,
                              ValidationIssues raw_issues,
                              const std::string& detected_format,
                              const std::string& utf8_path,
                              const char* cmd_tag,
                              bool push_undo,
                              const std::string& project_name_override = {});
    bool commit_loaded_compare(std::vector<SurveyPoint> pts, const std::string& utf8_path);
    bool commit_loaded_project(ProjectData loaded, const std::string& utf8_path);
    void commit_calculation_result(CalculationResult res, std::optional<ProfileResult> prof);
    void record_import_failure(const std::string& op_label,
                               const std::string& path,
                               const std::string& reason);
    void retire_active_async_worker();
    void reap_retired_workers();

    // 原生 Windows UTF-16 文件对话框
    std::optional<std::string> open_file_dialog(const wchar_t* title, const wchar_t* filter) const;
    std::optional<std::string> save_file_dialog(const wchar_t* title, const wchar_t* filter,
                                                const wchar_t* default_ext,
                                                const std::string& default_name) const;

    // 交互文件动作
    void action_open_project();
    void action_save_project(bool save_as = false);
    void action_import_points();
    void action_import_compare();
    void action_import_boundary();
    void action_import_breaklines_dxf();
    void action_export_summary_csv();
    void action_export_detail_csv();
    void action_export_report_txt();
    void action_export_dxf();
    void action_export_cass_dat();
    void action_export_sections_csv();
    void action_export_sections_svg();
    void action_export_ai_report_html();
    void action_export_survey_rec_csv();
    void action_export_ai_dxf();
    void action_export_boq_csv();
    void action_export_pareto_csv();
    void action_export_corridor_csv();
    void action_export_geojson();
    void action_export_landxml();
    void action_export_obj();
    void action_export_stl();
    void action_export_glb();
    void action_export_dem_asc();
    void action_export_stakeout_csv();
    void action_export_trench_csv();
    void action_export_phasing_csv();
    void action_export_publication_svg();
    void action_import_landxml();
    void action_import_dem_asc();

    [[maybe_unused]] NativeWindowHandle hwnd_ = nullptr;
    ThemeFonts fonts_;

    ProjectData project_;
    ValidationIssues issues_;
    std::optional<CalculationResult> result_;
    std::optional<ProfileResult> profile_result_;
    std::optional<Segment> profile_line_;
    std::optional<BalanceResult> last_balance_;
    std::optional<StrataResult> strata_result_;
    std::optional<HaulPlanResult> haul_result_;
    std::optional<SlopeGradingResult> slope_result_;
    std::optional<GradeOptimizationResult> grade_opt_result_;
    std::optional<SiteHealthReport> health_report_;
    std::optional<UncertaintyReport> uncertainty_report_;
    std::optional<JacobianUncertaintyReport> jacobian_report_;
    std::optional<SignificanceReport> significance_report_;
    std::optional<ThinningResult> thinning_result_;
    std::optional<DrainageReport> drainage_report_;
    std::optional<SensitivityCurveResult> sensitivity_result_;
    std::optional<GradeParetoResult> pareto_result_;
    std::optional<SteppedPlatformResult> stepped_result_;
    std::optional<MultiBenchResult> multi_bench_result_;
    std::optional<FleetEstimateResult> fleet_result_;
    std::optional<CorridorResult> corridor_result_;
    std::optional<PitResult> pit_result_;
    std::optional<DepthHistogramResult> depth_hist_;
    std::optional<RunoffAnalysisResult> runoff_result_;
    std::optional<WallCompareResult> wall_result_;
    std::optional<GeoStrataResult> geo_strata_result_;
    std::optional<BishopStabilityResult> bishop_result_;
    std::optional<StormwaterDesignResult> stormwater_result_;
    std::optional<CarbonBalanceResult> carbon_result_;
    std::optional<StorageCurveResult> storage_result_;
    std::optional<BuildingPadResult> pad_result_;
    std::optional<StakeoutTableResult> stakeout_result_;
    std::optional<HelmertTransformResult> helmert_result_;
    std::optional<PipeTrenchResult> trench_result_;
    std::optional<ProgressAuditResult> progress_result_;
    std::optional<StockpileResult> stockpile_result_;
    std::optional<ViewshedResult> viewshed_result_;
    std::optional<SolarSuitabilityResult> solar_result_;
    std::optional<FloodSimResult> flood_result_;
    std::optional<PhasingPlanResult> phasing_result_;
    std::optional<BoreholeBedrockResult> borehole_result_;
    std::optional<DiagnosisSummary> diagnosis_summary_;
    std::optional<std::string> current_project_path_;

    CadCanvas canvas_;
    Viewport3D viewport_3d_;
    bool show_3d_view_ = false;
    int selected_tri_id_ = -1;
    int pending_tab_ = -1;
    bool show_screen_menu_ = true;
    bool show_kpi_strip_ = true;
    bool show_about_modal_ = false;
    bool show_help_modal_ = false;
    bool focus_cmd_input_ = false;

    double min_nat_z_ = 0.0;
    double max_nat_z_ = 0.0;
    double avg_nat_z_ = 0.0;
    double min_x_ = 0.0;
    double max_x_ = 0.0;
    double min_y_ = 0.0;
    double max_y_ = 0.0;

    std::string status_text_;
    std::vector<std::string> console_lines_;
    std::vector<std::string> cmd_history_;
    int history_pos_ = -1;
    char cmd_buf_[512]{};
    char proj_name_buf_[256]{};
    char point_filter_buf_[64]{};
    int tri_filter_mode_ = 0; // 0=全部 1=挖方 2=填方 3=挖填混合 4=边界裁剪
    int compare_invert_ = 0;
    double section_spacing_ = 20.0;
    double section_azimuth_ = 0.0;
    bool section_prismoidal_ = false;
    int selected_section_idx_ = -1;

    int strata_mode_idx_ = 1; // 0=标高分层 1=深度分层
    char strata_bounds_buf_[128] = "0.2, 0.4";
    int haul_cols_ = 4;
    int haul_rows_ = 3;
    double slope_cut_ratio_ = 1.0;
    double slope_fill_ratio_ = 1.5;

    HaulCostParams cost_params_;
    GradeOptConstraints opt_constraints_;
    int recommend_count_ = 8;
    double measure_sigma_ = 0.03;
    double corr_length_m_ = 0.0;
    double thin_tol_m_ = 0.15;
    double drain_min_slope_ = 0.3;
    double wall_cost_per_m2_ = 220.0;
    int multi_bench_max_k_ = 3;
    FleetParams fleet_params_;
    CorridorParams corridor_params_;
    PitParams pit_params_;
    WallCompareParams wall_params_;
    std::vector<GeoStratumDef> geo_strata_defs_;
    BishopSlopeParams bishop_params_;
    StormwaterParams stormwater_params_;
    CarbonAccountingParams carbon_params_;
    BuildingPadParams pad_params_;
    double storage_target_vol_ = 0.0;
    double stakeout_grid_spacing_ = 20.0;
    PipeTrenchParams trench_params_;
    ProgressAuditParams progress_params_;
    StockpileParams stockpile_params_;
    ViewshedParams viewshed_params_;
    SolarSuitabilityParams solar_params_;
    double flood_water_level_ = std::numeric_limits<double>::quiet_NaN();
    PhasingParams phasing_params_;
    BoreholePricingParams borehole_pricing_;
    int stockpile_preset_idx_ = 1;
    double tx_dx_ = 0.0;
    double tx_dy_ = 0.0;
    double tx_dz_ = 0.0;

    struct EditSnapshot {
        std::vector<XY> boundary;
        std::vector<std::vector<XY>> holes;
        std::vector<Breakline> breaklines;
        CalculationSettings settings;
        std::string project_name;
        std::optional<std::vector<SurveyPoint>> points;
        std::optional<std::vector<SurveyPoint>> compare_points;
        std::optional<std::string> compare_source;
        int compare_invert = 0;
        std::optional<std::vector<std::string>> import_format_errors;
        std::optional<std::vector<std::string>> import_missing_values;
        std::optional<std::string> loaded_points_source;
        std::uint64_t revision = 0;
    };
    static constexpr std::size_t kMaxUndoDepth = 50;
    std::vector<EditSnapshot> undo_stack_;
    std::vector<EditSnapshot> redo_stack_;

    struct AsyncSlot {
        enum class Kind { ImportPoints, ImportCompare, LoadProject, Calculate };
        std::atomic<bool> cancel{false};
        std::atomic<bool> finished{false};
        std::uint64_t generation = 0;
        Kind kind = Kind::ImportPoints;
        std::string source_path;
        std::mutex result_mutex;
        std::vector<SurveyPoint> imported_points;
        ValidationIssues imported_issues;
        std::string detected_format;
        std::optional<ProjectData> loaded_project;
        std::optional<CalculationResult> calc_result;
        std::optional<ProfileResult> profile_result;
        std::string error_msg;
    };
    struct RetiredWorker {
        std::shared_ptr<AsyncSlot> slot;
        std::thread thread;
    };
    std::shared_ptr<AsyncSlot> async_slot_;
    std::thread async_worker_;
    std::vector<RetiredWorker> retired_workers_;
    std::uint64_t async_generation_ = 0;

    ImportState import_state_ = ImportState::Idle;
    std::string loaded_points_source_;
    std::string last_import_error_;
    std::vector<std::string> import_format_errors_;
    std::vector<std::string> import_missing_values_;
    std::uint64_t next_revision_ = 1;
    std::uint64_t current_revision_ = 0;
    std::uint64_t saved_revision_ = 0;
    std::uint64_t result_serial_ = 0;
    bool result_stale_ = false;
    std::size_t finite_point_count_ = 0;

    std::string cached_pt_needle_;
    std::uint64_t cached_pt_rev_ = 0;
    std::size_t cached_pt_count_ = 0;
    std::vector<int> cached_filtered_pts_;
    int cached_tri_filter_ = -1;
    std::uint64_t cached_tri_serial_ = 0;
    std::vector<int> cached_vis_tris_;
};

} // namespace tin::ui
