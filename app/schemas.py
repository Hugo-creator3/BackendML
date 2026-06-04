from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    pregunta: str = Field(..., min_length=3, max_length=1000)
    tenant_id: int | None = None


class ChatResponse(BaseModel):
    respuesta: str
    historial_id: int | None = None
    sql: str | None = None
