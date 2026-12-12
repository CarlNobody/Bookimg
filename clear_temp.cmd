@echo off
REM ============================================================
REM  clear_temp.cmd - Wrapper for clear_temp.py
REM  This script delegates to Python for reliable file operations
REM  (handles spaces in paths correctly).
REM ============================================================
python "%~dp0utils\clear_temp.py"
pause
