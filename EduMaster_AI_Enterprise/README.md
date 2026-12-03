# EduMaster.ai Enterprise — versión 2.2.2

Plataforma educativa integrada para gestión académica, seguimiento del aprendizaje, analítica, recomendaciones y ciclo de modelos. Esta entrega conserva la interfaz del primer ZIP y la conecta con una API FastAPI persistente. Incluye una instalación local reproducible con datos sintéticos identificados como **DEMO**.

> **Alcance honesto:** la versión local implementa flujos verificables sobre SQLite y, de forma opcional, PyTorch. No debe presentarse como un despliegue productivo institucional: no se han conectado identidades corporativas, SMTP, un proveedor LLM, PostgreSQL administrado, broker/worker durable, almacenamiento cloud, MLflow remoto ni datos institucionales autorizados. Consulta `docs/requirements-traceability.md`.

## Correcciones heredadas de arranque


- El punto de entrada React usa la exportación nombrada `createRoot` de `react-dom/client`, evitando el error de importación predeterminada en el navegador.
- Se agregó `src/vite-env.d.ts` para declarar `import.meta.env.VITE_API_URL` y evitar errores de TypeScript durante `tsc -b`.
- Se corrigió el armado del payload del formulario de evaluaciones, que intentaba eliminar una propiedad no declarada por el tipo inferido.
- Se añadieron scripts de inicio para Windows que ejecutan Python/Uvicorn desde la carpeta correcta y evitan depender de la activación de PowerShell.
- Se fijó el host local y el puerto de Vite; también se documentaron los requisitos mínimos de Node compatibles con Vite 7.
- Se configuró el reemplazo oficial `@rollup/wasm-node` para evitar cargar el archivo nativo `rollup.win32-x64-msvc.node`, que puede ser bloqueado por Control de aplicaciones de Windows. El iniciador de frontend limpia una instalación antigua una sola vez, reinstala y valida la variante WebAssembly antes de arrancar.


## Ajustes de la versión 2.2.2

- **Mapa geográfico:** se corrigió el tamaño real del contenedor Leaflet (el elemento raíz también recibe la clase `leaflet-container`), se usa cartografía de calles estilo Voyager por defecto, y se mantiene un mapa esquemático de respaldo con ciudades y marcadores si los servidores de teselas no están disponibles. Los puntos son agregados por ciudad; no representan domicilios ni coordenadas individuales.
- **Red neuronal:** arquitectura multitarea real en PyTorch con rama tabular, rama temporal GRU, fusión compartida y cuatro salidas entrenables (finalización, dominio, riesgo y recomendación). El módulo incluye entrenamiento, validación/prueba, métricas, artefactos, ficha técnica, aprobación, despliegue, rollback e inferencia para un estudiante seleccionado. La animación de topología es explicativa; la inferencia utiliza los pesos guardados del modelo desplegado.
- **Módulos de datos y gobierno:** Analítica educativa, Mapa geográfico, Red neuronal, Dataset y modelos, Actividad, Administración, Seguridad y auditoría, y Preferencias y privacidad tienen vistas específicas, estados vacíos y consultas parciales para que un endpoint sin permiso no oculte el resto del módulo.
- **Cursos y contenidos:** se puede abrir la estructura, crear módulos y lecciones, adjuntar recursos HTTPS, marcar lecciones como completadas en el perfil estudiante, publicar módulos y editar la ficha del curso según permisos.
- **Comunidad:** se muestran publicaciones, comentarios, reportes y acciones de moderación según el rol.

Para ver el mapa callejero y las etiquetas cartográficas se necesita conexión a Internet, porque los mosaicos se sirven desde OpenStreetMap/CARTO. Sin conexión se muestra el respaldo local. La cartografía externa no es Google Maps; se usa una alternativa basada en OpenStreetMap con estilo visual similar.

## 1. Requisitos

- Node.js 20.19 o superior (o 22.12+) y npm.
- Python 3.10 o superior (probado con Python 3.13 en entorno local).
- Para entrenar la red: CPU compatible y dependencias de `backend/requirements-ml.txt`. El entrenamiento requiere instalar `backend/requirements-ml.txt` en el mismo entorno virtual del backend; el resto de la API puede iniciar sin PyTorch, pero no permite entrenar ni inferir hasta instalarlo.

