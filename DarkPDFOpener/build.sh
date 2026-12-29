#!/bin/bash
# Build Dark PDF.app, install it to /Applications, and make it the default opener
# for PDFs, images and MP4/MOV videos.
#   DarkPDFOpener/build.sh              build + install + set default
#   DarkPDFOpener/build.sh --no-default build + install only
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(dirname "$here")"
app="/Applications/Dark PDF.app"
support="$HOME/Library/Application Support/DarkPDF"
build="$(mktemp -d)/Dark PDF.app"

mkdir -p "$build/Contents/MacOS" "$build/Contents/Resources"
swiftc -O "$here/main.swift" "$here/Media.swift" -o "$build/Contents/MacOS/DarkPDF"
cp "$here/Info.plist" "$build/Contents/Info.plist"
cp "$repo/vector_invert_pdf_for_preview.py" "$build/Contents/Resources/"
cp /System/Applications/Preview.app/Contents/Resources/AppIcon.icns "$build/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$build"

# Scanned pages: jbig2dec decodes JBIG2 scans, potrace turns them into vector outlines.
for tool in potrace jbig2dec; do
  command -v "$tool" >/dev/null || /opt/homebrew/bin/brew install "$tool"
done

# Converter environment, outside the app so rebuilds keep it.
if ! "$support/venv/bin/python" -c 'import pikepdf, PIL' 2>/dev/null; then
  mkdir -p "$support"
  python3 -m venv "$support/venv"
  "$support/venv/bin/pip" install -q -r "$repo/requirements.txt"
fi

rm -rf "$app"
mv "$build" "$app"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$app"
/System/Library/CoreServices/pbs -update  # Finder's right-click actions
echo "installed $app"
if [[ "${1:-}" != "--no-default" ]]; then
  "$app/Contents/MacOS/DarkPDF" --install
fi
