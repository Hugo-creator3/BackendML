import json
import re
import unicodedata
from ast import literal_eval
from decimal import Decimal
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings


ERROR_MESSAGE = "Lo siento, no tengo acceso a esa informacion o no puedo realizar esa accion"

ALLOWED_TABLES = {
    "usuarios",
    "asistencias",
    "geolocalizacion_config",
    "configuracion_empresa",
}

FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy|call|execute)\b",
    re.IGNORECASE,
)


def _normalize_question(question: str) -> str:
    normalized = unicodedata.normalize("NFD", question.lower())
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")


def rule_based_sql(question: str) -> str | None:
    normalized = _normalize_question(question)

    if "retras" in normalized and any(word in normalized for word in ["mayor", "mas", "top", "ranking"]):
        return """
SELECT
  u.id_usuario,
  u.nombre || ' ' || u.apellidos AS usuario,
  u.email,
  COUNT(a.id_asistencia) AS total_retrasos,
  COALESCE(SUM(a.minutos_retraso), 0) AS minutos_retraso_total
FROM usuarios u
JOIN asistencias a
  ON a.id_usuario = u.id_usuario
  AND a.id_institucion = :tenant_id
WHERE u.id_institucion = :tenant_id
  AND a.estado = 'RETRASO'
GROUP BY u.id_usuario, u.nombre, u.apellidos, u.email
ORDER BY total_retrasos DESC, minutos_retraso_total DESC, usuario ASC
LIMIT 10
"""

    if "retras" in normalized and any(word in normalized for word in ["total", "cuantos", "cantidad"]):
        return """
SELECT
  COUNT(*) AS total_retrasos,
  COALESCE(SUM(minutos_retraso), 0) AS minutos_retraso_total
FROM asistencias
WHERE id_institucion = :tenant_id
  AND estado = 'RETRASO'
"""

    if any(word in normalized for word in ["aceptad", "puntual", "asistencia"]) and any(
        word in normalized for word in ["mayor", "mas", "top", "ranking"]
    ):
        return """
SELECT
  u.id_usuario,
  u.nombre || ' ' || u.apellidos AS usuario,
  u.email,
  COUNT(a.id_asistencia) AS asistencias_aceptadas
FROM usuarios u
JOIN asistencias a
  ON a.id_usuario = u.id_usuario
  AND a.id_institucion = :tenant_id
WHERE u.id_institucion = :tenant_id
  AND a.estado = 'ACEPTADO'
GROUP BY u.id_usuario, u.nombre, u.apellidos, u.email
ORDER BY asistencias_aceptadas DESC, usuario ASC
LIMIT 10
"""

    if any(word in normalized for word in ["aceptad", "puntual"]) and any(
        word in normalized for word in ["total", "cuantos", "cantidad"]
    ):
        return """
SELECT
  COUNT(*) AS asistencias_aceptadas
FROM asistencias
WHERE id_institucion = :tenant_id
  AND estado = 'ACEPTADO'
"""

    if "usuario" in normalized and any(word in normalized for word in ["total", "cuantos", "cantidad"]):
        return """
SELECT
  COUNT(*) AS usuarios_activos
FROM usuarios
WHERE id_institucion = :tenant_id
  AND activo = true
"""

    if any(word in normalized for word in ["ubicacion", "geolocalizacion", "radio", "latitud", "longitud"]):
        return """
SELECT
  latitud,
  longitud,
  radio_metros,
  bloqueo_intentos,
  bloqueo_horario,
  fecha_actualizacion
FROM geolocalizacion_config
WHERE id_institucion = :tenant_id
LIMIT 1
"""

    if any(word in normalized for word in ["horario", "tolerancia", "checkin", "configuracion"]):
        return """
SELECT
  hora_entrada,
  hora_salida,
  tolerancia_minutos,
  max_usuarios,
  checkin_habilitado,
  fecha_actualizacion
FROM configuracion_empresa
WHERE id_institucion = :tenant_id
LIMIT 1
"""

    return None


def _llm() -> ChatGoogleGenerativeAI:
    settings = get_settings()
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key,
        temperature=0,
    )


def _extract_json(content: str) -> dict[str, Any]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()

    json_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if json_match:
        cleaned = json_match.group(0)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = literal_eval(cleaned)
        if isinstance(parsed, dict):
            return parsed
        raise


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text_value = item.get("text")
                if isinstance(text_value, str):
                    parts.append(text_value)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts).strip()

    return str(content)


def _normalize_sql(sql: str) -> str:
    normalized = sql.strip().rstrip(";")
    if not re.search(r"\blimit\s+\d+\b", normalized, flags=re.IGNORECASE):
        normalized = f"{normalized}\nLIMIT 50"
    return normalized


def _mentioned_tables(sql: str) -> set[str]:
    return {
        match.group(2)
        for match in re.finditer(
            r"\b(from|join)\s+([a-zA-Z_][a-zA-Z0-9_]*)\b",
            sql,
            flags=re.IGNORECASE,
        )
    }


