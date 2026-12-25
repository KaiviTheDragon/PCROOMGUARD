@echo off
cd /d "%~dp0..\.."
python -m PyInstaller --noconfirm --clean resources\packaging\PCROOMGUARD_Admin.spec
exit /b %errorlevel%
