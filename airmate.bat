@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   airmate - 一键推到 GitHub Actions 打 APK
echo ============================================================
echo.
echo 当前目录: %cd%
echo.

REM ===== 从 pyproject.toml 读版本号 =====
for /f "tokens=2 delims== " %%v in ('findstr /b /c:"version" pyproject.toml') do set APP_VER=%%v
set APP_VER=%APP_VER:"=%
if "%APP_VER%"=="" set APP_VER=0.1.0
set BNUM=%date:~0,4%%date:~5,2%%date:~8,2%
echo 版本: %APP_VER%   /   build: %BNUM%
echo.

set PY=python
python --version >nul 2>&1
if errorlevel 1 if exist .venv\Scripts\python.exe set PY=.venv\Scripts\python.exe

echo [1/6] 检查 Git...
git --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 没装 Git: https://git-scm.com/download/win
    pause
    exit /b 1
)
echo   Git OK

echo [2/6] 检查关键文件...
if not exist pyproject.toml (
    echo   [ERROR] 缺 pyproject.toml
    pause
    exit /b 1
)
if not exist main.py (
    echo   [ERROR] 缺 main.py
    pause
    exit /b 1
)
if not exist .github\workflows\build-apk.yml (
    echo   [ERROR] 缺 .github\workflows\build-apk.yml
    pause
    exit /b 1
)
echo   文件齐全

echo [3/6] 语法自检...
%PY% -m py_compile main.py device.py i18n.py theme.py aqi.py
if errorlevel 1 (
    echo   [ERROR] 根目录 .py 语法不过
    pause
    exit /b 1
)
for %%f in (views\home.py views\m1.py views\history.py views\settings.py views\onboarding.py) do (
    %PY% -m py_compile %%f
    if errorlevel 1 (
        echo   [ERROR] %%f 语法不过
        pause
        exit /b 1
    )
)
echo   语法 OK

echo [4/6] 提交到本地仓库...
if not exist .git (
    git init
    git branch -M main
    echo   仓库已初始化
)
git add -A
git commit -m "airmate %APP_VER% build %BNUM%" >nul 2>&1
if errorlevel 1 (
    echo   没有新改动
) else (
    echo   已提交
)

echo [5/6] 推送到 GitHub...
git remote remove origin >nul 2>&1
git remote add origin https://github.com/user114514-debug/airmate.git
git push -f -u origin main

if errorlevel 1 (
    echo.
    echo [ERROR] 推送失败
    echo   1. 先在 https://github.com/new 建一个空仓库，名字就叫 airmate，
    echo      不要勾 README / .gitignore / license，一个字都不要加。
    echo   2. 第一次推送会弹 GitHub 登录窗口，按提示登。
    echo   3. 网络不通就挂梯子重试。
    echo.
    pause
    exit /b 1
)

echo [6/6] 推送成功，Actions 正在打包
echo.
echo   预计 8-10 分钟。打完之后：
echo   1. 打开 Actions 页面，点最新那条绿色的
echo   2. 页面底部 Artifacts 下载 airmate-apk
echo   3. 解压得到 app-release.apk，装到手机上
echo.
start https://github.com/user114514-debug/airmate/actions
pause >nul
