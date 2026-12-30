@echo off
setlocal
chcp 65001 >nul
title Discord Music Bot
cd /d "%~dp0"
if not exist .env copy /y .env.example .env >nul
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import discord, dotenv, davey, nacl, imageio_ffmpeg, PIL.Image" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" main.py
if errorlevel 1 goto failed
exit /b 0
:failed
pause
exit /b 1
