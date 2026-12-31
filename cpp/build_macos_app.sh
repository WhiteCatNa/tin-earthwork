#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${TIN_BUILD_DIR:-$ROOT_DIR/cpp/build}"
APP_NAME="TIN土方工作站.app"
DIST_DIR="$ROOT_DIR/dist"
APP_DIR="$DIST_DIR/$APP_NAME"
STAGE_APP="$DIST_DIR/.${APP_NAME}.staging.$$"
CONTENTS_DIR="$STAGE_APP/Contents"

cleanup_stage() {
    if [[ -d "$STAGE_APP" ]]; then
        rm -rf "$STAGE_APP"
    fi
}
trap cleanup_stage EXIT

APP_VERSION="$(sed -n 's/.*TIN_CASS_VERSION_STR[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$ROOT_DIR/cpp/src/core/version.hpp" 2>/dev/null | head -n 1 || true)"
if [[ -z "$APP_VERSION" ]]; then
    APP_VERSION="11.0.0"
fi
JOBS="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"

echo "[1/4] Configuring and building Release desktop workstation & CLI (v${APP_VERSION}, -j${JOBS})..."
cmake -S "$ROOT_DIR/cpp" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$BUILD_DIR" "-j${JOBS}" --target tin_earthwork_cass tin_earthwork_cli

echo "[2/4] Staging macOS Application Bundle: $APP_DIR"
mkdir -p "$DIST_DIR"
rm -rf "$STAGE_APP"
mkdir -p "$CONTENTS_DIR/MacOS" "$CONTENTS_DIR/Resources"

cp "$BUILD_DIR/tin_earthwork_cass" "$CONTENTS_DIR/MacOS/tin_earthwork_cass"
cp "$BUILD_DIR/tin_earthwork_cli" "$CONTENTS_DIR/MacOS/tin_earthwork_cli"
chmod +x "$CONTENTS_DIR/MacOS/tin_earthwork_cass" "$CONTENTS_DIR/MacOS/tin_earthwork_cli"

if [[ -f "$ROOT_DIR/test_data_1000.xlsx" ]]; then
    cp "$ROOT_DIR/test_data_1000.xlsx" "$CONTENTS_DIR/Resources/test_data_1000.xlsx"
else
    echo "  [WARN] Optional demo dataset $ROOT_DIR/test_data_1000.xlsx not found; skipping."
fi

cat > "$CONTENTS_DIR/Info.plist" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>zh_CN</string>
    <key>CFBundleExecutable</key>
    <string>tin_earthwork_cass</string>
    <key>CFBundleIdentifier</key>
    <string>com.tin.earthwork.cass</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>TIN土方工作站</string>
    <key>CFBundleDisplayName</key>
    <string>TIN 土方自动算量工作站</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${APP_VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${APP_VERSION}</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSSupportsAutomaticGraphicsSwitching</key>
    <true/>
    <key>NSHumanReadableCopyright</key>
    <string>Copyright © 安徽铁建工程有限公司</string>
</dict>
</plist>
EOF

echo "[3/4] Checking plist validity, ad-hoc signing, and swapping bundle atomically..."
plutil -lint "$CONTENTS_DIR/Info.plist"
if command -v codesign >/dev/null 2>&1; then
    codesign --force --deep --sign - "$STAGE_APP"
fi
file "$CONTENTS_DIR/MacOS/tin_earthwork_cass"

rm -rf "$APP_DIR"
mv "$STAGE_APP" "$APP_DIR"

echo "[4/4] Done! Double-click or run: open \"$APP_DIR\""
