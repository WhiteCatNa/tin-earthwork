#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT_DIR/cpp/build"
APP_NAME="TIN土方工作站.app"
APP_DIR="$ROOT_DIR/dist/$APP_NAME"
CONTENTS_DIR="$APP_DIR/Contents"

echo "[1/4] Configuring and building Release desktop workstation & CLI..."
cmake -S "$ROOT_DIR/cpp" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$BUILD_DIR" -j8 --target tin_earthwork_cass tin_earthwork_cli

echo "[2/4] Assembling macOS Application Bundle: $APP_DIR"
rm -rf "$APP_DIR"
mkdir -p "$CONTENTS_DIR/MacOS" "$CONTENTS_DIR/Resources"

cp "$BUILD_DIR/tin_earthwork_cass" "$CONTENTS_DIR/MacOS/tin_earthwork_cass"
cp "$BUILD_DIR/tin_earthwork_cli" "$CONTENTS_DIR/MacOS/tin_earthwork_cli"
chmod +x "$CONTENTS_DIR/MacOS/tin_earthwork_cass" "$CONTENTS_DIR/MacOS/tin_earthwork_cli"

cp "$ROOT_DIR/test_data_1000.xlsx" "$CONTENTS_DIR/Resources/test_data_1000.xlsx"

cat > "$CONTENTS_DIR/Info.plist" << 'EOF'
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
    <string>11.0.0</string>
    <key>CFBundleVersion</key>
    <string>11.0.0</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
EOF

echo "[3/4] Checking plist validity and binary architecture..."
plutil -lint "$CONTENTS_DIR/Info.plist"
file "$CONTENTS_DIR/MacOS/tin_earthwork_cass"

echo "[4/4] Done! Double-click or run: open \"$APP_DIR\""