## 2. Inicio rápido (dos terminales)

### Inicio sencillo en Windows

1. Descomprime todo el ZIP en una carpeta normal (por ejemplo, `C:\EduMaster_AI_Enterprise`). No ejecutes los archivos directamente dentro del ZIP.
2. Instala Python 3.10+ y Node.js 22 LTS (o Node 20.19+). Cierra y vuelve a abrir CMD después de instalarlos.
3. Haz doble clic en `INICIAR_EDUMASTER.bat`. Se abrirán dos ventanas: una para la API y otra para la interfaz. Déjalas abiertas.
4. Abre `http://127.0.0.1:5173`.

También puedes abrir la carpeta en Visual Studio Code, crear dos terminales integradas y ejecutar ` .\INICIAR_BACKEND.bat ` en la primera y ` .\INICIAR_FRONTEND.bat ` en la segunda. Estos scripts crean el entorno virtual de Python, instalan las dependencias necesarias y ejecutan los servicios. El iniciador de frontend prepara el reemplazo WebAssembly de Rollup para no depender del módulo nativo bloqueado.

### Inicio manual — backend

En CMD o PowerShell:

```powershell
cd EduMaster_AI_Enterprise\backend
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

El comando `uvicorn app.main:app` debe ejecutarse desde la carpeta `backend`, porque `app` es un paquete ubicado dentro de ella. No es necesario activar `.venv`.

La base SQLite se crea automáticamente en `backend/data/edumaster.db` y recibe los datos DEMO al primer inicio. La documentación Swagger está en `http://127.0.0.1:8000/docs`; estado y recuentos en `http://127.0.0.1:8000/health`.

### Inicio manual — frontend

Abre otra terminal en la carpeta principal del proyecto:

```powershell
cd EduMaster_AI_Enterprise
# Primera instalación: limpiar node_modules y package-lock.json si vienes de la versión anterior
npm install
npm run dev
```

El `package.json` sustituye Rollup nativo por `@rollup/wasm-node`, la compilación oficial WebAssembly para Node.js. Si ya tenías dependencias instaladas antes de esta versión, cierra Vite y deja que `INICIAR_FRONTEND.bat` haga la limpieza y reinstalación inicial. No desactives Control de aplicaciones ni Windows Defender.

Abrir `http://127.0.0.1:5173`. El frontend apunta por defecto a `http://127.0.0.1:8000/api/v1`. Para otro servidor, crear `.env.local` a partir de `.env.example` y configurar `VITE_API_URL`.

## 3. Cuentas DEMO

Contraseña inicial para las ocho cuentas de rol: **`Demo2026!`**.

| Perfil | Correo |
|---|---|
| Superadministrador | `superadmin@edumaster.demo` |
| Administrador institucional | `admin@edumaster.demo` |
| Director / coordinador | `coordinacion@edumaster.demo` |
| Docente / instructor | `docente@edumaster.demo` |
| Estudiante | `estudiante@edumaster.demo` |
| Analista de datos | `analista@edumaster.demo` |
| ML Engineer | `ml@edumaster.demo` |
| Auditor | `auditor@edumaster.demo` |

Hay además once cuentas DEMO adicionales de estudiante ligadas a registros académicos. En el entorno local, las contraseñas nuevas temporales deben cambiarse al primer ingreso. El botón para solicitar recuperación informa que el administrador debe validar identidad; no se envía correo porque no hay SMTP configurado.


### Flujo de redes neuronales (local)

