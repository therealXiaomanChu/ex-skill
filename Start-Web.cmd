@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
chcp 65001 >nul
py -3 -I -B -X utf8 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto with_py
python -I -B -X utf8 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto with_python
python3 -I -B -X utf8 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto with_python3
echo 请先安装 Python 3.10 或更高版本，勾选 Add Python to PATH 后重新启动。
if "%~1"=="" pause
exit /b 1

:with_py
py -3 -I -B -X utf8 "%~dp0launch_web.py" %*
goto finished
:with_python
python -I -B -X utf8 "%~dp0launch_web.py" %*
goto finished
:with_python3
python3 -I -B -X utf8 "%~dp0launch_web.py" %*
:finished
set "result=%errorlevel%"
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
