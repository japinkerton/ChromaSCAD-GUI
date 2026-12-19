#!/bin/zsh
# Rebuilds ChromaSCAD's icons from icons/chromascad.png, a 1024x1024 PNG.
# To change the icon, replace that PNG and run this script on a Mac:
#
#     zsh icons/make_icons.sh
#
# It writes ChromaSCAD.app/Contents/Resources/AppIcon.icns (the app's icon in
# Finder) and icons/window.png (the Dock icon while ChromaSCAD runs, and the
# window icon on Windows). Uses only sips and iconutil, which come with macOS.
# icons/chromascad.svg is the source the current PNG was drawn from.
set -e
cd "${0:A:h}"
src=chromascad.png
[[ "$(sips -g pixelWidth -g pixelHeight $src | awk '/pixel/ {print $2}' | sort -u)" == 1024 ]] ||
    { print "$src has to be 1024x1024 pixels" >&2; exit 1; }

set=$(mktemp -d)/AppIcon.iconset
mkdir -p $set
for size in 16 32 128 256 512; do
    sips -z $size $size $src --out $set/icon_${size}x${size}.png >/dev/null
    sips -z $((size * 2)) $((size * 2)) $src --out $set/icon_${size}x${size}@2x.png >/dev/null
done
mkdir -p ../ChromaSCAD.app/Contents/Resources
iconutil -c icns $set -o ../ChromaSCAD.app/Contents/Resources/AppIcon.icns
sips -z 512 512 $src --out window.png >/dev/null
rm -r ${set:h}
print "Icons rebuilt. If Finder still shows the old icon, run: touch ChromaSCAD.app"
