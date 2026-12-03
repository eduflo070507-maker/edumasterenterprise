# Matriz de trazabilidad con los PDF de EduMaster.ai

Fuentes: `Documentacion_EduMaster_AI_Enterprise.pdf` (especificación funcional y técnica) y `EduMaster_AI_Manual_Funcionamiento_Procedimientos_Enterprise.pdf` (manual operativo). El estado indica lo que sí se puede demostrar en esta entrega local, no una certificación productiva.

| Requisito de los documentos | Implementación de esta versión | Estado / límite |
|---|---|---|
| Inicio de sesión e identidad | JWT, cierre/revocación, expiración, límite de intentos, cambio de clave y reset administrativo | Implementado local. Sin IdP/SSO/MFA ni envío email |
| Ocho roles y RBAC | Ocho perfiles, permisos en tablas y dependencias de autorización en API | Implementado para alcance demo. Revisar pruebas de matriz antes de producción |
| ABAC / multiinstitución | Cada registro incluye organización; endpoints relevantes filtran por organization_id y propiedad | Parcial: una organización sembrada; falta aislamiento multi-tenant probado a escala y PostgreSQL RLS |
| Dashboard, KPIs, comparativos y filtros | KPI calculados desde agregados, vistas por rol, progreso y habilidades | Parcial: DEMO y algunos filtros/periodos aún no cubren toda la matriz de filtros institucionales |
| Estudiantes, docentes, cursos y catálogo | CRUD y listas de estudiantes, cursos, docentes, cohortes | Implementado en base local; operaciones avanzadas/carga masiva y versionado amplio pendientes |
| Unidades, lecciones y recursos | Módulos, lecciones, recursos; publicación y finalización idempotente | Implementado en local; almacenamiento de recursos es demo/URL o local |
| Rutas, prerrequisitos y asignación | Rutas, etapas, validación de prerrequisitos anteriores, publicación y asignación a estudiantes | Implementado en local para la secuencia básica; faltan reglas institucionales avanzadas, excepciones e historial de cambios completo |
| Ofertas, matrículas y seguimiento | Ofertas, cohortes, matrícula y progreso | Implementado en local; reglas académicas oficiales requieren validación del cliente |
| Asistencia | Registro, consulta y verificación de alcance de curso | Implementado en local |
| Evaluación y rúbricas | Banco de preguntas, intentos, entregas, calificación docente y feedback | Implementado en local; tipos de pregunta y rúbricas complejas requieren extensión |
| Tracking y eventos | Eventos con idempotencia, timestamp, esquema y actualización vía WS/SSE | Parcial: WS local disponible, sin broker persistente/garantía Outbox ni fanout escalable |
| Analítica y exportación | Progreso, habilidad, agregados regionales y exportación CSV/XLSX/PDF | Parcial: exportaciones implementadas; faltan todos los cortes institucionales, comparativos y filtros globales del alcance |
| Certificados, PDF, QR y verificación | Folio/código, PDF, verificación pública y anulación | Implementado en local; QR/verificación y políticas institucionales necesitan aprobación de plantilla/identidad |
| Comunidad y moderación | Posts, comentarios, 12 reportes DEMO, cola de moderación y acciones de ocultar/publicar | Implementado en local; no hay motor externo de moderación automática |
| Skill Mastery | Catálogo, evidencias y niveles basados en registros | Parcial: fuentes y rúbricas sintéticas; necesita rúbricas institucionales y cálculo validado |
| Recomendaciones con feedback | Reglas DEMO, explicación, aceptar/descartar/completar y feedback | Implementado como reglas, no inferencia avanzada productiva |
| IA Tutor | Endpoint local por reglas, preguntas sugeridas ampliadas, respuestas por pasos e historial de conversación por turno | Parcial: no es LLM; proveedor generativo no configurado |
| Dataset / DataOps | CSV versionado con nueve variables tabulares, secuencia de cinco eventos, etiqueta DEMO de recomendación, checks y checksum | Parcial: fuente sintética DEMO; falta ETL institucional y partición temporal + por estudiante/cohorte |
| Red neuronal multitarea | PyTorch: rama tabular + GRU temporal + fusión + cuatro cabezas (finalización, dominio de cinco niveles, riesgo y ranking) | Ejecutable como prueba DEMO; etiquetas sintéticas y split aleatorio, no válido para decisiones académicas reales |
| Ficha de modelo, aprobación y despliegue | Artefactos, scaler, model card; aprobación exige artefacto y ficha; despliegue local y rollback disponible | Parcial: falta modelo registry persistente/MLflow, shadow/canary y aprobación organizacional formal |
| Inferencia y monitoreo | Endpoint usa modelo entrenado, registra predicciones y estado | Parcial: falta drift robusto y métricas de resultado al llegar labels reales |
| Seguridad y privacidad | Hash de claves, JWT, permisos backend, auditoría encadenada, límites y validaciones de archivos | Parcial: TLS, MFA, secretos administrados, antivirus, retención/eliminación, DPA y evaluación legal son de despliegue |
| Archivos | Tipos y tamaño limitados, checksum, metadatos y acceso autorizado | Parcial: almacenamiento local, sin escaneo antimalware ni URLs firmadas |
| Auditoría | Bitácora SHA-256 encadenada y verificación | Implementado en local; no es inmutable sin repositorio WORM externo |
| Administración/configuración | Usuarios, roles, estado, configuración y preferencias | Parcial: falta gestión multi-tenant de catálogos y proveedores externos |
| Pruebas | Smoke tests API, validaciones de acceso, compilación de Python | Parcial: faltan suite integral E2E, carga, pruebas OWASP y staging institucional |
| CI/CD y operación | Workflow CI para backend/frontend (cuando el runner instala dependencias); health check y backup/restauración SQLite local validada en desarrollo | Parcial: falta infraestructura real, monitor/alerting y runbooks de producción |
| Despliegue y recuperación | configuración local, documentación, backup/restauración local | No producción: se requiere PostgreSQL, workers, broker, almacenamiento, backups externos, TLS y rollback operacional |

