@echo off
rem 启动“PDFModify 大文件加载对比测试”独立测试程序
setlocal
set SCRIPT_DIR=%~dp0
"%~dp0..\..\.venv\Scripts\python.exe" "%SCRIPT_DIR%stream_viewer.py" %*
if errorlevel 1 pause
