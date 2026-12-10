@echo off
rem ===========================================================================
rem  DSH-98 Bridge - Open Watcom v2 portable build entry
rem
rem  Scope: every environment change below lives only in this cmd.exe process
rem  (setlocal). No setx, no registry, no user/system PATH edits.
rem
rem  Layout: tools\watcom is the extracted Open Watcom v2 snapshot.
rem  Usage : build.bat            build client\main.c -> client\dsh98.exe
rem          build.bat selftest   compile+link+run a throwaway probe
rem          build.bat verify     build tools\verify_win98.exe (Step 3.1)
rem          build.bat clienttest build\dsh98_clienttest.exe (Step 3.2 harness)
rem          build.bat clean      remove build\ (keeps client\dsh98.exe)
rem ===========================================================================
setlocal EnableExtensions DisableDelayedExpansion

set "ROOT=%~dp0"
set "WATCOM=%ROOT%tools\watcom"
set "BUILD=%ROOT%build"

if not exist "%WATCOM%\binnt64\wcc386.exe" if not exist "%WATCOM%\binnt\wcc386.exe" (
    echo [build] ERROR: Open Watcom v2 not found under "%WATCOM%".
    exit /b 2
)

if exist "%WATCOM%\binnt64\wcc386.exe" (
    set "WATCOM_BIN=%WATCOM%\binnt64"
) else (
    set "WATCOM_BIN=%WATCOM%\binnt"
)

set "PATH=%WATCOM_BIN%;%WATCOM%\binnt;%PATH%"
set "INCLUDE=%WATCOM%\h;%WATCOM%\h\nt;%WATCOM%\h\win"
set "LIB=%WATCOM%\lib386;%WATCOM%\lib386\nt;%WATCOM%\lib386\win"

echo [build] WATCOM = %WATCOM%
echo [build] BIN    = %WATCOM_BIN%
echo [build] scope  = local environment only

if /I "%~1"=="clean" goto :clean
if /I "%~1"=="selftest" goto :selftest
if /I "%~1"=="verify" goto :verify
if /I "%~1"=="clienttest" goto :clienttest
if exist "%ROOT%client\main.c" goto :client

echo [build] client\main.c is not present yet; running toolchain self-test.
goto :selftest

rem ---------------------------------------------------------------------------
:selftest
if not exist "%BUILD%" mkdir "%BUILD%"
pushd "%BUILD%" >nul
> _envprobe.c echo #include ^<stdio.h^>
>>_envprobe.c echo int main(void) { printf("WATCOM-ENV-OK\n"); return 0; }
> _envprobe_gui.c echo #include ^<windows.h^>
>>_envprobe_gui.c echo int WINAPI WinMain(HINSTANCE a, HINSTANCE b, LPSTR c, int d) { (void)a; (void)b; (void)c; (void)d; return 0; }
echo [build] compiling 32-bit NT self-test probe ...
wcc386 -q -bt=nt -w4 -ox _envprobe.c -fo=_envprobe.obj
if errorlevel 1 goto :fail
wlink system nt option quiet name _envprobe.exe file _envprobe.obj
if errorlevel 1 goto :fail
_envprobe.exe > _envprobe.out
if errorlevel 1 goto :fail
set /p PROBE_OUT=<_envprobe.out
if not "%PROBE_OUT%"=="WATCOM-ENV-OK" goto :fail
echo [build] linking 32-bit NT GUI probe (Win98/XP client target) ...
wcc386 -q -bt=nt -w4 -ox _envprobe_gui.c -fo=_envprobe_gui.obj
if errorlevel 1 goto :fail
wlink system nt_win option quiet name _envprobe_gui.exe file _envprobe_gui.obj library user32.lib
if errorlevel 1 goto :fail
if not exist _envprobe_gui.exe goto :fail
del /q _envprobe.c _envprobe.obj _envprobe.out _envprobe.exe _envprobe_gui.c _envprobe_gui.obj _envprobe_gui.exe >nul 2>&1
popd >nul
echo [build] SELFTEST OK: wcc386 + wlink + 32-bit CRT + NT console + NT GUI all work.
exit /b 0