1. Inicia backend y frontend e ingresa como `admin@edumaster.demo` o `ml@edumaster.demo` (clave DEMO `Demo2026!`).
2. En **Dataset y modelos**, pulsa **Construir nueva versión**. El dataset se deriva de eventos y evidencias académicas y sus etiquetas actuales están marcadas como sintéticas DEMO.
3. En **Red neuronal**, pulsa **Entrenar modelo**. La API crea una ejecución en segundo plano; el módulo actualiza automáticamente el estado y muestra épocas, pérdida y métricas.
4. En **Registro de modelos**, el administrador aprueba el candidato y luego lo despliega. Un candidato sin pesos y ficha técnica no puede aprobarse.
5. En **Inferencia con el modelo desplegado**, selecciona un estudiante y pulsa **Ejecutar predicción real**. El backend carga el archivo de pesos PyTorch y su normalizador asociado, procesa las variables y devuelve las cuatro salidas calculadas por la red.

El entrenamiento requiere al menos 8 estudiantes con registros para separar entrenamiento, validación y prueba. Los artefactos `.pt`, normalizador `.npz` y ficha `.json` se guardan en `backend/data/models`. Mantén esa carpeta junto con la base de datos; en un despliegue Render con disco efímero los artefactos pueden perderse al reiniciar o redeplegar. Las métricas de los datos DEMO sirven para verificar el pipeline, no para afirmar precisión educativa institucional.

## 4. Áreas implementadas

- Identidad: login JWT, cierre de sesión y revocación del token, expiración, límite de intentos, cambio y restablecimiento administrativo de contraseñas temporales, ocho roles y comprobación de permisos en API.
- Operación académica: estudiantes, docentes, cohortes, cursos, ofertas, matrículas, módulos, lecciones, recursos, rutas, etapas y asignaciones.
- Seguimiento: completado idempotente de lecciones, progreso derivado, asistencia, eventos de aprendizaje y notificaciones.
- Evaluación: bancos de preguntas, fechas, intentos, respuestas, entregas, validación de archivos y calificación docente; una nota oficial no se confunde con predicción IA.
- Competencias: catálogo y evidencias; niveles estimados basados en registros de demostración.
- Certificación: emisión controlada, folio y código de verificación, descarga PDF, verificación pública y anulación.
- Comunidad: publicaciones, comentarios, reportes y moderación.
- Recomendación: reglas explicables DEMO, aceptación/descarte/completado y feedback.
- Tutor: orientación temática local basada en reglas; indica que no es LLM.
- Analítica: KPIs, progreso, habilidades, agregación geográfica no individual y exportación CSV/XLSX/PDF.
- DataOps/ML: dataset CSV versionado, checksum, características y objetivos sintéticos; modelo multitarea PyTorch (finalización, dominio 5 clases y riesgo de abandono), baseline, validación, ficha técnica, aprobación, despliegue local e inferencia cuando existe artefacto entrenado.
- Gobierno: auditoría encadenada SHA-256, verificación de cadena, configuración institucional, backup y restauración SQLite local, y WebSocket de eventos.

## 5. Datos de ejemplo incluidos

Los registros son ficticios y están etiquetados como DEMO. En una base nueva se crean, entre otros:

| Área | Registros sembrados |
|---|---:|
| Usuarios | 19 (8 perfiles base + 11 estudiantes) |
| Estudiantes / docentes / cohortes | 60 / 12 / 12 |
| Cursos / módulos / lecciones / recursos | 20 / 60 / 180 / 180 |
| Ofertas / matrículas | 180 / 180 |
| Rutas / etapas / asignaciones de ruta | 12 / 72 / 135 |
| Lecciones completadas / asistencia | 40 / 120 |
| Evaluaciones / preguntas / intentos | 16 / 80 / 90 |
| Competencias / relaciones curso-competencia / evidencias | 20 / 60 / 120 |
| Eventos de aprendizaje | 2,400 |
| Recomendaciones / feedback | 24 / 16 |
| Certificados | 15 |
| Publicaciones / comentarios / reportes de comunidad | 16 / 15 / 12 |
| Notificaciones / preferencias / consentimientos | 16 / 19 / 19 |
| Datasets / ejecuciones / versiones de modelo / predicciones | 12 / 12 / 12 (placeholders) / 24 |
| Auditoría | 18

Los marcadores de modelo presembrados son solo registros históricos de muestra y no contienen pesos entrenados. La API no permite aprobarlos o desplegarlos: primero hay que ejecutar un entrenamiento que genere artefactos y ficha técnica.

