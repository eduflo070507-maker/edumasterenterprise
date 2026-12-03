# Mejoras integradas — EduMaster.ai v2.2.1

## Relación entre las entregas
- **v2.1** es la versión anterior y se conserva como referencia para comparar componentes, estructura y comportamiento.
- **v2.2** es la entrega posterior. Llegó parcialmente desarrollada: quedaron pendientes de integración y coherencia varias mejoras del mapa, el tutor y la arquitectura neuronal. Según el contexto de trabajo proporcionado, esa entrega quedó incompleta por límites de tiempo y tokens de la IA.
- **v2.2.1** parte de v2.2 y completa/refuerza los puntos descritos abajo, sin eliminar los módulos existentes.

## Mapa geográfico
- Se conserva el mapa interactivo con zoom, desplazamiento, selección de puntos y enfoque por ciudad.
- Se utiliza la capa cartográfica CARTO Voyager basada en datos de OpenStreetMap, con calles, vías, ciudades y etiquetas, para una apariencia de mapa de navegación familiar. No es Google Maps ni requiere una clave de Google.
- Los puntos de alumnos son **sintéticos DEMO**, distribuidos alrededor del centro de la ciudad; no son domicilios ni ubicaciones reales.
- El listado/resumen por ciudad se mantiene debajo del mapa, como se solicitó.
- La documentación maestra (sección 2.3, página 4) pide mapas geográficos agregados. La política de la pantalla evita exponer coordenadas personales.

## IA Tutor
- Se amplió el conjunto de preguntas sugeridas y ahora incluye temas de rutas, competencias, ReLU, GRU, Transformer, Sigmoid, Softmax, entrenamiento, inferencia, loss, epochs, datasets, riesgo, Python, SQL, estadística y evaluación.
- Las respuestas se desarrollaron con explicaciones por pasos, ejemplos sencillos y aclaraciones sobre la relación entre la IA y las rutas de aprendizaje.
- El historial mantiene cada pregunta con su respuesta correspondiente, en lugar de reutilizar la última respuesta para todos los turnos.
- Se mantiene la transparencia: es un tutor local basado en reglas temáticas, **no un LLM generativo**. Para conversación abierta se necesita integrar un proveedor de IA y sus controles de privacidad.

## Red neuronal multitarea
Se ajustó el código de entrenamiento para acercarlo a la arquitectura descrita en la sección 9 del documento maestro y en el capítulo 9 del manual:

1. **Rama tabular:** procesa métricas agregadas de actividad, progreso, evaluaciones y evidencias.
2. **Rama temporal GRU:** procesa una secuencia de los cinco eventos más recientes, con tipo de evento, duración normalizada y antigüedad.
3. **Fusión compartida:** concatena las representaciones tabular y temporal y aplica capas densas, normalización y dropout.
4. **Cuatro cabezas independientes:**
   - Finalización: Sigmoid.
   - Dominio de competencias: Softmax de cinco niveles.
   - Riesgo de desconexión: Sigmoid.
   - Ranking/clasificación de recursos o acciones recomendadas: cuatro clases DEMO.

La arquitectura coincide con la propuesta del PDF: rama tabular + rama temporal, fusión y cabezas independientes. El PDF recomienda GRU como primera opción y contempla Transformer Encoder cuando exista volumen suficiente. Esta implementación usa GRU.

### Neuronas activas e inactivas
La visualización explica ReLU: `f(x) = max(0, x)`. Una neurona transmite un valor positivo cuando la suma ponderada más el sesgo es positiva; si el resultado es cero o negativo, su salida queda en cero. No significa que solo una neurona de toda la red pueda estar encendida: varias pueden activarse simultáneamente. Los ejemplos visuales son didácticos, no activaciones extraídas de un estudiante real.

### Relación con rutas de aprendizaje
La red neuronal **no es la ruta**. La ruta organiza objetivos, competencias, prerrequisitos, cursos y actividades. Los eventos y evidencias de aprendizaje alimentan el modelo. Sus salidas estiman finalización, dominio y riesgo, y la cabeza de ranking ayuda a ordenar recursos candidatos. El recomendador aplica prerrequisitos y disponibilidad para sugerir el siguiente paso; el docente conserva la decisión.

## Paso obligatorio al actualizar desde v2.1 o v2.2 anterior
La estructura del dataset cambió para incluir las secuencias de eventos y la etiqueta de ranking. Después de iniciar esta versión:

1. Entrar a **Dataset y modelos**.
2. Pulsar **Construir nueva versión** para generar las nuevas columnas de secuencia y la etiqueta DEMO de recomendación.
3. Entrenar el modelo con esa nueva versión.
4. Evaluar métricas y ficha del modelo antes de aprobar/desplegar.

No reutilizar un CSV anterior que no contenga `seq_1_...` a `seq_5_...` y `target_recommendation`.

## Límites y transparencia
- El dataset y las etiquetas son sintéticos DEMO. La clase de recomendación también se deriva de reglas de demostración; no representa una recomendación institucional validada.
- La división actual de datos es reproducible y sirve para pruebas de ingeniería; antes de uso institucional debe reemplazarse por particiones temporales y por estudiante/cohorte, con datos autorizados y representativos.
- No usar predicciones para sancionar, excluir ni asignar calificaciones oficiales. Se requiere revisión humana.
- El mapa necesita conexión a internet para cargar la cartografía.