rem ---------------------------------------------------------------------------
:verify
if not exist "%BUILD%" mkdir "%BUILD%"
pushd "%BUILD%" >nul
echo [build] compiling tools\verify_win98.c (C89, GBK, Win98 target) ...
wcc386 -q -bt=nt -w4 -D_WIN32_WINDOWS=0x0410 "%ROOT%tools\verify_win98.c" -fo=verify_win98.obj
if errorlevel 1 goto :fail
echo [build] linking tools\verify_win98.exe with wsock32.lib ...
wlink system nt option quiet name ..\tools\verify_win98.exe file verify_win98.obj library wsock32.lib,user32.lib,kernel32.lib
if errorlevel 1 goto :fail
popd >nul
if not exist "%ROOT%tools\verify_win98.exe" goto :fail
echo [build] OK: %ROOT%tools\verify_win98.exe
exit /b 0

rem ---------------------------------------------------------------------------
:client
if not exist "%BUILD%" mkdir "%BUILD%"
if not exist "%ROOT%client" mkdir "%ROOT%client"
pushd "%BUILD%" >nul
echo [build] compiling client\main.c (C89, GBK, Win98 allocator target) ...
wcc386 -q -bt=nt -w4 -ox -D_WIN32_WINDOWS=0x0410 "%ROOT%client\main.c" -fo=main.obj
if errorlevel 1 goto :fail
if not exist "%ROOT%client\dsh98.rc" goto :client_link_nores
echo [build] compiling client\dsh98.rc ...
wrc -q -r -i=%WATCOM%\h\win -i=%WATCOM%\h\nt -fo=dsh98.res "%ROOT%client\dsh98.rc"
if errorlevel 1 goto :fail
echo [build] linking client\dsh98.exe (nt_win GUI) ...
wlink system nt_win option quiet resource dsh98.res name ..\client\dsh98.exe file main.obj library wsock32.lib,user32.lib,gdi32.lib,kernel32.lib,advapi32.lib,comctl32.lib,shell32.lib,comdlg32.lib
if errorlevel 1 goto :fail
popd >nul
if not exist "%ROOT%client\dsh98.exe" goto :fail
echo [build] OK: %ROOT%client\dsh98.exe
exit /b 0

:client_link_nores
echo [build] WARNING: client\dsh98.rc is missing; linking without icon/version resource
wlink system nt_win option quiet name ..\client\dsh98.exe file main.obj library wsock32.lib,user32.lib,gdi32.lib,kernel32.lib,advapi32.lib,comctl32.lib,shell32.lib,comdlg32.lib
if errorlevel 1 goto :fail
popd >nul
if not exist "%ROOT%client\dsh98.exe" goto :fail
echo [build] OK: %ROOT%client\dsh98.exe
exit /b 0

rem ---------------------------------------------------------------------------
:clienttest
if not exist "%BUILD%" mkdir "%BUILD%"
pushd "%BUILD%" >nul
echo [build] compiling client\main.c as console harness (-DDSH98_HEADLESS_TEST) ...
wcc386 -q -bt=nt -w4 -ox -D_WIN32_WINDOWS=0x0410 -DDSH98_HEADLESS_TEST "%ROOT%client\main.c" -fo=main_headless.obj
if errorlevel 1 goto :fail
echo [build] linking build\dsh98_clienttest.exe (nt console) ...
wlink system nt option quiet name dsh98_clienttest.exe file main_headless.obj library wsock32.lib,user32.lib,kernel32.lib,advapi32.lib
if errorlevel 1 goto :fail
popd >nul
if not exist "%BUILD%\dsh98_clienttest.exe" goto :fail
echo [build] OK: %BUILD%\dsh98_clienttest.exe
exit /b 0

rem ---------------------------------------------------------------------------
:clean
if exist "%BUILD%" rmdir /s /q "%BUILD%"
echo [build] cleaned %BUILD%
exit /b 0

rem ---------------------------------------------------------------------------
:fail
popd >nul 2>&1
echo [build] FAILED (errorlevel %errorlevel%)
exit /b 1
