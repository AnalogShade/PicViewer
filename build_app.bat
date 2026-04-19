@echo off
:: Naviguer vers le dossier du script pour s'assurer d'être au bon endroit
cd /d "%~dp0"

echo ===========================================
echo       PicViewer - Build Automation
echo ===========================================
echo Nettoyage des anciens dossiers de build...
if exist build rd /s /q build
if exist dist rd /s /q dist

echo.
echo Lancement de PyInstaller...
pyinstaller --onefile --windowed --icon="assets/PicDJ.ico" --add-data "assets;assets" --collect-data tkinterdnd2 -n PicViewer_App pic_dj.py

echo.
echo ===========================================
echo Build termine ! Le fichier se trouve dans 'dist'.
echo ===========================================
pause
