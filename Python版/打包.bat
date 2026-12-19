@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"

for %%V in (3.14 3.13 3.12) do (
    py -%%V -I -B -X utf8 build.py --check-python >nul 2>&1
    if not errorlevel 1 (
        py -%%V -I -B -X utf8 build.py
        goto finish
    )
)
for %%V in (314 313 312) do (
    for %%P in ("%LocalAppData%\Programs\Python\Python%%V\python.exe" "%ProgramFiles%\Python%%V\python.exe") do (
        if exist "%%~P" (
            "%%~P" -I -B -X utf8 build.py --check-python >nul 2>&1
            if not errorlevel 1 (
                "%%~P" -I -B -X utf8 build.py
                goto finish
            )
        )
    )
)
python -I -B -X utf8 build.py --check-python >nul 2>&1
if errorlevel 1 (
    echo 未找到支持的 Python。请安装 Windows x64 标准版 Python 3.12、3.13 或 3.14。
    echo 安装时请保留 pip、Tcl/Tk 和 Python 启动器。
    set "RESULT=1"
    goto close
)
python -I -B -X utf8 build.py

:finish
set "RESULT=%errorlevel%"
:close
popd
pause
exit /b %RESULT%
