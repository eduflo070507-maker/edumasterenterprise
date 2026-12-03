# Correcciones de arranque — EduMaster.ai v2.2.1

## Frontend en Windows con Control de aplicaciones

El frontend utiliza Vite 7 y Rollup 4. En algunos equipos Windows, una política de Control de aplicaciones bloquea el módulo nativo `rollup.win32-x64-msvc.node` antes de que Vite pueda iniciar.

Para evitar depender de ese binario nativo, `package.json` incluye el override:

```json
"overrides": {
  "rollup": "npm:@rollup/wasm-node@4.68.0"
}
```

`@rollup/wasm-node` es la compilación oficial de Rollup para Node.js que utiliza WebAssembly en lugar del módulo nativo. El iniciador `INICIAR_FRONTEND.bat` elimina una instalación previa incompatible solo durante la primera migración, instala de nuevo las dependencias, comprueba que el paquete `rollup` instalado corresponde a `@rollup/wasm-node` y después ejecuta Vite.

También se puede hacer desde la terminal integrada de VS Code:

```powershell
npm install
npm run dev
```

Al migrar desde una instalación anterior que ya contiene `node_modules`, se recomienda cerrar Vite y ejecutar una sola vez:

```powershell
Remove-Item -Recurse -Force node_modules -ErrorAction SilentlyContinue
Remove-Item -Force package-lock.json -ErrorAction SilentlyContinue
npm install
npm run dev
```

No es necesario desactivar Windows Defender ni modificar las políticas de Control de aplicaciones. La variante WebAssembly puede ser ligeramente más lenta que el binario nativo, pero evita cargar el archivo `.node` bloqueado.

## Backend

El backend FastAPI se ejecuta desde `backend`, porque el módulo ASGI está en `backend/app/main.py`. `INICIAR_BACKEND.bat` cambia automáticamente a esa carpeta, crea `backend/.venv`, instala `backend/requirements.txt` y ejecuta Uvicorn con el intérprete del entorno virtual.

La base de datos SQLite se guarda en `backend/data/edumaster.db` y se inicializa automáticamente al iniciar la API. No se necesita PostgreSQL para el uso local incluido en este ZIP.

## Inicio recomendado desde VS Code

Abre la carpeta raíz `EduMaster_AI_Enterprise` y crea dos terminales integradas:

- Terminal 1: ` .\INICIAR_BACKEND.bat `
- Terminal 2: ` .\INICIAR_FRONTEND.bat `

Cuando ambos servicios estén activos:

- Frontend: `http://127.0.0.1:5173`
- API: `http://127.0.0.1:8000`
- Documentación interactiva de API: `http://127.0.0.1:8000/docs`
- Salud de API: `http://127.0.0.1:8000/health`

La instalación inicial requiere conexión a Internet para descargar los paquetes de npm y Python. Luego, las dependencias quedan en `node_modules` y `backend/.venv` dentro de la carpeta del proyecto.

## Verificaciones ejecutadas al preparar esta revisión

- `python -m compileall -q backend/app backend/ml`: correcto.
- `python -m pytest -q backend/tests/test_acceptance.py`: 11 pruebas aprobadas.
- Revisión de rutas relativas de inicio del backend y frontend: correcta.

**Límite de verificación:** el entorno de preparación no pudo acceder al registro de npm, por lo que no fue posible descargar dependencias y ejecutar aquí `npm run build`. El iniciador ejecuta una comprobación posterior a la instalación en el equipo Windows antes de arrancar Vite.