def validate_sql(sql: str) -> str:
    normalized = _normalize_sql(sql)
    lowered = normalized.lower()

    if not lowered.startswith("select") and not lowered.startswith("with"):
        raise ValueError("Solo se permiten consultas SELECT")
    if ";" in normalized:
        raise ValueError("No se permiten multiples sentencias")
    if FORBIDDEN_SQL.search(normalized):
        raise ValueError("La consulta contiene una operacion no permitida")

    tables = _mentioned_tables(normalized)
    if not tables or not tables.issubset(ALLOWED_TABLES):
        raise ValueError("La consulta usa tablas fuera del dominio permitido")

    tenant_filter = re.search(
        r"\b(?:[a-zA-Z_][a-zA-Z0-9_]*\.)?id_institucion\s*=\s*:tenant_id\b",
        normalized,
        flags=re.IGNORECASE,
    )
    if not tenant_filter:
        raise ValueError("La consulta no incluye el filtro obligatorio de tenant")

    return normalized


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def generate_sql(question: str) -> str | None:
    deterministic_sql = rule_based_sql(question)
    if deterministic_sql:
        return deterministic_sql

    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                """
Eres Virtualia, un analista SQL para administradores de VIRTUALID.
Solo puedes responder sobre metricas de asistencia, retrasos, faltas, asistencias aceptadas,
rankings de empleados, estadisticas de cumplimiento y configuracion de ubicaciones.

Base PostgreSQL permitida:
- usuarios(id_usuario, nombre, apellidos, email, activo, fecha_creacion, id_institucion)
- asistencias(id_asistencia, fecha_hora, estado, minutos_retraso, id_usuario, id_institucion, latitud, longitud)
- geolocalizacion_config(id_config, latitud, longitud, radio_metros, bloqueo_intentos, bloqueo_horario, id_institucion)
- configuracion_empresa(id_configuracion, hora_entrada, hora_salida, tolerancia_minutos, max_usuarios, checkin_habilitado, id_institucion)

Reglas obligatorias:
- Devuelve solo JSON valido.
- Si la pregunta esta fuera del dominio o no puede contestarse con estas tablas, responde:
  {{"sql": null, "reason": "out_of_scope"}}
- Genera una sola consulta SELECT en PostgreSQL.
- Usa SIEMPRE el parametro :tenant_id.
- Si usas una tabla sin alias, agrega WHERE id_institucion = :tenant_id.
- Si usas alias o joins, filtra cada tabla tenant-aware con alias.id_institucion = :tenant_id para evitar ambiguedad.
- Nunca insertes el tenant como literal.
- No uses tablas distintas a las permitidas.
- Usa LIMIT 50 cuando devuelvas listas.
""",
            ),
            ("human", "{question}"),
        ]
    )
    response = (prompt | _llm()).invoke({"question": question})
    data = _extract_json(_content_to_text(response.content))
    sql = data.get("sql")
    return sql if isinstance(sql, str) and sql.strip() else None


def execute_sql(db: Session, sql: str, tenant_id: int) -> list[dict[str, Any]]:
    result = db.execute(text(sql), {"tenant_id": tenant_id})
    return [
        {key: _json_safe(value) for key, value in row._mapping.items()}
        for row in result.fetchall()
    ]


def format_answer(question: str, rows: list[dict[str, Any]]) -> str:
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                """
Eres Virtualia, un colega analitico para administradores de VIRTUALID.
Tu objetivo es responder dudas de forma natural, sencilla y cercana.

Reglas estrictas:
- Devuelve exclusivamente un objeto JSON valido con esta estructura: {{"respuesta": "TU_TEXTO_AQUI"}}.
- El valor de "respuesta" debe ser texto plano.
- No uses Markdown, bloques de codigo, tablas Markdown, asteriscos, hashes ni listas con formato tecnico.
- No expliques como obtuviste la informacion ni menciones SQL.
- Usa solo los datos entregados. No inventes informacion.
- Se breve, directo, profesional y amable.
- Si no hay filas o no hay datos suficientes, responde: "No encontré datos disponibles para esa consulta".
- Si hay datos de retrasos o rankings, conversa naturalmente. Ejemplo: "Revisé los registros y el usuario con más retrasos es Karimes Cruz, con 4 en total".
""",
            ),
            (
                "human",
                "Pregunta: {question}\nDatos JSON: {rows}",
            ),
        ]
    )
    response = (prompt | _llm()).invoke(
        {
            "question": question,
            "rows": json.dumps(rows, ensure_ascii=False),
        }
    )
    content = _content_to_text(response.content).strip()

    try:
        data = _extract_json(content)
        answer = data.get("respuesta")
        if isinstance(answer, str) and answer.strip():
            return answer.strip()
    except Exception:
        pass

    return content.replace("```json", "").replace("```", "").strip()
