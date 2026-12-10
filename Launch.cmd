@echo off
chcp 65001 >nul
rem =====================================================================
rem  SCAU Wayfinder - 无控制台窗口启动 Web 界面（系统托盘运行）
rem
rem  双击本文件即可：不会保留控制台窗口，右下角会出现托盘图标。
rem  右键托盘图标可选择「打开页面」或「退出服务」，双击图标可直接打开页面。
rem =====================================================================
setlocal

set "PORT=8848"
set "PROJ=%~dp0"

rem --- 查找 pythonw.exe（无控制台）：优先 PATH，其次 DSH 运行时 --------
set "PYW="
for /f "delims=" %%I in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%~fI"
if not defined PYW for /f "delims=" %%I in ('where python 2^>nul') do if not defined PYW (
  if exist "%%~dpIpythonw.exe" (set "PYW=%%~dpIpythonw.exe") else (set "PYW=%%~fI")
)
if not defined PYW for /d %%D in ("%USERPROFILE%\.dsh\dsh-runtimes\*") do if not defined PYW (
  if exist "%%~fD\dependencies\python\pythonw.exe" (set "PYW=%%~fD\dependencies\python\pythonw.exe") else if exist "%%~fD\dependencies\python\python.exe" (set "PYW=%%~fD\dependencies\python\python.exe")
)

if not defined PYW goto nopython
if not exist "%PROJ%wayfinder\main.py" goto noproject

rem --- 已经启动：只打开浏览器，不重复开服务 ----------------------------
netstat -ano | find "127.0.0.1:%PORT%" | find "LISTENING" >nul
if not errorlevel 1 (
  start "" "http://127.0.0.1:%PORT%/"
  exit /b 0
)

rem --- 以无控制台窗口方式启动系统托盘服务并立即关闭启动脚本 ------------
cd /d "%PROJ%"
start "" "%PYW%" -m wayfinder web --tray --port %PORT%
exit /b 0

:nopython
echo.
echo   [错误] 找不到 Python。
echo   请安装 Python 3.10+ 并加入 PATH，或把本文件里的 PYW 改成 pythonw.exe 的路径。
echo.
pause
exit /b 1

:noproject
echo.
echo   [错误] 找不到项目文件：
echo     %PROJ%wayfinder\main.py
echo   请把本文件放在仓库根目录（与 wayfinder\ 同级）。
echo.
pause
exit /b 1
