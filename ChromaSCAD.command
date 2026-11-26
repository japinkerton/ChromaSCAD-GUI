#!/bin/zsh
# Double-click to open the ChromaSCAD GUI.
cd "$(dirname "$0")" && exec python3 chromascad_gui.py "$@"
