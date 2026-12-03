# EduMaster.ai Enterprise — cambios 2.2.2

## Mapa geográfico
- Se corrige el elemento de mapa raíz de Leaflet: el propio `geo-map-canvas` recibe `.leaflet-container`, dimensiones absolutas y capas ordenadas por z-index. También se añaden los estilos CSS que faltaban para los marcadores numerados y sus ventanas emergentes.
- Estilo cartográfico CARTO Voyager por defecto, selector de estilos Calles / Exploración / Claro y puntos agregados por ciudad.
- Se conserva la lista inferior con filtro y ordenación, panel de ciudad seleccionada, métricas y aviso de privacidad.
- Si no hay acceso a los servidores de teselas, queda visible una cartografía esquemática local del Perú con las ciudades principales. Para ver cartografía real de calles se requiere Internet.

## Red neuronal
- Vista multitarea: variables tabulares + secuencia temporal GRU -> fusión -> cuatro cabezas: finalización, dominio, riesgo de desconexión y ranking de recomendación.
- Seleccionar una salida ilumina la ruta seleccionada, muestra su propósito y atenúa las otras cabezas. Animación atrás solo cuando existe una ejecución realmente `running`.
- Aclaración funcional: la selección es un modo de inspección visual; el modelo multitarea calcula sus salidas dentro de la misma red, no se deshabilitan sus pesos físicamente. Los puntajes de ejemplo son ilustrativos DEMO.

## Módulos y datos
- Las consultas de cada módulo se ejecutan de forma independiente/parcial; un endpoint que responda 403 o no esté disponible produce una advertencia y no borra los demás paneles.
- Analítica educativa: progreso por curso, evidencias por competencia, métricas agregadas y exportaciones CSV/XLSX/PDF.
- Dataset y modelos: esquema de variables, versiones, calidad/checksum, descarga y ejecuciones registradas.
- Actividad: eventos y notificaciones individuales, lectura simple y marcar todo como leído.
- Administración: usuarios, roles, estado de cuenta, configuración y matriz RBAC; auditoría en solo lectura.
- Seguridad y auditoría: bitácora, verificación de hash, readiness y límites antes de producción.
- Preferencias y privacidad: canales de notificación y registro/retirada de consentimiento de demostración.
- Comunidad: publicaciones, comentarios, reportes y moderación con permisos.

## Cursos y contenidos
- Búsqueda de cursos, tarjetas con información de ficha, docente, nivel y duración.
- Carga de módulos y lecciones desde el backend; crear módulo, crear lección con tipo y duración, adjuntar recurso HTTPS.
- Publicar módulo después de agregar al menos una lección; el backend valida que haya módulo y lección publicada antes de publicar el curso.
- El estudiante puede acceder a contenido publicado y marcar las lecciones como completadas; el progreso se registra en SQLite.

## Compatibilidad y verificación
- Se mantiene `@rollup/wasm-node` como sustitución del módulo nativo de Rollup para equipos Windows donde Control de aplicaciones bloquea `.node`.
- Se alineó la versión de API a 2.2.2.
- Comprobación local prevista: `python -m compileall -q backend/app backend/ml` y `python -m pytest backend/tests/test_acceptance.py -q`.
- La compilación completa de Vite requiere `npm install` con acceso a Internet y ejecutar `npm run build` en Windows; el entorno de empaquetado no completó la descarga de dependencias, por lo que no se declara esa compilación como verificada aquí.

## Verificación realizada para este paquete
- `python -m compileall -q backend/app backend/ml`: correcto.
- `python -m pytest backend/tests/test_acceptance.py -q`: 11 pruebas aprobadas (2 avisos deprecados de FastAPI, sin fallos).
- Prueba de API con una base SQLite temporal: 22 solicitudes exitosas (login + 21 consultas), incluidos dashboard, analítica, geografía, estado ML, datasets, modelos, ejecuciones, monitoreo, actividad, notificaciones, administración, auditoría, métricas/readiness, preferencias, consentimiento, cursos y contenido del curso.
- Transpilación sintáctica TSX con TypeScript global: correcta.
- Parseo CSS con PostCSS: correcto.
- `package.json`: JSON válido; versión 2.2.2 y override Rollup WebAssembly presentes.
- No se pudo completar `npm install` en el entorno de edición por falta de acceso al registro de paquetes. Por honestidad, no se declara verificado aquí `tsc -b` ni `vite build`. En Windows, el iniciador instala dependencias y luego inicia Vite; después de la instalación se recomienda ejecutar `npm run build` para validar el bundle en el equipo final.
