@echo off
setlocal
cd /d "%~dp0"

echo Iniciando EduMaster.ai en dos ventanas separadas...
start "EduMaster.ai - Backend" cmd /k call "%~dp0INICIAR_BACKEND.bat"
timeout /t 2 /nobreak >nul
start "EduMaster.ai - Frontend" cmd /k call "%~dp0INICIAR_FRONTEND.bat"
echo.
echo Espera a que ambas ventanas muestren que sus servicios estan activos.
echo Abre http://127.0.0.1:5173 en tu navegador.
endlocal
