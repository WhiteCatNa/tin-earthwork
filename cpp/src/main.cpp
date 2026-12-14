#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shellapi.h>
#include <d3d11.h>
#include <dxgi.h>

#ifndef WM_DPICHANGED
#define WM_DPICHANGED 0x02E0
#endif

#include "imgui.h"
#include "backends/imgui_impl_dx11.h"
#include "backends/imgui_impl_win32.h"

#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/theme.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(
    HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam);

namespace {

ID3D11Device* g_pd3dDevice = nullptr;
ID3D11DeviceContext* g_pd3dDeviceContext = nullptr;
IDXGISwapChain* g_pSwapChain = nullptr;
ID3D11RenderTargetView* g_mainRenderTargetView = nullptr;
UINT g_ResizeWidth = 0;
UINT g_ResizeHeight = 0;
bool g_SwapChainOccluded = false;
float g_PendingDpiScale = 0.0f;

void CleanupRenderTarget() {
    if (g_mainRenderTargetView) {
        g_mainRenderTargetView->Release();
        g_mainRenderTargetView = nullptr;
    }
}

bool CreateRenderTarget() {
    if (!g_pSwapChain || !g_pd3dDevice) return false;
    CleanupRenderTarget();
    ID3D11Texture2D* pBackBuffer = nullptr;
    if (FAILED(g_pSwapChain->GetBuffer(0, IID_PPV_ARGS(&pBackBuffer))) || !pBackBuffer) {
        return false;
    }
    const HRESULT hr = g_pd3dDevice->CreateRenderTargetView(pBackBuffer, nullptr, &g_mainRenderTargetView);
    pBackBuffer->Release();
    return SUCCEEDED(hr) && g_mainRenderTargetView != nullptr;
}

void CleanupDeviceD3D() {
    if (g_pd3dDeviceContext) {
        g_pd3dDeviceContext->OMSetRenderTargets(0, nullptr, nullptr);
        g_pd3dDeviceContext->ClearState();
        g_pd3dDeviceContext->Flush();
    }
    CleanupRenderTarget();
    if (g_pSwapChain) { g_pSwapChain->Release(); g_pSwapChain = nullptr; }
    if (g_pd3dDeviceContext) { g_pd3dDeviceContext->Release(); g_pd3dDeviceContext = nullptr; }
    if (g_pd3dDevice) { g_pd3dDevice->Release(); g_pd3dDevice = nullptr; }
}

bool CreateDeviceD3D(HWND hWnd) {
    DXGI_SWAP_CHAIN_DESC sd{};
    sd.BufferCount = 2;
    sd.BufferDesc.Width = 0;
    sd.BufferDesc.Height = 0;
    sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.BufferDesc.RefreshRate.Numerator = 60;
    sd.BufferDesc.RefreshRate.Denominator = 1;
    sd.Flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_MODE_SWITCH;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    sd.OutputWindow = hWnd;
    sd.SampleDesc.Count = 1;
    sd.SampleDesc.Quality = 0;
    sd.Windowed = TRUE;
    sd.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;

    UINT createDeviceFlags = 0;
    D3D_FEATURE_LEVEL featureLevel{};
    const D3D_FEATURE_LEVEL featureLevelArray[2] = {
        D3D_FEATURE_LEVEL_11_0,
        D3D_FEATURE_LEVEL_10_0,
    };

    HRESULT res = D3D11CreateDeviceAndSwapChain(
        nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, createDeviceFlags,
        featureLevelArray, 2, D3D11_SDK_VERSION, &sd, &g_pSwapChain,
        &g_pd3dDevice, &featureLevel, &g_pd3dDeviceContext);
    if (FAILED(res)) {
        res = D3D11CreateDeviceAndSwapChain(
            nullptr, D3D_DRIVER_TYPE_WARP, nullptr, createDeviceFlags,
            featureLevelArray, 2, D3D11_SDK_VERSION, &sd, &g_pSwapChain,
            &g_pd3dDevice, &featureLevel, &g_pd3dDeviceContext);
    }
    if (FAILED(res)) {
        return false;
    }

    if (!CreateRenderTarget()) {
        CleanupDeviceD3D();
        return false;
    }
    return true;
}

bool capture_backbuffer_png(const std::string& utf8_path) {
    if (!g_pSwapChain || !g_pd3dDevice || !g_pd3dDeviceContext) return false;
    ID3D11Texture2D* back_buf = nullptr;
    if (FAILED(g_pSwapChain->GetBuffer(0, IID_PPV_ARGS(&back_buf))) || !back_buf) {
        return false;
    }

    D3D11_TEXTURE2D_DESC desc{};
    back_buf->GetDesc(&desc);
    if (desc.Width == 0 || desc.Height == 0 || desc.Width > 32768 || desc.Height > 32768) {
        back_buf->Release();
        return false;
    }

    D3D11_TEXTURE2D_DESC staging_desc = desc;
    staging_desc.Usage = D3D11_USAGE_STAGING;
    staging_desc.BindFlags = 0;
    staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    staging_desc.MiscFlags = 0;
    staging_desc.SampleDesc.Count = 1;
    staging_desc.SampleDesc.Quality = 0;

    ID3D11Texture2D* staging = nullptr;
    HRESULT hr = g_pd3dDevice->CreateTexture2D(&staging_desc, nullptr, &staging);
    if (FAILED(hr) || !staging) {
        back_buf->Release();
        return false;
    }

    g_pd3dDeviceContext->CopyResource(staging, back_buf);
    back_buf->Release();

    D3D11_MAPPED_SUBRESOURCE mapped{};
    hr = g_pd3dDeviceContext->Map(staging, 0, D3D11_MAP_READ, 0, &mapped);
    if (FAILED(hr) || !mapped.pData) {
        if (SUCCEEDED(hr)) g_pd3dDeviceContext->Unmap(staging, 0);
        staging->Release();
        return false;
    }

    const int w = static_cast<int>(desc.Width);
    const int h = static_cast<int>(desc.Height);
    const size_t row_bytes = static_cast<size_t>(w) * 4u;
    if (mapped.RowPitch < row_bytes) {
        g_pd3dDeviceContext->Unmap(staging, 0);
        staging->Release();
        return false;
    }

    std::vector<std::uint8_t> rgba;
    bool copy_ok = false;
    try {
        rgba.resize(row_bytes * static_cast<size_t>(h));
        const auto* src = static_cast<const std::uint8_t*>(mapped.pData);
        for (int y = 0; y < h; ++y) {
            const std::uint8_t* row_src = src + static_cast<size_t>(y) * mapped.RowPitch;
            std::uint8_t* row_dst = rgba.data() + static_cast<size_t>(y) * row_bytes;
            std::memcpy(row_dst, row_src, row_bytes);
            for (int x = 0; x < w; ++x) {
                row_dst[static_cast<size_t>(x) * 4u + 3u] = 255;
            }
        }
        copy_ok = true;
    } catch (...) {
        copy_ok = false;
    }

    g_pd3dDeviceContext->Unmap(staging, 0);
    staging->Release();

    if (!copy_ok) return false;

    try {
        tin::save_rgba_png(rgba.data(), w, h, utf8_path);
        return true;
    } catch (...) {
        return false;
    }
}

LRESULT WINAPI WndProc(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    if (ImGui_ImplWin32_WndProcHandler(hWnd, msg, wParam, lParam)) {
        return 1;
    }
    switch (msg) {
    case WM_SIZE:
        if (wParam == SIZE_MINIMIZED) return 0;
        {
            const UINT w = LOWORD(lParam);
            const UINT h = HIWORD(lParam);
            if (w > 0 && h > 0) {
                g_ResizeWidth = w;
                g_ResizeHeight = h;
            }
        }
        return 0;
    case WM_DPICHANGED: {
        const UINT new_dpi = HIWORD(wParam);
        if (new_dpi > 0) {
            g_PendingDpiScale = std::clamp(static_cast<float>(new_dpi) / 96.0f, 1.0f, 3.0f);
        }
        if (const RECT* suggested = reinterpret_cast<const RECT*>(lParam)) {
            SetWindowPos(
                hWnd, nullptr,
                suggested->left, suggested->top,
                suggested->right - suggested->left,
                suggested->bottom - suggested->top,
                SWP_NOZORDER | SWP_NOACTIVATE);
        }
        return 0;
    }
    case WM_SYSCOMMAND:
        if ((wParam & 0xfff0) == SC_KEYMENU) return 0;
        break;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcW(hWnd, msg, wParam, lParam);
}

void enable_dpi_awareness() {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32) {
        using Fn = BOOL(WINAPI*)(HANDLE);
        FARPROC proc = GetProcAddress(u32, "SetProcessDpiAwarenessContext");
        if (proc) {
            Fn fn = nullptr;
            static_assert(sizeof(fn) == sizeof(proc));
            std::memcpy(&fn, &proc, sizeof(fn));
            if (fn(reinterpret_cast<HANDLE>(static_cast<INT_PTR>(-4)) /* DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 */)) {
                return;
            }
        }
    }
    ImGui_ImplWin32_EnableDpiAwareness();
}

float clamp_dpi_scale(float raw) {
    if (!std::isfinite(raw) || raw < 1.0f) return 1.0f;
    return std::clamp(raw, 1.0f, 3.0f);
}

} // namespace

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE, PWSTR, int nCmdShow) {
    enable_dpi_awareness();

    int argc = 0;
    LPWSTR* argv_w = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::vector<std::string> args;
    if (argv_w) {
        args.reserve(static_cast<size_t>(argc));
        for (int i = 0; i < argc; ++i) {
            args.push_back(tin::wide_to_utf8(argv_w[i]));
        }
        LocalFree(argv_w);
    }

    std::string demo_file;
    std::string capture_dir;
    std::string startup_file;
    for (size_t i = 1; i < args.size(); ++i) {
        if (args[i] == "--demo" && i + 1 < args.size()) {
            demo_file = args[++i];
        } else if (args[i] == "--capture-dir" && i + 1 < args.size()) {
            capture_dir = args[++i];
        } else if (args[i].rfind("--", 0) != 0 && startup_file.empty()) {
            startup_file = args[i];
        }
    }
    const bool demo_mode = !demo_file.empty();

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_CLASSDC;
    wc.lpfnWndProc = WndProc;
    wc.hInstance = hInstance;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.lpszClassName = L"TinEarthworkCassWndClass";
    if (RegisterClassExW(&wc) == 0) {
        return 1;
    }

    bool class_registered = true;
    HWND hwnd = nullptr;
    bool d3d_ready = false;
    bool imgui_ctx_ready = false;
    bool win32_ready = false;
    bool dx11_ready = false;
    std::unique_ptr<tin::ui::CassApp> app;
    int exit_code = 0;

    auto cleanup_all = [&]() {
        app.reset();
        if (dx11_ready) {
            ImGui_ImplDX11_Shutdown();
            dx11_ready = false;
        }
        if (win32_ready) {
            ImGui_ImplWin32_Shutdown();
            win32_ready = false;
        }
        if (imgui_ctx_ready) {
            ImGui::DestroyContext();
            imgui_ctx_ready = false;
        }
        if (d3d_ready) {
            CleanupDeviceD3D();
            d3d_ready = false;
        }
        if (hwnd) {
            DestroyWindow(hwnd);
            hwnd = nullptr;
        }
        if (class_registered) {
            UnregisterClassW(wc.lpszClassName, wc.hInstance);
            class_registered = false;
        }
    };

    try {
        int client_w = 1600;
        int client_h = 940;
        if (!demo_mode) {
            HMONITOR primary_mon = MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY);
            const float mon_dpi = clamp_dpi_scale(ImGui_ImplWin32_GetDpiScaleForMonitor(primary_mon));
            client_w = static_cast<int>(std::lround(1600.0f * mon_dpi));
            client_h = static_cast<int>(std::lround(940.0f * mon_dpi));
            MONITORINFO mi{};
            mi.cbSize = sizeof(mi);
            if (primary_mon && GetMonitorInfoW(primary_mon, &mi)) {
                const int max_w = std::max(640, static_cast<int>((mi.rcWork.right - mi.rcWork.left) * 92 / 100));
                const int max_h = std::max(480, static_cast<int>((mi.rcWork.bottom - mi.rcWork.top) * 92 / 100));
                client_w = std::min(client_w, max_w);
                client_h = std::min(client_h, max_h);
            }
        }

        RECT wr{0, 0, client_w, client_h};
        AdjustWindowRectEx(&wr, WS_OVERLAPPEDWINDOW, FALSE, 0);
        hwnd = CreateWindowExW(
            0, wc.lpszClassName,
            L"TIN 土方自动算量工作站 v11.0 — 南方CASS CAD 版 (C++20 / Direct3D 11)",
            WS_OVERLAPPEDWINDOW,
            CW_USEDEFAULT, CW_USEDEFAULT,
            wr.right - wr.left, wr.bottom - wr.top,
            nullptr, nullptr, wc.hInstance, nullptr);

        if (!hwnd) {
            cleanup_all();
            return 1;
        }

        tin::ui::configure_win32_dark_titlebar(hwnd);

        if (!CreateDeviceD3D(hwnd)) {
            CleanupDeviceD3D();
            cleanup_all();
            return 2;
        }
        d3d_ready = true;

        ShowWindow(hwnd, demo_mode ? SW_SHOWNOACTIVATE : nCmdShow);
        UpdateWindow(hwnd);

        IMGUI_CHECKVERSION();
        ImGui::CreateContext();
        imgui_ctx_ready = true;
        ImGuiIO& io = ImGui::GetIO();
        io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
        io.IniFilename = nullptr;

        const float initial_dpi_scale = demo_mode ? 1.0f : clamp_dpi_scale(ImGui_ImplWin32_GetDpiScaleForHwnd(hwnd));
        float current_dpi_scale = initial_dpi_scale;
        tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(initial_dpi_scale);

        if (!ImGui_ImplWin32_Init(hwnd)) {
            cleanup_all();
            return 2;
        }
        win32_ready = true;

        if (!ImGui_ImplDX11_Init(g_pd3dDevice, g_pd3dDeviceContext)) {
            cleanup_all();
            return 2;
        }
        dx11_ready = true;

        app = std::make_unique<tin::ui::CassApp>(hwnd, fonts);

        bool device_lost = false;
        auto render_frame = [&](bool vsync) {
            if (device_lost || !g_pSwapChain || !g_pd3dDevice || !g_pd3dDeviceContext) return;
            RECT cr{};
            if (!GetClientRect(hwnd, &cr) || cr.right <= cr.left || cr.bottom <= cr.top) {
                return;
            }
            if (g_ResizeWidth != 0 && g_ResizeHeight != 0) {
                g_pd3dDeviceContext->OMSetRenderTargets(0, nullptr, nullptr);
                CleanupRenderTarget();
                const HRESULT resize_hr = g_pSwapChain->ResizeBuffers(
                    0, g_ResizeWidth, g_ResizeHeight, DXGI_FORMAT_UNKNOWN, 0);
                g_ResizeWidth = g_ResizeHeight = 0;
                if (resize_hr == DXGI_ERROR_DEVICE_REMOVED || resize_hr == DXGI_ERROR_DEVICE_RESET) {
                    device_lost = true;
                    return;
                }
                if (SUCCEEDED(resize_hr)) {
                    CreateRenderTarget();
                }
            }
            if (!g_mainRenderTargetView && !CreateRenderTarget()) {
                return;
            }
            if (!demo_mode && g_PendingDpiScale > 0.0f) {
                const float next_scale = clamp_dpi_scale(g_PendingDpiScale);
                g_PendingDpiScale = 0.0f;
                if (std::fabs(next_scale - current_dpi_scale) > 0.01f) {
                    current_dpi_scale = next_scale;
                    tin::ui::apply_cass_style(app ? app->canvas().dark_mode : true, current_dpi_scale);
                    ImGui::GetIO().FontGlobalScale = current_dpi_scale / initial_dpi_scale;
                }
            }

            ImGui_ImplDX11_NewFrame();
            ImGui_ImplWin32_NewFrame();
            ImGui::NewFrame();

            app->render();

            ImGui::Render();
            const auto& clear_bg = tin::ui::theme_palette(app ? app->canvas().dark_mode : true).window_bg;
            const float clear_col[4] = {clear_bg.x, clear_bg.y, clear_bg.z, 1.0f};
            g_pd3dDeviceContext->OMSetRenderTargets(1, &g_mainRenderTargetView, nullptr);
            g_pd3dDeviceContext->ClearRenderTargetView(g_mainRenderTargetView, clear_col);
            ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
            const HRESULT present_hr = g_pSwapChain->Present(vsync ? 1 : 0, 0);
            if (present_hr == DXGI_ERROR_DEVICE_REMOVED || present_hr == DXGI_ERROR_DEVICE_RESET) {
                device_lost = true;
                return;
            }
            g_SwapChainOccluded = (present_hr == DXGI_STATUS_OCCLUDED);
        };

        auto pump_messages = []() {
            MSG msg{};
            while (PeekMessageW(&msg, nullptr, 0U, 0U, PM_REMOVE)) {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        };

        if (demo_mode) {
            if (!capture_dir.empty()) {
                std::error_code ec;
                std::filesystem::create_directories(std::filesystem::path(tin::utf8_to_wide(capture_dir)), ec);
                if (ec) {
                    exit_code = 4;
                }
            }
            if (!app->load_points_from_path(demo_file)) {
                exit_code = 3;
            } else {
                double target_h = 50.0;
                if (!(app->min_z() < target_h && target_h < app->max_z())) {
                    target_h = std::round(app->avg_z() * 100.0) / 100.0;
                }
                app->set_design_elevation(target_h);
                app->generate_rect_boundary(0.0);
                app->enable_grid_check(true, 15.0);
                app->enable_contours(true, 0.0);
                app->run_calculation();
                app->generate_quick_profile(true);
                int mix_id = app->first_mixed_triangle_id();
                if (mix_id >= 0) app->set_selected_triangle(mix_id);
                app->zoom_extents();

                auto save_shot = [&](const std::string& filename) {
                    for (int k = 0; k < 4; ++k) {
                        pump_messages();
                        render_frame(false);
                    }
                    if (!capture_dir.empty()) {
                        std::filesystem::path outp = std::filesystem::path(tin::utf8_to_wide(capture_dir)) /
                                                     tin::utf8_to_wide(filename);
                        if (!capture_backbuffer_png(tin::wide_to_utf8(outp.wstring()))) {
                            exit_code = 4;
                        }
                    }
                };

                app->set_dark_mode(true);
                app->set_inspector_tab(2);
                app->zoom_extents();
                save_shot("cass_01_main_dark.png");

                app->run_sections_action(25.0, 0.0);
                app->set_inspector_tab(3);
                save_shot("cass_02_profile.png");

                app->set_inspector_tab(1);
                save_shot("cass_03_points.png");

                app->set_dark_mode(false);
                app->set_inspector_tab(0);
                save_shot("cass_04_light_layout.png");

                // Wave 3: 3D 地形视口 + 分层/调配/放坡工程专题
                app->set_dark_mode(true);
                app->compute_strata_action();
                app->compute_haul_action();
                app->compute_slope_action();
                app->set_inspector_tab(5);
                app->set_3d_view(true);
                save_shot("cass_05_3d_terrain.png");

                app->set_3d_view(false);
                app->zoom_extents();
                save_shot("cass_06_haul_slope_2d.png");
            }
        } else {
            if (!startup_file.empty()) {
                std::string lower = startup_file;
                for (char& ch : lower) {
                    if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
                }
                if (lower.size() >= 5 && lower.substr(lower.size() - 5) == ".json") {
                    app->load_project_from_path(startup_file);
                } else {
                    app->load_points_from_path(startup_file);
                }
            }

            bool done = false;
            while (!done) {
                MSG msg{};
                while (PeekMessageW(&msg, nullptr, 0U, 0U, PM_REMOVE)) {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                    if (msg.message == WM_QUIT) done = true;
                }
                if (done || device_lost) break;
                if (IsIconic(hwnd) ||
                    (g_SwapChainOccluded && g_pSwapChain &&
                     g_pSwapChain->Present(0, DXGI_PRESENT_TEST) == DXGI_STATUS_OCCLUDED)) {
                    Sleep(16);
                    continue;
                }
                g_SwapChainOccluded = false;
                render_frame(true);
                if (device_lost) {
                    if (!demo_mode) {
                        MessageBoxW(hwnd, L"显卡设备已重置或移除，工作站将安全退出。",
                                    L"TIN 土方自动算量工作站", MB_OK | MB_ICONWARNING);
                    }
                    exit_code = 6;
                    break;
                }
            }
        }
    } catch (const std::exception& e) {
        std::fprintf(stderr, "TIN Earthwork fatal error: %s\n", e.what());
        if (!demo_mode) {
            std::wstring wmsg = L"程序运行遇到未处理异常，将安全退出：\n" + tin::utf8_to_wide(e.what());
            MessageBoxW(hwnd, wmsg.c_str(), L"TIN 土方自动算量工作站", MB_OK | MB_ICONERROR);
        }
        exit_code = 5;
    } catch (...) {
        std::fprintf(stderr, "TIN Earthwork fatal unknown exception.\n");
        if (!demo_mode) {
            MessageBoxW(hwnd, L"程序运行遇到未知异常，将安全退出。", L"TIN 土方自动算量工作站", MB_OK | MB_ICONERROR);
        }
        exit_code = 5;
    }

    cleanup_all();
    return exit_code;
}
