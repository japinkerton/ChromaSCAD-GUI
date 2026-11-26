@echo off
rem Double-click to open the ChromaSCAD GUI (no console window).
where pyw >nul 2>nul && (start "" pyw -3 "%~dp0chromascad_gui.py" %*) || (start "" pythonw "%~dp0chromascad_gui.py" %*)
