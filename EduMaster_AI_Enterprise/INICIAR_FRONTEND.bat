@echo off
setlocal EnableExtensions
cd /d "%~dp0"

 echo ======================================================
 echo   EduMaster.ai - Preparando interfaz (React + Vite)
 echo ======================================================

echo.
echo Comprobando Node.js y npm...
where node >nul 2>&1
if errorlevel 1 (
  echo ERROR: Node.js no esta instalado o no esta agregado al PATH.
  echo Instala Node.js 22 LTS o una version compatible (20.19+).
  pause
  exit /b 1
)
where npm >nul 2>&1
if errorlevel 1 (
  echo ERROR: npm no esta disponible. Reinstala Node.js incluyendo npm.
  pause
  exit /b 1
)

node -e "const v=process.versions.node.split('.').map(Number);process.exit((v[0]>22||(v[0]===22&&v[1]>=12)||(v[0]===20&&v[1]>=19))?0:1)"
if errorlevel 1 (
  echo ERROR: Vite 7 necesita Node 20.19+ o Node 22.12+.
  echo Tu version es:
  node -v
  pause
  exit /b 1
)

echo Node: & node -v
echo npm:  & npm -v

set "INSTALL_FRONTEND=0"
set "CLEAN_FRONTEND=0"

REM Primera ejecucion de esta version: elimina dependencias antiguas que
REM pueden contener el binario nativo de Rollup bloqueado por Windows.
if not exist ".edumaster-rollup-wasm-ready" (
  set "INSTALL_FRONTEND=1"
  set "CLEAN_FRONTEND=1"
)
if not exist "node_modules\vite\bin\vite.js" set "INSTALL_FRONTEND=1"
if not exist "node_modules\react\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\react-dom\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\lucide-react\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\recharts\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\leaflet\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\typescript\package.json" set "INSTALL_FRONTEND=1"
if not exist "node_modules\rollup\package.json" set "INSTALL_FRONTEND=1"

if exist "node_modules\rollup\package.json" (
  node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('node_modules/rollup/package.json','utf8'));process.exit(p.name==='@rollup/wasm-node'?0:1)"
  if errorlevel 1 (
    set "INSTALL_FRONTEND=1"
    set "CLEAN_FRONTEND=1"
  )
)

if "%CLEAN_FRONTEND%"=="1" (
  echo.
  echo Retirando dependencias anteriores para evitar el modulo nativo bloqueado...
  if exist "node_modules" rmdir /s /q "node_modules"
  if exist "package-lock.json" del /q "package-lock.json"
  if exist ".edumaster-rollup-wasm-ready" del /q ".edumaster-rollup-wasm-ready"
)

if "%INSTALL_FRONTEND%"=="1" (
  echo.
  echo Instalando dependencias compatibles con Windows...
  echo Rollup usara su version WebAssembly, sin el archivo .node bloqueado.
  echo Se necesita conexion a Internet para descargar los paquetes.
  call npm install
  if errorlevel 1 (
    echo.
    echo ERROR: No se pudieron instalar las dependencias del frontend.
    echo Comprueba Internet y vuelve a ejecutar este archivo.
    pause
    exit /b 1
  )
) else (
  echo Dependencias del frontend encontradas.
)

REM Verificacion real: el paquete instalado bajo el nombre rollup debe ser wasm-node.
node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('node_modules/rollup/package.json','utf8'));if(p.name!=='@rollup/wasm-node'){console.error('Se esperaba @rollup/wasm-node, se encontro '+p.name);process.exit(1)}"
if errorlevel 1 (
  echo.
  echo ERROR: Rollup WebAssembly no quedo instalado correctamente.
  echo Verifica que package.json conserve la seccion overrides y ejecuta de nuevo.
  pause
  exit /b 1
)

echo OK>".edumaster-rollup-wasm-ready"
echo.
echo Interfaz: http://127.0.0.1:5173
echo.
call npm run dev
if errorlevel 1 (
  echo.
  echo ERROR: Vite no pudo iniciar. Copia el mensaje anterior para diagnosticarlo.
  pause
)
endlocal
