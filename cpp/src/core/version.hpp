#pragma once

namespace tin {

inline constexpr const char* TIN_CASS_VERSION_STR = "11.0.0";
inline constexpr const char* TIN_CASS_APP_VERSION_STR = "11.0.0-cpp";
inline constexpr const char* TIN_CASS_EDITION_STR = "TIN-CASS-SCHOLAR v11.0";
inline constexpr const char* TIN_CASS_COMPANY_STR = "安徽铁建工程有限公司";
inline constexpr const char* TIN_CASS_AUTHOR_STR = "蒋志伟";

#if defined(__APPLE__)
inline constexpr const char* TIN_CASS_BACKEND_STR = "Cocoa + Metal Retina";
#elif defined(_WIN32)
inline constexpr const char* TIN_CASS_BACKEND_STR = "Win32 + Direct3D 11";
#else
inline constexpr const char* TIN_CASS_BACKEND_STR = "Headless C++20";
#endif

} // namespace tin
