#pragma once

#include "core/calculator.hpp"
#include "core/types.hpp"
#include <limits>
#include <string>
#include <vector>

namespace tin {

// ---------- 1. 分层土方统计（支持按绝对标高分层或按开挖深度分层） ----------
enum class StrataMode {
    ByElevation = 0, // 按绝对分界标高分层（如强风化岩顶标高）
    ByDepth          // 按距原地面深度分层（如 0~0.3m 表土清表，0.3~2.0m 普通土）
};

struct StratumLayerResult {
    std::string name;
    double lower_bound = 0.0;
    double upper_bound = 0.0;
    double cut_volume = 0.0;
    double fill_volume = 0.0;
    double cut_ratio = 0.0;
    double fill_ratio = 0.0;
};

struct StrataResult {
    StrataMode mode = StrataMode::ByDepth;
    std::vector<double> boundaries;
    std::vector<StratumLayerResult> layers;
    double total_cut = 0.0;
    double total_fill = 0.0;
};

StrataResult compute_strata_volumes(
    const CalculationResult& tin_result,
    StrataMode mode,
    const std::vector<double>& boundaries,
    const std::vector<std::string>& layer_names = {});

// ---------- 2. 土方调配分区与最小运距优化 ----------
struct HaulZone {
    int id = 0;
    int row = 0;
    int col = 0;
    std::string name;
    double cut_volume = 0.0;
    double fill_volume = 0.0;
    double internal_balance = 0.0; // 区内自平衡自然方
    double net_surplus = 0.0;      // >0 余土（挖方区），<0 缺土（填方区）
    XY cut_centroid;
    XY fill_centroid;
};

struct HaulFlow {
    int from_zone_id = 0;
    int to_zone_id = 0;
    std::string from_name;
    std::string to_name;
    XY from_xy;
    XY to_xy;
    double volume = 0.0;   // 调配自然方 (m³)
    double distance = 0.0; // 重心/避障路径实际运距 (m)
    std::vector<XY> path;  // 若为空则按 from_xy -> to_xy 直线；存在挖空区避障时为折线路径
};

struct HaulRoutingOptions {
    bool respect_holes = true;          // 绕开计算挖空区/建筑物等不可通行障碍
    double uphill_penalty_per_pct = 0.08; // 每 1% 上坡坡度增加的等效运距加权系数
    int nav_grid_res = 28;              // A* 避障导航栅格分辨率
};

struct HaulCostParams {
    double cut_unit_cost = 18.0;     // 挖方单价 (元/m³)
    double fill_unit_cost = 14.0;    // 填方压实单价 (元/m³)
    double haul_per_m3_100m = 3.5;   // 场内运距单价 (元/m³·100m)
    double export_unit_cost = 35.0;  // 余土外运单价 (元/m³)
    double borrow_unit_cost = 42.0;  // 缺土外借单价 (元/m³)
};

struct HaulPlanResult {
    int grid_rows = 0;
    int grid_cols = 0;
    std::vector<HaulZone> zones;
    std::vector<HaulFlow> flows;
    double total_cut = 0.0;
    double total_fill = 0.0;
    double internal_balanced = 0.0;
    double cross_zone_hauled = 0.0;
    double export_surplus = 0.0;
    double borrow_deficit = 0.0;
    double avg_haul_distance = 0.0; // 跨区加权平均运距 (m)
    double total_work_m3_m = 0.0;   // 总土方调配功 (m³·m)
    double estimated_cost = 0.0;    // 估算综合土方费用 (元)
};

HaulPlanResult compute_haul_plan(
    const CalculationResult& tin_result,
    int grid_cols = 4,
    int grid_rows = 4,
    const HaulCostParams& cost_params = HaulCostParams{});

HaulPlanResult compute_haul_plan_routed(
    const CalculationResult& tin_result,
    int grid_cols = 4,
    int grid_rows = 4,
    const HaulCostParams& cost_params = HaulCostParams{},
    const HaulRoutingOptions& routing = HaulRoutingOptions{});

// ---------- 5. 多级台阶放坡基坑/管沟开挖计算 (v5.2) ----------
struct PitParams {
    double bottom_elevation = 0.0; // 坑底设计标高 (m)
    double work_space_m = 0.8;     // 坑底四周肥槽工作面外扩宽度 (m)
    double slope_ratio = 0.5;      // 放坡系数 m = 水平宽 / 垂直深 (如 1:0.5 则填 0.5)
    double bench_height_m = 4.0;   // 单级最大放坡深度，超过则增设安全马道 (m)
    double bench_width_m = 1.5;    // 分级马道（安全平台）水平宽度 (m)
};

struct PitResult {
    double bottom_area = 0.0;
    double top_area = 0.0;
    double avg_depth = 0.0;
    double max_depth = 0.0;
    int stage_count = 1;
    double excavation_volume = 0.0;
    std::vector<XY> bottom_ring;
    std::vector<XY> top_ring;
    std::string summary;
};

PitResult compute_excavation_pit(
    const TINEarthworkCalculator& calculator,
    const std::vector<XY>& footprint_ring,
    const PitParams& params = PitParams{});

// ---------- 3. 场地周边放坡设计（自动搜寻自然地面坡顶/坡脚交线） ----------
struct SlopeGradingResult {
    double cut_ratio = 1.0;   // 挖方放坡 1:m_cut
    double fill_ratio = 1.5;  // 填方放坡 1:m_fill
    double perimeter = 0.0;
    double slope_cut_volume = 0.0;
    double slope_fill_volume = 0.0;
    double slope_footprint_area = 0.0;
    double max_slope_width = 0.0;
    std::vector<XY> platform_ring;
    std::vector<XY> daylight_ring;    // 坡顶/坡脚闭合交线
    std::vector<Segment> slope_ticks; // 示坡线短线（便于 CAD 渲染）
};

SlopeGradingResult compute_slope_grading(
    const TINEarthworkCalculator& calculator,
    double cut_ratio = 1.0,
    double fill_ratio = 1.5,
    double sample_step = 4.0);

// ---------- 4. 线性廊道（道路/管线）横断面土方、Bruckner 质量曲线与纵坡 AI 优化 (v5.1) ----------
struct CorridorParams {
    double road_width = 8.0;           // 路基/廊道设计净宽 (m)
    double station_step = 10.0;        // 桩号采样间距 (m)
    double cut_slope = 1.0;            // 路堑边坡坡率 1:m_cut
    double fill_slope = 1.5;           // 路堤边坡坡率 1:m_fill
    double max_grade_pct = 6.0;        // 最大允许纵坡 (%)
    double start_elevation = 0.0;      // 手动模式下起点设计标高 (m)
    double grade_pct = 0.0;            // 手动模式下恒定纵坡 (%)
    bool auto_optimize_grade = true;   // 是否自动 AI 优化纵断面线形 (start_elevation, grade_pct)
};

struct CorridorStation {
    std::string name;
    double chainage = 0.0;
    XY center;
    XY left_daylight;
    XY right_daylight;
    double ground_z = 0.0;
    double design_z = 0.0;
    double cut_area = 0.0;
    double fill_area = 0.0;
    double seg_cut_vol = 0.0;
    double seg_fill_vol = 0.0;
    double cum_mass = 0.0; // Bruckner 累积质量方量 = sum(cut - fill/compact) (m³)
};

struct CorridorResult {
    double total_length = 0.0;
    double start_elevation = 0.0;
    double grade_pct = 0.0;
    double total_cut = 0.0;
    double total_fill = 0.0;
    double net_volume = 0.0;
    double max_mass_haul = 0.0;
    double min_mass_haul = 0.0;
    double baseline_flat_volume = 0.0; // 恒定平坡基准总挖填方量 (m³)
    double savings_pct_vs_flat = 0.0;
    double elapsed_ms = 0.0;
    std::vector<CorridorStation> stations;
    std::vector<double> balance_chainages;
    std::string summary;
};

CorridorResult compute_corridor_earthwork(
    const TINEarthworkCalculator& calculator,
    const std::vector<XY>& alignment,
    const CorridorParams& params = CorridorParams{});

// ---------- 6. 挖填深度分级统计 / 框选局域算量 / 地表汇水径流 / 挡墙vs放坡比选 (v6.0) ----------
struct DepthBand {
    std::string label;
    bool is_cut = true;
    int tri_count = 0;
    double area = 0.0;
    double area_pct = 0.0;
    double volume = 0.0;
};

struct DepthHistogramResult {
    std::vector<DepthBand> bands;
    double max_cut_depth = 0.0;
    double max_fill_depth = 0.0;
    double total_area = 0.0;
    std::string summary;
};

DepthHistogramResult compute_depth_histogram(const CalculationResult& result);

struct RegionQueryResult {
    double x0 = 0.0, y0 = 0.0, x1 = 0.0, y1 = 0.0;
    int tri_count = 0;
    double area = 0.0;
    double cut_volume = 0.0;
    double fill_volume = 0.0;
    double net_volume = 0.0;
    double min_nat_z = 0.0;
    double max_nat_z = 0.0;
    double avg_nat_z = 0.0;
    double max_cut_depth = 0.0;
    double max_fill_depth = 0.0;
};

RegionQueryResult compute_region_earthwork(
    const CalculationResult& result,
    double x0, double y0, double x1, double y1);

struct RunoffArrow {
    XY from;
    XY to;
    double slope_pct = 0.0;
};

struct RunoffSink {
    double x = 0.0;
    double y = 0.0;
    double z = 0.0;
    double depression_depth = 0.0;
    int inflow_count = 0;
};

struct RunoffAnalysisResult {
    std::vector<RunoffArrow> arrows;
    std::vector<RunoffSink> sinks;
    double avg_slope_pct = 0.0;
    double max_slope_pct = 0.0;
    std::string summary;
};

RunoffAnalysisResult compute_surface_runoff(const CalculationResult& result);

struct WallCompareParams {
    double length_m = 50.0;
    double height_m = 4.0;
    double slope_ratio = 1.25;           // 自然放坡坡率 1:m
    double soil_phi_deg = 30.0;          // 填土内摩擦角 (°)
    double concrete_cost_per_m3 = 580.0; // 重力式挡墙综合单价 (元/m³)
    double land_cost_per_m2 = 950.0;     // 征地/场坪占地面单价 (元/m²)
    double slope_protect_per_m2 = 95.0;  // 植草/格宾护坡单价 (元/m²)
    double earth_unit_cost = 24.0;       // 放坡多挖方土石单价 (元/m³)
};

struct WallCompareResult {
    double ka = 0.3333;
    double top_width_m = 0.5;
    double base_width_m = 2.0;
    double wall_volume_m3 = 0.0;
    double wall_total_cost = 0.0;
    double slope_land_width_m = 0.0;
    double slope_land_area_m2 = 0.0;
    double slope_total_cost = 0.0;
    double cost_diff = 0.0; // slope_total_cost - wall_total_cost (>0 说明挡墙更省)
    bool recommend_wall = false;
    std::string summary;
};

WallCompareResult compute_retaining_wall_comparison(const WallCompareParams& params);

// ---------- 7. 岩土多地层解析积分算量与造价分析 + Bishop 简化圆弧边坡稳定 (v6.1) ----------
struct GeoStratumDef {
    std::string name;
    double max_depth_m = 1.0;        // 本层底界最大开挖深度 (m)
    double unit_cost_per_m3 = 20.0;  // 综合开挖单价 (元/m³)
    double swell_factor = 1.20;      // 最初可松性系数 Ks
    std::string method;              // 建议施工工法
};

struct GeoStratumVolume {
    std::string name;
    std::string method;
    double depth_from_m = 0.0;
    double depth_to_m = 0.0;
    double natural_volume_m3 = 0.0;
    double loose_volume_m3 = 0.0;
    double volume_pct = 0.0;
    double unit_cost_per_m3 = 0.0;
    double subtotal_cost = 0.0;
};

struct GeoStrataResult {
    std::vector<GeoStratumVolume> strata;
    double total_cut_m3 = 0.0;
    double total_loose_m3 = 0.0;
    double rock_volume_m3 = 0.0;
    double rock_ratio_pct = 0.0;
    double total_cost = 0.0;
    double elapsed_ms = 0.0;
    std::string summary;
};

GeoStrataResult compute_geological_strata_volumes(
    const CalculationResult& result,
    const std::vector<GeoStratumDef>& defs = {});

struct BishopSlopeParams {
    double height_m = 8.0;            // 边坡垂直高度 H (m)
    double slope_ratio = 1.25;        // 放坡坡率 1:m（水平宽/竖直高）
    double cohesion_kpa = 18.0;       // 有效粘聚力 c' (kPa)
    double friction_deg = 24.0;       // 有效内摩擦角 φ' (°)
    double unit_weight_kn_m3 = 19.5;  // 土体天然重度 γ (kN/m³)
    double pore_pressure_ru = 0.0;    // 孔隙水压力系数 r_u (0~0.5)
    double surcharge_kpa = 0.0;       // 坡顶超载 q (kPa)
    int num_slices = 20;              // 条分数量
};

struct BishopSlipSlice {
    double x_mid = 0.0;
    double width = 0.0;
    double height = 0.0;
    double alpha_rad = 0.0;
    double weight_kn = 0.0;
};

struct BishopStabilityResult {
    double fs_min = 0.0;
    double crit_cx = 0.0;
    double crit_cy = 0.0;
    double crit_radius = 0.0;
    double entry_x = 0.0;
    double exit_x = 0.0;
    bool is_safe = false;
    std::string grade;
    double elapsed_ms = 0.0;
    std::vector<BishopSlipSlice> slices;
    std::string summary;
};

BishopStabilityResult compute_slope_stability_bishop(
    const BishopSlopeParams& params = BishopSlopeParams{});

// v7.0: 流域汇水排洪水力设计 (Rational + Manning) 与绿色碳排/借弃土核算
struct StormwaterParams {
    double rainfall_intensity_mm_hr = 85.0; // 设计暴雨强度 q (mm/h)
    double runoff_coeff = 0.65;             // 综合径流系数 Ψ
    double manning_n = 0.015;               // 衬砌边沟/混凝土管曼宁糙率 n
    double ditch_side_slope = 1.5;          // 梯形边沟边坡坡率 1:m
    double min_ditch_slope = 0.005;         // 最小纵坡 i_min
    int return_period_yr = 10;              // 设计重现期 (年)
};

struct WatershedOutlet {
    XY pos;
    double elevation = 0.0;
    double catchment_area_m2 = 0.0;
    int tri_count = 0;
};

struct StormwaterDesignResult {
    double total_catchment_ha = 0.0;
    double avg_slope = 0.0;
    double longest_flow_path_m = 0.0;
    double tc_min = 0.0;
    double peak_discharge_m3s = 0.0;
    double ditch_bottom_width_m = 0.0;
    double ditch_depth_m = 0.0;
    double ditch_velocity_ms = 0.0;
    int culvert_dn_mm = 400;
    double culvert_capacity_m3s = 0.0;
    int basin_count = 0;
    std::vector<WatershedOutlet> outlets;
    double elapsed_ms = 0.0;
    std::string summary;
};

StormwaterDesignResult compute_watershed_stormwater(
    const CalculationResult& result,
    const StormwaterParams& params = StormwaterParams{});

struct CarbonAccountingParams {
    double borrow_dist_km = 5.0;
    double spoil_dist_km = 4.5;
    double avg_haul_grade_pct = 3.0;
    double exc_diesel_l_per_m3 = 0.42;
    double compact_diesel_l_per_m3 = 0.18;
    double truck_diesel_l_per_m3_km = 0.16;
    double kg_co2_per_liter = 2.68;
    double carbon_price_per_ton = 90.0;
};

struct CarbonBalanceResult {
    double internal_reuse_m3 = 0.0;
    double external_borrow_m3 = 0.0;
    double external_spoil_m3 = 0.0;
    double internal_haul_dist_m = 0.0;
    double diesel_excavation_l = 0.0;
    double diesel_internal_haul_l = 0.0;
    double diesel_external_l = 0.0;
    double diesel_compaction_l = 0.0;
    double total_diesel_l = 0.0;
    double co2e_excavation_t = 0.0;
    double co2e_internal_haul_t = 0.0;
    double co2e_external_t = 0.0;
    double co2e_compaction_t = 0.0;
    double total_co2e_ton = 0.0;
    double carbon_cost = 0.0;
    double reuse_ratio_pct = 0.0;
    double elapsed_ms = 0.0;
    std::string summary;
};

CarbonBalanceResult compute_carbon_and_borrow_balance(
    const CalculationResult& result,
    const HaulPlanResult* haul = nullptr,
    const CarbonAccountingParams& params = CarbonAccountingParams{});

// v8.0: 调蓄池/库容-面积-水位曲线与建筑场坪放坡平场优化
struct StorageCurvePoint {
    double elevation = 0.0;
    double flooded_area_m2 = 0.0;
    double storage_volume_m3 = 0.0;
};

struct StorageCurveResult {
    double z_min = 0.0;
    double z_max = 0.0;
    double max_storage_m3 = 0.0;
    double max_flooded_area_m2 = 0.0;
    double target_volume_m3 = 0.0;
    double target_water_level = 0.0;
    bool target_reached = false;
    std::vector<StorageCurvePoint> points;
    double elapsed_ms = 0.0;
    std::string summary;
};

StorageCurveResult compute_storage_curve(
    const CalculationResult& result,
    int levels = 21,
    double target_volume_m3 = 0.0);

struct BuildingPadParams {
    double ffe_elevation = 0.0;
    bool auto_balance_ffe = true;
    double cut_slope_ratio = 1.0;
    double fill_slope_ratio = 1.5;
};

struct BuildingPadResult {
    double ffe_elevation = 0.0;
    double pad_area_m2 = 0.0;
    double disturbed_area_m2 = 0.0;
    double pad_cut_m3 = 0.0;
    double pad_fill_m3 = 0.0;
    double slope_cut_m3 = 0.0;
    double slope_fill_m3 = 0.0;
    double total_cut_m3 = 0.0;
    double total_fill_m3 = 0.0;
    double net_volume_m3 = 0.0;
    std::vector<XY> pad_ring;
    std::vector<XY> daylight_ring;
    double elapsed_ms = 0.0;
    std::string summary;
};

BuildingPadResult compute_building_pad_grading(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& pad_ring,
    const BuildingPadParams& params = BuildingPadParams{});

// 大地测量二维 Helmert 四参数配准与施工放样表生成
struct HelmertControlPair {
    std::string name;
    double src_x = 0.0;
    double src_y = 0.0;
    double dst_x = 0.0;
    double dst_y = 0.0;
};

struct HelmertTransformResult {
    double dx = 0.0;
    double dy = 0.0;
    double scale = 1.0;
    double scale_ppm = 0.0;
    double rotation_deg = 0.0;
    double a = 1.0;
    double b = 0.0;
    double rmse = 0.0;
    double max_residual = 0.0;
    std::vector<double> res_x;
    std::vector<double> res_y;
    bool valid = false;
    std::string summary;
};

HelmertTransformResult fit_helmert_4param(const std::vector<HelmertControlPair>& pairs);
XY apply_helmert_point(const HelmertTransformResult& tf, const XY& pt);
void apply_helmert_to_project(ProjectData& project, const HelmertTransformResult& tf);

struct StakeoutPoint {
    std::string id;
    std::string category;
    double x = 0.0;
    double y = 0.0;
    double natural_z = 0.0;
    double design_z = 0.0;
    double delta_z = 0.0;
    std::string instruction;
};

struct StakeoutTableResult {
    std::vector<StakeoutPoint> points;
    int boundary_count = 0;
    int zero_line_count = 0;
    int grid_count = 0;
    double elapsed_ms = 0.0;
    std::string summary;
};

StakeoutTableResult generate_stakeout_table(
    const CalculationResult& result,
    const std::vector<XY>& boundary = {},
    double grid_spacing = 20.0);

// v9.0: 市政管沟开挖/垫层/回填与超深支护计算 + 两期实测进度结算与超挖审计
struct PipeTrenchParams {
    double pipe_diameter_m = 0.6;
    double bedding_thickness_m = 0.2;
    double work_width_each_side_m = 0.4;
    double side_slope_ratio = 0.5;
    double shoring_depth_threshold_m = 3.0;
    double min_cover_m = 1.0;
    double start_invert_z = 0.0;
    bool auto_invert_from_cover = true;
    double pipe_slope_pct = 0.5;
    double sample_step_m = 5.0;
};

struct PipeTrenchStation {
    double chainage = 0.0;
    double x = 0.0;
    double y = 0.0;
    double natural_z = 0.0;
    double invert_z = 0.0;
    double trench_bottom_z = 0.0;
    double depth_m = 0.0;
    double cover_m = 0.0;
    double bottom_width_m = 0.0;
    double top_width_m = 0.0;
    double excavation_area_m2 = 0.0;
    double backfill_area_m2 = 0.0;
    bool shored = false;
};

struct PipeTrenchResult {
    double total_length_m = 0.0;
    double excavation_m3 = 0.0;
    double pipe_displacement_m3 = 0.0;
    double bedding_m3 = 0.0;
    double backfill_m3 = 0.0;
    double spoil_m3 = 0.0;
    double shoring_area_m2 = 0.0;
    double max_depth_m = 0.0;
    double avg_depth_m = 0.0;
    double min_cover_m = 0.0;
    bool cover_ok = true;
    std::vector<PipeTrenchStation> stations;
    std::vector<XY> alignment;
    double elapsed_ms = 0.0;
    std::string summary;
};

PipeTrenchResult compute_pipe_trench(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& alignment = {},
    const PipeTrenchParams& params = PipeTrenchParams{});

struct ProgressAuditParams {
    double cut_unit_price = 28.0;
    double fill_unit_price = 22.0;
};

struct ProgressAuditResult {
    double planned_cut_m3 = 0.0;
    double planned_fill_m3 = 0.0;
    double done_cut_m3 = 0.0;
    double done_fill_m3 = 0.0;
    double remaining_cut_m3 = 0.0;
    double remaining_fill_m3 = 0.0;
    double over_cut_m3 = 0.0;
    double over_fill_m3 = 0.0;
    double payable_cut_m3 = 0.0;
    double payable_fill_m3 = 0.0;
    double cut_completion_pct = 0.0;
    double fill_completion_pct = 0.0;
    double overall_completion_pct = 0.0;
    double stage_payable_cost = 0.0;
    double evaluated_area_m2 = 0.0;
    double elapsed_ms = 0.0;
    std::string summary;
};

ProgressAuditResult compute_progress_audit(
    const TINEarthworkCalculator& orig_calc,
    const CalculationResult& orig_res,
    const std::vector<SurveyPoint>& stage_pts,
    const ProgressAuditParams& params = ProgressAuditParams{});

// 料堆/渣土堆体体积测算（斜坡基底最小二乘拟合 + 精确棱柱积分）
struct StockpileParams {
    double bulk_density_t_m3 = 1.65;
    double unit_price_per_ton = 65.0;
    std::string material_name = "碎石/砂料";
};

struct StockpileResult {
    double volume_above_m3 = 0.0;
    double volume_below_m3 = 0.0;
    double footprint_area_m2 = 0.0;
    double surface_area_3d_m2 = 0.0;
    double perimeter_m = 0.0;
    double peak_z = 0.0;
    double base_avg_z = 0.0;
    double max_height_m = 0.0;
    double mean_height_m = 0.0;
    double mass_ton = 0.0;
    double estimated_value = 0.0;
    double base_plane_a = 0.0;
    double base_plane_b = 0.0;
    double base_plane_c = 0.0;
    std::vector<XY> toe_ring;
    double elapsed_ms = 0.0;
    std::string summary;
};

StockpileResult compute_stockpile_volume(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& toe_polygon = {},
    const StockpileParams& params = StockpileParams{});

// 两点视线通视剖面 & 360° 极坐标视域覆盖分析
struct LosProfilePoint {
    double dist_m = 0.0;
    double x = 0.0;
    double y = 0.0;
    double ground_z = 0.0;
    double ray_z = 0.0;
    bool visible = true;
};

struct LineOfSightResult {
    bool visible = true;
    double distance_m = 0.0;
    double min_clearance_m = 0.0;
    XY blocking_point{0.0, 0.0};
    std::vector<LosProfilePoint> profile;
    std::string summary;
};

LineOfSightResult compute_line_of_sight(
    const TINEarthworkCalculator& calc,
    const XY& observer,
    const XY& target,
    double obs_h = 2.5,
    double tgt_h = 1.5,
    int samples = 80);

struct ViewshedRay {
    double azimuth_deg = 0.0;
    XY end_pt{0.0, 0.0};
    double visible_dist_m = 0.0;
    double total_dist_m = 0.0;
    int samples_visible = 0;
};

struct ViewshedParams {
    double observer_height_m = 2.5;
    double target_height_m = 1.5;
    double max_radius_m = 0.0;
    int n_azimuths = 72;
    int n_steps = 36;
};

struct ViewshedResult {
    XY observer{0.0, 0.0};
    double observer_z = 0.0;
    double max_radius_m = 0.0;
    double visible_ratio_pct = 0.0;
    double visible_area_m2 = 0.0;
    double total_area_m2 = 0.0;
    std::vector<ViewshedRay> rays;
    double elapsed_ms = 0.0;
    std::string summary;
};

ViewshedResult compute_viewshed_analysis(
    const TINEarthworkCalculator& calc,
    const XY& observer,
    const ViewshedParams& params = ViewshedParams{});

// 光伏/开发场地 8 方位坡向玫瑰与适建性评估
struct AspectSectorStat {
    std::string label;
    double center_deg = 0.0;
    double area_m2 = 0.0;
    double area_pct = 0.0;
    double avg_slope_deg = 0.0;
};

struct SolarSuitabilityParams {
    double latitude_deg = 31.2;
    double m2_per_kwp = 12.0;
    double peak_sun_hours_yr = 1350.0;
};

struct SolarSuitabilityResult {
    double total_area_m2 = 0.0;
    double grade_a_area_m2 = 0.0;
    double grade_b_area_m2 = 0.0;
    double grade_c_area_m2 = 0.0;
    double grade_d_area_m2 = 0.0;
    double optimal_area_pct = 0.0;
    double avg_slope_deg = 0.0;
    double avg_irradiance_factor = 0.0;
    double installable_mwp = 0.0;
    double annual_mwh = 0.0;
    std::vector<AspectSectorStat> sectors;
    std::string dominant_aspect;
    double elapsed_ms = 0.0;
    std::string summary;
};

SolarSuitabilityResult compute_solar_suitability(
    const CalculationResult& result,
    const SolarSuitabilityParams& params = SolarSuitabilityParams{});

// v10.0: 洪水淹没风险分析 + 分期分区施工 S 曲线 + 地质钻孔 IDW 三维基岩面插值
struct FloodRiskBand {
    std::string label;
    double min_depth_m = 0.0;
    double max_depth_m = 0.0;
    double area_m2 = 0.0;
    double area_pct = 0.0;
    double volume_m3 = 0.0;
};

struct FloodSimResult {
    double water_level_m = 0.0;
    double z_min = 0.0;
    double z_max = 0.0;
    double total_area_m2 = 0.0;
    double flooded_area_m2 = 0.0;
    double flooded_ratio_pct = 0.0;
    double flood_volume_m3 = 0.0;
    double max_depth_m = 0.0;
    double mean_depth_m = 0.0;
    std::vector<FloodRiskBand> risk_bands;
    std::vector<Segment> shoreline_segments;
    double elapsed_ms = 0.0;
    std::string summary;
};

FloodSimResult compute_flood_simulation(
    const CalculationResult& result,
    double water_level_m = std::numeric_limits<double>::quiet_NaN());

struct PhasingParams {
    int num_phases = 4;
    double advance_azimuth_deg = 0.0;
    bool auto_principal_axis = true;
    double daily_capacity_m3 = 2500.0;
    double cut_unit_cost = 28.0;
    double fill_unit_cost = 22.0;
};

struct PhaseZoneItem {
    int phase_index = 1;
    std::string name;
    double area_m2 = 0.0;
    double cut_m3 = 0.0;
    double fill_m3 = 0.0;
    double internal_reuse_m3 = 0.0;
    double net_m3 = 0.0;
    double duration_days = 0.0;
    double phase_cost = 0.0;
    double cum_volume_pct = 0.0;
    double cum_cost = 0.0;
    double split_min_proj = 0.0;
    double split_max_proj = 0.0;
};

struct PhasingPlanResult {
    double advance_azimuth_deg = 0.0;
    double total_days = 0.0;
    double total_cost = 0.0;
    double peak_phase_volume_m3 = 0.0;
    std::vector<PhaseZoneItem> phases;
    double elapsed_ms = 0.0;
    std::string summary;
};

PhasingPlanResult compute_earthwork_phasing(
    const CalculationResult& result,
    const PhasingParams& params = PhasingParams{});

struct BoreholeLog {
    std::string id;
    double x = 0.0;
    double y = 0.0;
    double soil_thickness_m = 1.5;
    double weathered_rock_thickness_m = 2.0;
};

struct BoreholePricingParams {
    double soil_unit_cost = 24.0;
    double weathered_unit_cost = 68.0;
    double hard_rock_unit_cost = 145.0;
    double blast_drill_m_per_m3 = 0.42;
    double idw_power = 2.0;
};

struct BoreholeBedrockResult {
    int borehole_count = 0;
    double soil_cut_m3 = 0.0;
    double weathered_rock_cut_m3 = 0.0;
    double hard_rock_cut_m3 = 0.0;
    double total_cut_m3 = 0.0;
    double hard_rock_ratio_pct = 0.0;
    double blast_drill_meters = 0.0;
    double total_excavation_cost = 0.0;
    double avg_soil_thickness_m = 0.0;
    double avg_bedrock_depth_m = 0.0;
    std::vector<BoreholeLog> boreholes;
    double elapsed_ms = 0.0;
    std::string summary;
};

BoreholeBedrockResult compute_borehole_bedrock_volumes(
    const CalculationResult& result,
    const std::vector<BoreholeLog>& boreholes = {},
    const BoreholePricingParams& params = BoreholePricingParams{});

} // namespace tin
