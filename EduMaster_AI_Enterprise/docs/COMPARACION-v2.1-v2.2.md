# Comparación de entregas — EduMaster.ai

## Orden correcto
- **2.1:** versión anterior, usada como referencia y punto de comparación.
- **2.2:** versión posterior. Incluyó avances del mapa, el tutor y el visualizador neuronal, pero la integración quedó parcial y algunos elementos no coincidían con la arquitectura de entrenamiento.
- **2.2.1:** revisión actual basada en 2.2, conservando lo existente y cerrando las brechas principales.

Según el contexto entregado para esta revisión, la 2.2 quedó incompleta por límites de tiempo y tokens de la IA. Esta nota explica el contexto de versiones; no significa que se haya verificado un registro interno del proceso de generación.

## Mejoras integradas en 2.2.1
| Área | Ajuste realizado |
|---|---|
| Mapa geográfico | Cartografía de calles CARTO Voyager, puntos DEMO por ciudad y listado de zonas conservado debajo |
| IA Tutor | Más preguntas temáticas, explicaciones por pasos, ejemplos y respuesta guardada por cada turno |
| Red neuronal | Entrenamiento real del proyecto actualizado a rama tabular + GRU temporal + fusión + cuatro cabezas |
| Activaciones | Explicación correcta de ReLU y ejemplos visuales distintos para progreso, brecha y riesgo |
| Rutas | Explicación explícita: la ruta estructura el aprendizaje; la red analiza evidencias y apoya al recomendador |
| Dataset | Nuevas columnas de cinco eventos y etiqueta DEMO de ranking; validación que impide entrenar con CSV antiguo |

## Diferencias técnicas importantes
- El PDF describe una arquitectura multitarea con cuatro salidas: finalización, dominio, riesgo y ranking de recursos/actividades. La versión anterior del entrenamiento solo tenía tres salidas densas y no tenía GRU. En 2.2.1 se actualizó `backend/ml/train.py` para implementar la rama GRU y la cuarta cabeza.
- El PDF no dice que la red neuronal sea la ruta de aprendizaje. La relación es indirecta: las rutas definen objetivos y competencias; las evidencias alimentan el modelo; sus salidas contribuyen a recomendaciones de siguientes pasos.
- La capa de mapa no es Google Maps oficial: utiliza CARTO Voyager/OpenStreetMap para una vista cartográfica de calles sin requerir API key de Google.
