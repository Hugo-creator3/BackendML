# BackendML - Virtualia

Backend FastAPI para el chatbot analitico de VIRTUALID.

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

Antes de iniciar, configura `DATABASE_URL`, `JWT_SECRET` y `GOOGLE_API_KEY`.

El servicio valida el JWT del administrador, extrae `institution` como tenant y solo ejecuta consultas `SELECT` con filtro `id_institucion = :tenant_id`.