## 6. Entrenamiento PyTorch (opcional)

En CMD/PowerShell, desde la carpeta `backend`:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
```

Desde el navegador, ingresa como `ml@edumaster.demo` o administrador, abre **Dataset y modelos**, construye una versión de dataset y solicita entrenamiento. El trabajo actualiza estado y métricas. Luego, con el rol autorizado, revisa ficha, aprueba y despliega el modelo local. El panel de red neuronal no simula un entrenamiento: el botón solicita el trabajo al backend.

**Advertencia científica:** los datos y etiquetas son sintéticos. Las métricas prueban que el pipeline y el código corren, pero no son precisión válida en población real ni deben respaldar decisiones sobre estudiantes. Para institución se necesita split temporal y por estudiante/cohorte, etiquetas operacionales aprobadas, baseline, evaluación segmentada, calibración, revisión de sesgo y aprobación humana.

## 7. Pruebas y construcción

```bash
# Backend (desde raíz)
python -m compileall -q backend/app backend/ml

# Frontend
npm run typecheck
npm run build
```

La restauración local está disponible en `POST /api/v1/system/restore` (multipart, campo `backup_file`) y valida integridad/esquema antes de reemplazar; solo está habilitada en desarrollo. En producción se requiere ventana de mantenimiento y runbook de infraestructura.

Pruebas de API (opcional):

```bash
pip install -r backend/requirements-test.txt
cd backend
pytest -q
```

## 7.1 Solución de errores frecuentes en Windows

- **`ModuleNotFoundError: No module named app`**: inicia el backend desde `backend` o ejecuta `INICIAR_BACKEND.bat` desde la raíz.
- **`uvicorn no se reconoce`**: usa `.venv\Scripts\python.exe -m uvicorn ...`; no dependas de activar el entorno.
- **`Failed to resolve import` / `vite no se reconoce`**: entra en la raíz del proyecto y ejecuta `npm install`; confirma que existe `node_modules\vite`.
- **`npm install` devuelve `EAI_AGAIN`, `ENOTFOUND` o `ETIMEDOUT`**: es un fallo de conexión al registro de npm, no de un archivo fuente. Comprueba Internet/proxy y vuelve a ejecutar `npm install`.
- **El puerto 8000 o 5173 está ocupado**: cierra la instancia anterior antes de iniciar otra. Vite usa `strictPort` y avisa si el 5173 ya está en uso.
- **No se abre el navegador**: cuando ambas ventanas indiquen que están ejecutándose, abre manualmente `http://127.0.0.1:5173`.

## 8. Configuración

Variables en `.env.example`:

- `VITE_API_URL`: URL raíz `/api/v1` de la API.
- `EDUMASTER_JWT_SECRET`: secreto JWT largo y aleatorio. **Obligatorio en producción**; el backend aborta si se configura `EDUMASTER_ENV=production` y el secreto es el valor demo o demasiado corto.
- `EDUMASTER_TOKEN_MINUTES`: vigencia de token.
- `EDUMASTER_CORS_ORIGINS`: orígenes permitidos.
- `EDUMASTER_DB_PATH`: ubicación SQLite para desarrollo local.
- `MLFLOW_TRACKING_URI`: opcional; tracking MLflow solo si el operador instala y configura el servicio.

## 9. Estructura

```text
EduMaster_AI_Enterprise/
├── src/                       # React + TypeScript + vistas y cliente API
├── backend/
│   ├── app/                   # FastAPI, auth, permisos y dominio
│   ├── ml/                    # red multitarea PyTorch y entrenamiento
│   ├── tests/                 # pruebas de aceptación API
│   └── data/                  # SQLite, datasets y artefactos locales (generados)
├── docs/requirements-traceability.md
├── infra/                     # ejemplos de despliegue/configuración
├── .env.example
└── package.json
```

## 10. Antes de producción

