from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.llm_service import ERROR_MESSAGE, execute_sql, format_answer, generate_sql, validate_sql
from app.models import HistorialConsulta
from app.schemas import ChatRequest, ChatResponse
from app.security import get_current_admin


settings = get_settings()

app = FastAPI(title="BackendML Virtualia", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def save_history(
    db: Session,
    tenant_id: int,
    admin_id: int | None,
    pregunta: str,
    respuesta: str,
    estado: str,
    consulta_sql: str | None = None,
    error: str | None = None,
) -> HistorialConsulta:
    historial = HistorialConsulta(
        id_institucion=tenant_id,
        id_admin=admin_id,
        pregunta=pregunta,
        consulta_sql=consulta_sql,
        respuesta=respuesta,
        estado=estado,
        error=error,
    )
    db.add(historial)
    db.commit()
    db.refresh(historial)
    return historial


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/chat", response_model=ChatResponse)
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_admin),
) -> ChatResponse:
    token_tenant_id = int(admin["institucion"])
    admin_id = int(admin["id"]) if admin.get("id") is not None else None

    if payload.tenant_id is not None and int(payload.tenant_id) != token_tenant_id:
        raise HTTPException(status_code=403, detail="Tenant no autorizado")

    try:
        generated_sql = generate_sql(payload.pregunta)
        if generated_sql is None:
            historial = save_history(
                db,
                token_tenant_id,
                admin_id,
                payload.pregunta,
                ERROR_MESSAGE,
                "RECHAZADO",
                None,
                "Pregunta fuera del dominio permitido",
            )
            return ChatResponse(respuesta=ERROR_MESSAGE, historial_id=historial.id_historial)

        safe_sql = validate_sql(generated_sql)
        rows = execute_sql(db, safe_sql, token_tenant_id)
        answer = format_answer(payload.pregunta, rows)

        historial = save_history(
            db,
            token_tenant_id,
            admin_id,
            payload.pregunta,
            answer,
            "OK",
            safe_sql,
        )
        return ChatResponse(respuesta=answer, historial_id=historial.id_historial, sql=safe_sql)

    except Exception as exc:
        db.rollback()
        historial = save_history(
            db,
            token_tenant_id,
            admin_id,
            payload.pregunta,
            ERROR_MESSAGE,
            "ERROR",
            None,
            str(exc),
        )
        return ChatResponse(respuesta=ERROR_MESSAGE, historial_id=historial.id_historial)


@app.get("/api/chat/historial")
def historial(
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_admin),
) -> list[dict]:
    tenant_id = int(admin["institucion"])
    rows = (
        db.query(HistorialConsulta)
        .filter(HistorialConsulta.id_institucion == tenant_id)
        .order_by(HistorialConsulta.fecha_creacion.desc())
        .limit(20)
        .all()
    )

    return [
        {
            "id_historial": row.id_historial,
            "pregunta": row.pregunta,
            "respuesta": row.respuesta,
            "estado": row.estado,
            "fecha_creacion": row.fecha_creacion.isoformat(),
        }
        for row in rows
    ]
