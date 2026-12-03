@echo off
setlocal
cd /d "%~dp0backend"

echo ======================================================
echo   EduMaster.ai - Preparando API (FastAPI + SQLite)
echo ======================================================

where py >nul 2>&1
if errorlevel 1 (
  where python >nul 2>&1
  if errorlevel 1 (
    echo ERROR: No se encontro Python ni el lanzador py.
    echo Instala Python 3.10 o superior y vuelve a ejecutar este archivo.
    pause
    exit /b 1
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo Creando entorno virtual...
  where py >nul 2>&1
  if not errorlevel 1 (
    py -3 -m venv .venv
    if errorlevel 1 python -m venv .venv
  ) else (
    python -m venv .venv
  )
  if errorlevel 1 (
    echo ERROR: No se pudo crear el entorno virtual.
    pause
    exit /b 1
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo ERROR: No se encontro .venv\Scripts\python.exe.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 (
  echo ERROR: El proyecto requiere Python 3.10 o superior.
  echo Instala Python 3.11 o 3.12, elimina backend\.venv y vuelve a iniciar.
  pause
  exit /b 1
)

if not exist ".venv\.edumaster-deps-ready" (
  echo Instalando dependencias del backend. Se necesita conexion a Internet...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo ERROR: Fallo la instalacion de dependencias.
    echo Revisa tu conexion y ejecuta de nuevo INICIAR_BACKEND.bat.
    pause
    exit /b 1
  )
  echo OK>".venv\.edumaster-deps-ready"
) else (
  echo Dependencias del backend ya instaladas.
)

echo.
echo API:       http://127.0.0.1:8000
echo Swagger:   http://127.0.0.1:8000/docs
echo Salud:     http://127.0.0.1:8000/health
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
if errorlevel 1 (
  echo.
  echo ERROR: La API se detuvo. Copia el mensaje anterior para diagnosticarlo.
  pause
)
endlocal