Migrar persistencia a PostgreSQL con migraciones revisadas; configurar proveedor de identidad o robustecer sesiones y MFA; TLS, secretos y CORS reales; almacenamiento privado de archivos con análisis antimalware; envío de correo para reset; colas persistentes para ETL y entrenamiento; broker realtime con autorización por usuario/tenant; LLM con política de datos y guardrails; MLflow registry persistente; backups externos y pruebas de restauración; observabilidad, CI/CD, pruebas E2E, carga, privacidad y asesoría legal sobre Ley 29733. Consulte la matriz de trazabilidad para el estado requisito por requisito.


## Versión 2.1 — mapa, tutor y red neuronal
El mapa geográfico utiliza Leaflet + OpenStreetMap. Requiere internet en el navegador para cargar el mapa base. Los puntos son datos sintéticos aproximados por ciudad; no representan domicilios ni geolocalización real. El resumen de regiones se conserva debajo del mapa.

El IA Tutor ofrece más preguntas sugeridas y respuestas temáticas locales; no es un LLM generativo. El visualizador neuronal explica activación ReLU y la arquitectura multitarea objetivo descrita en los PDF. Las activaciones mostradas son didácticas; el entrenamiento PyTorch actual usa datos DEMO y su rama densa. Consulta `docs/MAPA-TUTOR-RED-NEURONAL-v2.1.md` para el detalle y las limitaciones.


## Mejoras de la versión 2.2.1

- Mapa geográfico interactivo con cartografía de calles CARTO Voyager, puntos DEMO por ciudad y listado conservado debajo.
- IA Tutor con preguntas sugeridas ampliadas, respuestas temáticas más explicativas e historial de conversación por turno. Sigue siendo un tutor local basado en reglas, no un LLM.
- Entrenamiento multitarea PyTorch con rama tabular, rama temporal GRU de cinco eventos, fusión compartida y cuatro cabezas: finalización, dominio, riesgo y ranking de recomendación.
- La arquitectura y sus límites están descritos en `docs/MEJORAS-v2.2.1.md`.

**Importante al actualizar:** construye una nueva versión del dataset antes de entrenar. Los CSV de versiones anteriores no contienen las nuevas columnas de secuencia ni `target_recommendation`. Todos los objetivos siguen siendo DEMO sintéticos y no están validados para decisiones educativas reales.

### Verificación de la versión 2.2.2
Se ejecutaron 11 pruebas de aceptación del backend y una comprobación de API con SQLite temporal sobre los módulos principales. También se validó la sintaxis TSX y el parseo CSS. La compilación de Vite debe completarse en el equipo local después de descargar las dependencias con `npm install` (requiere Internet); ejecutar `npm run build` para esa validación final.


## Entrenamiento de modelos (PyTorch)

La creación de datasets usa NumPy/Pandas incluidos en `backend/requirements.txt`. Para entrenar la red multitarea instala PyTorch ejecutando `backend\INSTALAR_ML.bat` después de iniciar el backend una primera vez. Crea un dataset con al menos 12 estudiantes y luego pulsa Entrenar modelo.

En Render, el entrenamiento requiere `pip install -r requirements.txt && pip install -r requirements-ml.txt` como Build Command. PyTorch puede superar los recursos del plan gratuito; para entrenamientos en nube se recomienda un worker con memoria suficiente y almacenamiento persistente. SQLite y los artefactos locales no son almacenamiento persistente en Render Free.

## Publicación en GitHub, Vercel y Render

- Sube el contenido de esta carpeta raíz a GitHub; `.gitignore` excluye `.env`, bases de datos, datasets y artefactos entrenados.
- Vercel: Root Directory vacío si importas este repositorio desde la raíz; Build Command `npm run build`; Output Directory `dist`; variable `VITE_API_URL=https://TU-API.onrender.com/api/v1`.
- Render: usa `render.yaml` o crea el Web Service con Root Directory `backend`, Build Command `pip install -r requirements.txt`, Start Command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`; configura `EDUMASTER_CORS_ORIGINS` con el dominio Vercel y `EDUMASTER_JWT_SECRET` privado.
- Para conservar datos en producción, migra SQLite a PostgreSQL y guarda archivos/modelos en almacenamiento persistente antes de usar datos reales.
