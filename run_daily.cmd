@echo off
rem Daily simulation run: fetch prices + news, paper-trade one step, write reports\brief-<date>.md
cd /d "%~dp0"
".venv\Scripts\python.exe" -m tradingbot daily >> "state\daily.log" 2>&1
