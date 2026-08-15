@echo off
:: Se positionner automatiquement dans le dossier du projet
cd /d "%~dp0"

echo ====================================================
echo        Lancement de PicDJ (Mode Developpement)
echo ====================================================
echo.
echo Execution directe avec Python.
echo Les dernieres modifications sont chargees sans recompiler.
echo.

python pic_dj.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ====================================================
    echo [ATTENTION] L'application s'est arretee avec une erreur.
    echo Consultez le fichier de log : logs\picdj.log
    echo ====================================================
    echo.
    pause
)
