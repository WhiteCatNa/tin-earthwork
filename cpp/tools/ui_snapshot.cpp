// 无头界面截图：加载 .tinproj.json，算量后把工作站界面光栅化为 PPM。
// 复用 record_cass_demo.cpp 的软件光栅器，不依赖窗口系统。
// 用法：ui_snapshot <工程.tinproj.json> <输出.ppm> [2d|3d] [light|dark] [检查器页签] [缩放倍数]
#define main record_cass_demo_main
#include "record_cass_demo.cpp"
#undef main

#include <fstream>

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "Usage: " << argv[0] << " <in.tinproj.json> <out.ppm> [2d|3d] [light|dark] [tab] [scale]\n";
        return 2;
    }
    const bool view3d = argc > 3 && std::string(argv[3]) == "3d";
    const bool dark = !(argc > 4 && std::string(argv[4]) == "light");
    const int tab = argc > 5 ? std::atoi(argv[5]) : 2;
    const float scale = argc > 6 ? static_cast<float>(std::atof(argv[6])) : 2.0f;

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.DisplaySize = ImVec2(static_cast<float>(kUiW), static_cast<float>(kUiH));
    io.DeltaTime = 1.0f / 60.0f;
    io.BackendFlags |= ImGuiBackendFlags_RendererHasVtxOffset;
    tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, scale);
    unsigned char* tex = nullptr;
    int tw = 0, th = 0;
    io.Fonts->GetTexDataAsRGBA32(&tex, &tw, &th);
    io.Fonts->SetTexID(static_cast<ImTextureID>(1));
    FontAtlasView atlas{tex, tw, th};

    tin::ui::CassApp app(nullptr, fonts);
    app.set_dark_mode(dark);
    if (!app.load_project_from_path(argv[1]) || !app.run_calculation()) {
        std::cerr << "Load or calculation failed\n";
        return 1;
    }
    app.set_inspector_tab(tab);
    app.set_3d_view(view3d);
    auto frames = [&](int n) {
        for (int i = 0; i < n; ++i) {
            ImGui::NewFrame();
            app.render();
            ImGui::Render();
        }
    };
    frames(4);
    app.zoom_extents();
    frames(8);

    Framebuffer fb(static_cast<int>(kUiW * scale), static_cast<int>(kUiH * scale));
    rasterize_draw_data_mt(fb, atlas, ImGui::GetDrawData(), ImGui::GetStyle().Colors[ImGuiCol_WindowBg], true,
                           Affine2D{scale, 0.0f, 0.0f}, 4);
    std::ofstream out(argv[2], std::ios::binary);
    out << "P6\n" << fb.width << " " << fb.height << "\n255\n";
    out.write(reinterpret_cast<const char*>(fb.rgb.data()), static_cast<std::streamsize>(fb.rgb.size()));
    const auto* r = app.result();
    std::cout << "cut=" << r->total_cut << " fill=" << r->total_fill << " tris=" << r->triangle_count
              << " elapsed_ms=" << r->elapsed_ms << "\n";
    return out ? 0 : 1;
}
