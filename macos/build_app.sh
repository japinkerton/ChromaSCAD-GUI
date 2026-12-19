#!/bin/zsh
# Builds a ChromaSCAD.app that carries its own copy of ChromaSCAD, so it can be
# moved anywhere: Applications, the Dock, another Mac. It still uses the Python
# installed on the Mac (3.10 or newer, with Tk).
#
#     zsh macos/build_app.sh                 # makes dist/ChromaSCAD.app
#     zsh macos/build_app.sh /Applications   # makes /Applications/ChromaSCAD.app
#
# The copy is a snapshot: after updating ChromaSCAD, run this again. Settings
# that should outlast a rebuild go in the per-user config.json (see README).
set -e
repo="${0:A:h:h}"
dest="${1:-$repo/dist}"
app="${dest:A}/ChromaSCAD.app"
id=io.github.japinkerton.chromascad

if [[ -e "$app" ]]; then
    # Replace only a ChromaSCAD app, never anything else that happens to be there.
    [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null)" == $id ]] ||
        { print -u2 "$app exists and isn't a ChromaSCAD app; not replacing it."; exit 1; }
    rm -rf "$app"
fi
mkdir -p "${app:h}"
cp -R "$repo/ChromaSCAD.app" "$app"

code="$app/Contents/Resources/app"
mkdir -p "$code/icons" "$code/examples"
cp "$repo"/chromascad*.py "$repo/config.json" "$repo/README.md" "$repo/LICENSE" "$code/"
cp "$repo/icons/window.png" "$code/icons/"
cp "$repo/examples/demo.scad" "$repo/examples/demo.json" "$code/examples/"
{
    print "Built $(date '+%Y-%m-%d %H:%M') from $repo"
    git -C "$repo" log -1 --format='Commit %h (%cs) %s' 2>/dev/null || true
    [[ -z "$(git -C "$repo" status --porcelain -- '*.py' 2>/dev/null)" ]] || print "Plus uncommitted changes"
} > "$code/BUILD.txt"
touch "$app"  # so Finder picks up the icon
print "Built $app"
