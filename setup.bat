@echo off
setlocal enabledelayedexpansion

echo ==========================================
echo    Meeting Scribe - Windows Quick Setup
echo ==========================================

:: 1. Ensure uv is installed
where uv >nul 2>nul
if %errorlevel% neq 0 (
    echo [1/4] Installing uv...
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
) else (
    echo [1/4] uv detected.
)

:: 2. Sync Python environment
echo [2/4] Syncing Python dependencies...
uv sync

:: 3. Build native Windows WASAPI audio tap using built-in .NET csc.exe
echo [3/4] Building native Windows WASAPI audio tap...
if not exist "audio\bin" mkdir "audio\bin"
set "CSC_PATH="
if exist "%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" (
    set "CSC_PATH=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
) else if exist "%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe" (
    set "CSC_PATH=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
)

if defined CSC_PATH (
    "%CSC_PATH%" /nologo /optimize+ /out:"audio\bin\windows_audio_tap.exe" "audio\windows_audio_tap.cs"
    if !errorlevel! equ 0 (
        echo       Native Windows WASAPI system audio capture ready.
    ) else (
        echo       Warning: Failed to compile windows_audio_tap.cs. Falling back to sounddevice loopback.
    )
) else (
    echo       Warning: csc.exe not found. Using sounddevice loopback devices.
)

:: 4. Check Ollama
where ollama >nul 2>nul
if %errorlevel% equ 0 (
    echo [4/4] Ollama detected.
) else (
    echo [4/4] Warning: Ollama not found. Install from https://ollama.com/ and run: ollama pull llama3.2
)

echo.
echo Setup complete!
echo   * Launch app:  uv run main.py
echo   * Run tests:   uv run pytest
