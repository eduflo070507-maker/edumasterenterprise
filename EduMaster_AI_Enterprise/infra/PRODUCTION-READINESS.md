# Lista de preparación para producción

Esta entrega arranca localmente con SQLite y datos sintéticos. No desplegar con estas credenciales ni presentar predicciones DEMO como válidas para estudiantes reales.

## Infraestructura y persistencia

- Provisionar PostgreSQL administrado, TLS, backups automáticos y restauraciones probadas.
- Definir migraciones versionadas y migrar el esquema SQLite; no copiar el fichero SQLite a producción.
- Configurar almacenamiento privado de objetos para entregas, recursos, certificados y artefactos; añadir antivirus, URLs firmadas y política de retención.
- Incorporar Redis/broker y workers persistentes para ETL, notificaciones y entrenamiento; implementar outbox y recuperación por cursor.
- Desplegar API y frontend separados, health checks, límites de recursos, logs centralizados, métricas, trazas y alertas.

## Identidad y seguridad

- Configurar IdP/SSO/MFA institucional, recuperación por correo y rotación de secretos.
- Revisar RBAC/ABAC con casos positivos y negativos por institución, grupo, curso y propiedad.
- Aplicar HTTPS, CORS de producción, protección CSRF donde corresponda, rate limits, cabeceras seguras y análisis OWASP.
- Revisar consentimiento, base legal, acceso, exportación, eliminación y retención con el responsable de privacidad y asesoría local.
- Externalizar auditoría a almacenamiento inmutable/WORM y monitorizar fallos de autorización.

## Datos, analítica e IA

- Sustituir los registros DEMO por fuentes institucionales autorizadas, trazables y minimizadas.
- Aprobar glosario, reglas de negocio, definición de KPIs, competencias, rúbricas y ventanas temporales.
- Construir dataset versionado y reproducible; separar train/validation/test temporalmente y por estudiante/cohorte.
- Evaluar baseline, calibración, sesgo y métricas segmentadas; documentar límites y escenarios no soportados.
- Configurar MLflow/registry persistente, aprobación por responsable, staging/shadow, despliegue gradual y rollback.
- Conectar un proveedor LLM solo después de aprobar protección de datos, límites, guardrails y revisión humana.

## Aceptación operativa

- Ejecutar pruebas unitarias, integración, contrato, E2E por rol, seguridad, carga y accesibilidad en staging.
- Restaurar backups en un ambiente aislado y medir RPO/RTO.
- Aprobar UAT, runbooks, respuesta a incidentes, continuidad y responsables de soporte.
- No habilitar decisiones automáticas de calificación, sanción o exclusión de estudiantes.
