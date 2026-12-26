"""Freio para tentativas de senha no login."""

import time
from collections.abc import Callable


class LimiteLogin:
    """Depois de `maximo` senhas erradas do mesmo IP na janela, recusa novas tentativas."""

    def __init__(self, maximo: int = 5, janela_s: int = 900, relogio: Callable[[], float] = time.monotonic):
        self.maximo = maximo
        self.janela_s = janela_s
        self.relogio = relogio
        self._falhas: dict[str, list[float]] = {}

    def _limpar(self) -> None:
        corte = self.relogio() - self.janela_s
        self._falhas = {ip: r for ip, ts in self._falhas.items() if (r := [t for t in ts if t > corte])}

    def bloqueado(self, ip: str) -> bool:
        self._limpar()
        return len(self._falhas.get(ip, [])) >= self.maximo

    def falhou(self, ip: str) -> None:
        self._falhas.setdefault(ip, []).append(self.relogio())

    def acertou(self, ip: str) -> None:
        self._falhas.pop(ip, None)


def ip_cliente(encaminhado: str | None, conexao: str | None) -> str:
    """IP de quem acessa. O proxy acrescenta o IP real no fim do X-Forwarded-For;
    o que vem antes pode ter sido inventado pelo cliente."""
    if encaminhado:
        return encaminhado.split(",")[-1].strip()
    return conexao or "?"
