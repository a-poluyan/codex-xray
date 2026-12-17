#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
root="$HOME/Library/Application Support/Codex Xray"
contents="$root/Codex Xray.app/Contents"
mkdir -p "$contents/MacOS" "$contents/Resources"
/usr/bin/swiftc -O -target arm64-apple-macosx14.0 -module-cache-path "$root/SwiftCache" main.swift -o "$contents/MacOS/CodexXray"
/usr/bin/install -m 600 proxy.py "$contents/Resources/proxy.py"
/usr/bin/plutil -create xml1 "$contents/Info.plist"
for pair in CFBundleExecutable:CodexXray CFBundleIdentifier:local.codex-xray.menu CFBundleName:"Codex Xray" CFBundlePackageType:APPL CFBundleVersion:1 LSMinimumSystemVersion:14.0; do
    /usr/bin/plutil -insert "${pair%%:*}" -string "${pair#*:}" "$contents/Info.plist"
done
/usr/bin/plutil -insert LSUIElement -bool true "$contents/Info.plist"
/usr/bin/plutil -insert LSMultipleInstancesProhibited -bool true "$contents/Info.plist"
/usr/bin/codesign --force --sign - "$root/Codex Xray.app"
/usr/bin/codesign --verify --strict "$root/Codex Xray.app"