## Condiciones de aceptación para declarar producción

1. Usar datos institucionales autorizados y acordar definiciones de KPI y rúbricas.
2. Migrar a PostgreSQL, agregar migraciones y probar aislamiento real entre instituciones y roles.
3. Configurar proveedor de identidad/MFA, TLS, gestión de secretos, correo, almacenamiento privado y antimalware.
4. Incorporar outbox/broker y workers persistentes; demostrar recuperación/reconexión.
5. Construir dataset reproducible con split temporal y por estudiante/cohorte; validar baseline, sesgo, calibración y drift.
6. Aprobación de modelo por responsable; rollout gradual y rollback comprobado.
7. Pruebas unitarias, integración, contrato, E2E, seguridad y carga en staging.
8. Probar backup/restauración y aprobar política de privacidad/retención aplicable (incluida revisión legal local).


## Ajustes v2.1
- GeoProgressMap: mapa interactivo Leaflet/OpenStreetMap, puntos DEMO aproximados por ciudad y listado agregado conservado. Cumple visualización geográfica agregada; no se almacenan ni exponen ubicaciones exactas de estudiantes.
- IA Tutor: catálogo de 15 consultas sugeridas y reglas temáticas ampliadas; continúa sin proveedor LLM.
- Neural visualizer: activación ReLU visible y explicación de neurona activa/inactiva, entradas, proyección, capas ocultas, bloque temporal y salidas. La arquitectura GRU/Transformer y ranking se identifican como arquitectura objetivo; el entrenamiento actual aún es denso/tabular y sintético.


## Cambios v2.2.1

La comparación de versiones, el mapa, el tutor, la arquitectura GRU y los pasos para reconstruir el dataset se documentan en `MEJORAS-v2.2.1.md`. v2.1 se considera la entrega anterior; v2.2 fue una entrega posterior parcial que se completó/reforzó en esta revisión.
