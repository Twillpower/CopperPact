@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title CopperPact
echo CopperPact - localhost only. Keep this window open.
echo EDA operations require confirmation. Choose Codex in the UI to send a model request.
python -B -X utf8 -S -m copperpact.agent_server --eda --codex-calls 3
if errorlevel 1 pause
