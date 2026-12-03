@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primero ejecuta INICIAR_BACKEND.bat para crear el entorno virtual.
  pause
  exit /b 1
)
echo Instalando PyTorch y dependencias de entrenamiento. Puede tardar varios minutos.
".venv\Scripts\python.exe" -m pip install -r requirements-ml.txt
if errorlevel 1 (
  echo ERROR: No se pudieron instalar las dependencias ML.
  pause
  exit /b 1
)
echo Instalacion ML completada.
pause
endlocal
