# Backend EduMaster.ai Enterprise

API FastAPI v2 con persistencia SQLite local y datos sintéticos DEMO.

```bash
cd backend
python -m venv .venv
.venv\\Scripts\\Activate.ps1  # Windows PowerShell
# source .venv/bin/activate       # macOS/Linux
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Documentación: `http://127.0.0.1:8000/docs`; estado: `/health`.

La base se crea en `backend/data/edumaster.db` salvo que `EDUMASTER_DB_PATH` especifique otra ruta. Las tablas se inicializan y las filas DEMO se insertan únicamente cuando la organización todavía no existe. Eliminar esa base reinicia el entorno desde cero.

Instalar `requirements-ml.txt` para el pipeline PyTorch y `requirements-test.txt` para pruebas. No instalar MLflow salvo que se utilice una instancia externa configurada.

La API local implementa auth JWT, RBAC, procesos académicos, tracking, evaluaciones, certificados, recomendaciones, eventos, analítica, dataset, entrenamiento/inferencia PyTorch y auditoría. La persistencia SQLite es para desarrollo/validación local; no sustituye PostgreSQL y controles de alta disponibilidad en producción.
