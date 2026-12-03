# Arquitectura funcional y modelo de dominio (resumen)

## Componentes

- `src/`: SPA React + TypeScript. El frontend consume la API mediante `src/api.ts`; no guarda datos académicos persistentes como fuente de verdad.
- `backend/app/`: API FastAPI, validación de dominio, autenticación, autorización y repositorio SQLite local.
- `backend/ml/`: transformación del dataset y red neuronal multitarea PyTorch.
- `backend/data/`: archivos locales generados para desarrollo (base, CSV de dataset, pesos, escaladores y fichas). Esta carpeta debe mantenerse fuera del ZIP de código y fuera del repositorio.

## Relaciones centrales

```mermaid
erDiagram
  ORGANIZATION ||--o{ USER : contains
  ORGANIZATION ||--o{ COURSE : owns
  ORGANIZATION ||--o{ STUDENT : registers
  ORGANIZATION ||--o{ COHORT : groups
  USER ||--o| STUDENT : profile
  USER ||--o| INSTRUCTOR : profile
  COURSE ||--o{ COURSE_MODULE : contains
  COURSE_MODULE ||--o{ LESSON : contains
  LESSON ||--o{ COURSE_RESOURCE : provides
  COURSE ||--o{ COURSE_OFFERING : offers
  COHORT ||--o{ COURSE_OFFERING : schedules
  INSTRUCTOR ||--o{ COURSE_OFFERING : teaches
  STUDENT ||--o{ ENROLLMENT : has
  COURSE_OFFERING ||--o{ ENROLLMENT : enrolls
  LEARNING_PATH ||--o{ PATH_STEP : sequences
  STUDENT ||--o{ PATH_ASSIGNMENT : receives
  ASSESSMENT ||--o{ ASSESSMENT_QUESTION : asks
  ASSESSMENT ||--o{ ASSESSMENT_ATTEMPT : records
  STUDENT ||--o{ ASSESSMENT_ATTEMPT : submits
  STUDENT ||--o{ SKILL_EVIDENCE : demonstrates
  SKILL ||--o{ SKILL_EVIDENCE : measures
  STUDENT ||--o{ LEARNING_EVENT : generates
  STUDENT ||--o{ RECOMMENDATION : receives
  RECOMMENDATION ||--o{ RECOMMENDATION_FEEDBACK : collects
  STUDENT ||--o{ CERTIFICATE : earns
  COURSE ||--o{ CERTIFICATE : certifies
```

## Reglas de dominio importantes

1. La identidad se valida en backend. Todo registro pertenece a una organización y se filtra por rol, institución y propiedad cuando corresponde.
2. Los contenidos solo se muestran al estudiante cuando el curso está publicado y el estudiante está matriculado.
3. La finalización de una lección es idempotente. Repetir la acción no duplica evidencia; el porcentaje se recalcula sobre lecciones publicadas.
4. Un evento de telemetría enviado desde cliente no modifica por sí mismo una nota ni un porcentaje oficial. Los procesos autorizados actualizan el progreso.
5. La nota oficial depende de rúbrica/clave y revisión docente. La predicción del modelo permanece separada.
6. Un certificado requiere finalización; `force_demo` es una excepción explícita solo para pruebas.
7. Solo un artefacto PyTorch entrenado con ficha técnica puede aprobarse y desplegarse localmente. Los modelos de ejemplo sin pesos no se pueden promover.
8. Las etiquetas sintéticas DEMO sirven para pruebas de ingeniería, nunca para decisiones sobre estudiantes.
