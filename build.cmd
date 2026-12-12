@echo off
REM ============================================================
REM Build script for packaging app.py into a single-file win32
REM GUI executable (no console window).
REM Output: build\win32\book_process_x86.exe
REM UPX compression using local UPX binary.
REM Optimized for size <15MB by:
REM   1. Using pypdf instead of pymupdf (pure Python, no DLLs)
REM   2. Excluding numpy (not used, ~20MB)
REM   3. Excluding unused PIL plugins (~10MB)
REM   4. Excluding unused reportlab modules (~5MB)
REM   5. Excluding AI/ML frameworks (onnxruntime ~52MB, networkx ~15MB)
REM   6. Excluding Minecraft JRE DLLs from PATH
REM   7. Excluding PIL C extensions (_webp, _avif, _imagingcms)
REM ============================================================

setlocal enabledelayedexpansion

REM Go to project root (where this script now lives)
cd /d "%~dp0"

REM Output directory for the executable
set DIST_DIR=build\win32

REM UPX path (local copy)
set UPX_EXE=build\upx\upx-5.3.1-win32\upx.exe

echo.
echo ========================================
echo  Building book_process GUI executable
echo  Output: build\win32\book_process_x86.exe
echo  Optimized for size <15MB
echo ========================================
echo.

REM Clean only PyInstaller artifacts, NOT the entire build/ folder (contains UPX)
echo [1/7] Cleaning previous PyInstaller build artifacts...
if exist "build\app" (
    rmdir /s /q "build\app"
)
REM Do NOT delete build\win32 wholesale: if book_process_x86.exe is still
REM running, rmdir fails and the script crashes. Remove only the old
REM executable, and abort with a clear message if it is locked.
if exist "%DIST_DIR%\book_process_x86.exe" (
    del /q "%DIST_DIR%\book_process_x86.exe" 2>nul
    if exist "%DIST_DIR%\book_process_x86.exe" (
        echo.
        echo [ERROR] Cannot delete %DIST_DIR%\book_process_x86.exe.
        echo         The executable appears to be running.
        echo         Please close book_process_x86.exe and run build.cmd again.
        echo.
        pause
        exit /b 1
    )
)
if exist "dist" (
    rmdir /s /q "dist"
)

REM Clean PyInstaller cache
if exist "%LOCALAPPDATA%\pyinstaller" (
    rmdir /s /q "%LOCALAPPDATA%\pyinstaller" 2>nul
)

REM Create output directories
mkdir "%DIST_DIR%" 2>nul
echo.

echo [2/7] Using pre-generated spec file (aggressive optimization)...
echo.

echo [3/7] Packaging with PyInstaller (using spec file)...
echo.

REM Build using the spec file (which has all exclusions configured)
REM Log full output to build\pyinstaller.log so failures can be diagnosed.
py.exe -m PyInstaller --noconfirm --clean app.spec > "build\pyinstaller.log" 2>&1
set PYI_RC=!errorlevel!
if !PYI_RC! neq 0 (
    echo.
    echo [ERROR] Build failed with code !PYI_RC!.
    echo         Full log saved to: build\pyinstaller.log
    echo         Last lines of the log:
    echo         ----------------------------------------
    powershell -NoProfile -Command "Get-Content 'build\pyinstaller.log' -Tail 20" 2>nul
    echo         ----------------------------------------
    pause
    exit /b !PYI_RC!
)

echo.
echo [4/7] UPX compression (best/lzma, with --force for GUARD_CF)...

if exist "!UPX_EXE!" (
    echo Found UPX at: !UPX_EXE!
    echo Running UPX with best compression...
    set UPX_RC=0
    call :upx_compress
    if !UPX_RC! equ 0 (
        echo UPX compression successful.
    ) else (
        echo UPX compression failed, skipping...
    )
) else (
    echo UPX not found at !UPX_EXE!, skipping compression.
)

echo.
echo [5/7] Copying book_process_x86.exe to build\win32\...
if exist "dist\book_process_x86.exe" (
    copy /y "dist\book_process_x86.exe" "%DIST_DIR%\book_process_x86.exe" >nul
    echo Copied dist\book_process_x86.exe to %DIST_DIR%\book_process_x86.exe
) else (
    echo [ERROR] dist\book_process_x86.exe not found.
)

echo.
echo [6/7] Verifying build output...
if exist "%DIST_DIR%\book_process_x86.exe" (
    for %%F in ("%DIST_DIR%\book_process_x86.exe") do set FILESIZE=%%~zF
    echo Size: !FILESIZE! bytes
    set /a FSIZE_MB=FILESIZE/1048576
    echo Output: %DIST_DIR%\book_process_x86.exe
    echo Size: !FILESIZE! bytes = !FSIZE_MB! MB
    if !FSIZE_MB! lss 15 (
        echo [SUCCESS] Size is under 15MB target.
    ) else (
        echo [WARNING] Size exceeds 15MB target. Consider additional exclusions.
    )
) else (
    echo [ERROR] book_process_x86.exe not found in %DIST_DIR%\.
)

REM Clean up dist/ directory since we use build/win32/ instead
echo.
echo [7/7] Cleaning up temporary dist/ folder...
if exist "dist" (
    rmdir /s /q "dist"
    echo Removed: dist\
) else (
    echo Skipped ^(not found^).
)

echo.
echo ========================================
echo  Build complete.
echo ========================================
echo.
echo To run the application, double-click:
echo   build\win32\book_process_x86.exe
echo.
echo To clean up temporary files, run:
echo   clear_temp.cmd
echo.
pause
exit /b 0

:upx_compress
"!UPX_EXE!" --best --lzma --force "dist\book_process_x86.exe" 2>nul
set UPX_RC=!errorlevel!
exit /b !UPX_RC!
