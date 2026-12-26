"""Tabelas do painel. Ficam num banco próprio, separado do banco do Traccar.

Todos os horários são gravados em UTC; a conversão para o fuso local
acontece só na tela.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Cerca(Base):
    """Geocerca criada pelo painel (a geometria fica no Traccar)."""

    __tablename__ = "cercas"
    geofence_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nome: Mapped[str] = mapped_column(String(200))
    criada_em: Mapped[datetime] = mapped_column(DateTime)
    criada_por: Mapped[str] = mapped_column(String(200))


class Vinculo(Base):
    """Veículo monitorado por uma geocerca."""

    __tablename__ = "vinculos"
    __table_args__ = (UniqueConstraint("geofence_id", "device_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    geofence_id: Mapped[int] = mapped_column(Integer, index=True)
    device_id: Mapped[int] = mapped_column(Integer, index=True)


class EstadoVeiculo(Base):
    __tablename__ = "estado_veiculos"
    device_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # None = ainda não sabemos (primeira leitura não dispara bloqueio)
    dentro: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status_traccar: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Desbloqueado pelo operador fora da cerca: não bloquear de novo
    # até o veículo voltar para dentro e sair outra vez.
    desbloqueio_manual: Mapped[bool] = mapped_column(Boolean, default=False)


class RegraIgnicao(Base):
    """Bloqueia o veículo alguns segundos depois de a ignição ligar."""

    __tablename__ = "regras_ignicao"
    device_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    atraso_s: Mapped[int] = mapped_column(Integer, default=30)
    # None = ainda não sabemos (primeira leitura não dispara bloqueio)
    ignicao: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ultimo_evento: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Contagem em andamento: hora em que o bloqueio será enviado.
    disparo_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    criada_em: Mapped[datetime] = mapped_column(DateTime)
    criada_por: Mapped[str] = mapped_column(String(200))


class Ciclo(Base):
    """Uma sequência de tentativas de um comando (até a confirmação ou o prazo)."""

    __tablename__ = "ciclos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(Integer, index=True)
    tipo: Mapped[str] = mapped_column(String(20))  # bloqueio | desbloqueio
    # ativo | confirmado | falhou | cancelado
    status: Mapped[str] = mapped_column(String(20), index=True)
    inicio: Mapped[datetime] = mapped_column(DateTime)
    fim: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tentativas: Mapped[int] = mapped_column(Integer, default=0)
    primeira_tentativa: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ultima_tentativa: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    aviso_offline: Mapped[bool] = mapped_column(Boolean, default=False)
    resposta: Mapped[str | None] = mapped_column(Text, nullable=True)
    alerta_visto: Mapped[bool] = mapped_column(Boolean, default=False)
    solicitado_por: Mapped[str] = mapped_column(String(200), default="automatico")


class Log(Base):
    __tablename__ = "logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quando: Mapped[datetime] = mapped_column(DateTime, index=True)
    device_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    veiculo: Mapped[str] = mapped_column(String(200), default="")
    # saida_cerca | entrada_cerca | comando_enviado | aguardando_online |
    # comando_confirmado | comando_falhou | ciclo_cancelado | ciclo_reiniciado |
    # comando_recusado | ignicao_ligada | regra_ignicao |
    # desbloqueio_solicitado | cerca_criada | cerca_apagada | erro
    tipo: Mapped[str] = mapped_column(String(40), index=True)
    detalhe: Mapped[str] = mapped_column(Text, default="")
    usuario: Mapped[str] = mapped_column(String(200), default="automatico")


def criar_sessoes(database_url: str) -> sessionmaker:
    args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=args, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
