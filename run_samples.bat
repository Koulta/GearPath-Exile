@echo off
cd /d "%~dp0"
for %%f in (samples\item_*.txt) do py gpx.py --build sample --item %%f
pause
