#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export CLANG_MODULE_CACHE_PATH="${TMPDIR:-/tmp}/media-intel-clang-cache"
mkdir -p .build/release
sdk_path="$(xcrun --sdk macosx --show-sdk-path)"
if [ -n "${MAC_UNIVERSAL:-}" ]; then
  swiftc -parse-as-library -O -sdk "$sdk_path" -target x86_64-apple-macosx13.0 Sources/MediaIntelCalendar/App.swift -o .build/release/calendar-x86_64
  swiftc -parse-as-library -O -sdk "$sdk_path" -target arm64-apple-macosx13.0 Sources/MediaIntelCalendar/App.swift -o .build/release/calendar-arm64
  lipo -create .build/release/calendar-x86_64 .build/release/calendar-arm64 -output .build/release/MediaIntelCalendar
else
  swiftc -parse-as-library -O -sdk "$sdk_path" Sources/MediaIntelCalendar/App.swift -o .build/release/MediaIntelCalendar
fi
app_dir='dist/Media Intel Calendar.app'
mkdir -p "$app_dir/Contents/MacOS"
cp .build/release/MediaIntelCalendar "$app_dir/Contents/MacOS/MediaIntelCalendar"
cat > "$app_dir/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>org.mediaintel.calendar</string>
<key>CFBundleExecutable</key><string>MediaIntelCalendar</string>
<key>CFBundleName</key><string>Media Intel Calendar</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleShortVersionString</key><string>1.0.0</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>LSUIElement</key><true/>
<key>NSCalendarsUsageDescription</key><string>Обновление отдельного календаря Media Intel и локальная проверка занятости. Личные встречи не передаются на сервер.</string>
<key>NSCalendarsFullAccessUsageDescription</key><string>Обновление отдельного календаря Media Intel и локальная проверка занятости. Личные встречи не передаются на сервер.</string>
</dict></plist>
PLIST
codesign --force --sign "${MAC_SIGN_IDENTITY:--}" "$app_dir"
if [ -n "${MAC_NOTARY_PROFILE:-}" ]; then
  ditto -c -k --keepParent "$app_dir" dist/notarize.zip
  xcrun notarytool submit dist/notarize.zip --keychain-profile "$MAC_NOTARY_PROFILE" --wait
  xcrun stapler staple "$app_dir"
  rm dist/notarize.zip
fi
ditto -c -k --keepParent "$app_dir" dist/MediaIntelCalendar.zip
