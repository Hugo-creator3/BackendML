from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class HistorialConsulta(Base):
    __tablename__ = "historial_consultas"

    id_historial: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_institucion: Mapped[int] = mapped_column(
        BigInteger,
        index=True,
        nullable=False,
    )
    id_admin: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pregunta: Mapped[str] = mapped_column(Text, nullable=False)
    consulta_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    respuesta: Mapped[str] = mapped_column(Text, nullable=False)
    estado: Mapped[str] = mapped_column(String(24), nullable=False, default="OK")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
