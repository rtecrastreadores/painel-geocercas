"""Configuração lida das variáveis de ambiente (arquivo .env no Docker Compose)."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    traccar_url: str
    traccar_usuario: str
    traccar_senha: str
    # E-mails do Traccar que podem entrar no painel (além dos administradores).
    usuarios_painel: frozenset[str]
    segredo_sessao: str
    database_url: str = "sqlite:////data/painel.db"
    intervalo_tick: int = 10  # segundos entre cada verificação
    intervalo_reenvio: int = 30  # segundos entre um comando e o próximo
    janela_tentativas: int = 600  # 10 minutos de tentativas por ciclo
    comando_bloqueio: str = "engineStop"
    comando_desbloqueio: str = "engineResume"
    cookie_seguro: bool = False  # True quando o painel é publicado com HTTPS


def _obrigatoria(nome: str) -> str:
    valor = os.environ.get(nome, "").strip()
    if not valor:
        raise RuntimeError(f"Variável de ambiente obrigatória ausente: {nome}")
    return valor


def carregar() -> Config:
    usuarios = os.environ.get("PAINEL_USUARIOS", "")
    return Config(
        traccar_url=_obrigatoria("TRACCAR_URL").rstrip("/"),
        traccar_usuario=_obrigatoria("TRACCAR_USUARIO"),
        traccar_senha=_obrigatoria("TRACCAR_SENHA"),
        usuarios_painel=frozenset(e.strip().lower() for e in usuarios.split(",") if e.strip()),
        segredo_sessao=_obrigatoria("SEGREDO_SESSAO"),
        database_url=os.environ.get("DATABASE_URL", Config.database_url),
        intervalo_tick=int(os.environ.get("INTERVALO_TICK", Config.intervalo_tick)),
        intervalo_reenvio=int(os.environ.get("INTERVALO_REENVIO", Config.intervalo_reenvio)),
        janela_tentativas=int(os.environ.get("JANELA_TENTATIVAS", Config.janela_tentativas)),
        comando_bloqueio=os.environ.get("COMANDO_BLOQUEIO", Config.comando_bloqueio),
        comando_desbloqueio=os.environ.get("COMANDO_DESBLOQUEIO", Config.comando_desbloqueio),
        cookie_seguro=os.environ.get("COOKIE_SEGURO", "0").strip() == "1",
    )
