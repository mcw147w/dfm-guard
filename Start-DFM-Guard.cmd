@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "scripts\screen_demo\client.py" goto incomplete
if exist "runtime\python.exe" (
    "runtime\python.exe" -B -X utf8 scripts\screen_demo\client.py
    goto done
)
if exist "WORKBENCH.json" goto incomplete
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -X utf8 scripts\screen_demo\client.py
    goto done
)
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" (
    "%VIRTUAL_ENV%\Scripts\python.exe" -B -X utf8 scripts\screen_demo\client.py
    goto done
)
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3 -B -X utf8 scripts\screen_demo\client.py
    goto done
)
where python.exe >nul 2>&1
if errorlevel 1 goto missing
python -B -X utf8 scripts\screen_demo\client.py
:done
set "status=%errorlevel%"
popd
if not "%status%"=="0" pause
exit /b %status%
:missing
echo Python 3.10 or newer is required. See README.md.
goto failed
:incomplete
echo Extract the whole ZIP to a new folder before starting.
:failed
popd
pause
exit /b 1
