@echo off
rem Copy an item in game first (hover it, Ctrl+C), then drag your build file onto this .bat
cd /d "%~dp0"
if "%~1"=="" (py gpx.py --build sample --item clipboard) else (py gpx.py --build "%~1" --item clipboard)
pause
