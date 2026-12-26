"""Cliente da API REST do Traccar 4.14."""

from datetime import UTC, datetime

import httpx


def iso_traccar(momento: datetime) -> str:
    """Formato aceito pelos relatórios do Traccar: ISO 8601 em UTC, sem milissegundos."""
    return momento.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class TraccarErro(Exception):
    pass


class Traccar:
    """Acesso com a conta de serviço (administrador) via Basic Auth."""

    def __init__(self, url: str, usuario: str, senha: str, timeout: float = 20):
        self.url = url
        self._http = httpx.AsyncClient(
            base_url=f"{url}/api",
            auth=(usuario, senha),
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    async def fechar(self) -> None:
        await self._http.aclose()

    async def _get(self, caminho: str, **params) -> list | dict:
        r = await self._http.get(caminho, params=params or None)
        if r.status_code >= 400:
            raise TraccarErro(f"GET {caminho}: {r.status_code} {r.text[:200]}")
        return r.json()

    # O Traccar 4.14 só devolve a frota inteira ao administrador com all=true;
    # sem isso, vêm apenas os veículos ligados diretamente ao usuário.

    async def catalogo(self) -> list[dict]:
        """Todos os dispositivos (pode ter dezenas de milhares)."""
        return await self._get("/devices", all="true")

    async def _por_ids(self, caminho: str, ids: list[int], lote: int = 200) -> list[dict]:
        saida: list[dict] = []
        unicos = sorted(set(ids))
        for i in range(0, len(unicos), lote):
            parte = unicos[i : i + lote]
            r = await self._http.get(caminho, params=[("id", str(x)) for x in parte])
            if r.status_code >= 400:
                raise TraccarErro(f"GET {caminho}: {r.status_code} {r.text[:200]}")
            saida.extend(r.json())
        return saida

    async def dispositivos(self, ids: list[int]) -> list[dict]:
        """Dispositivos escolhidos, pelo id."""
        return await self._por_ids("/devices", ids) if ids else []

    async def posicoes(self, position_ids: list[int]) -> list[dict]:
        """Posições pelo id (o campo positionId de cada dispositivo é a última)."""
        return await self._por_ids("/positions", position_ids) if position_ids else []

    async def cercas(self) -> list[dict]:
        return await self._get("/geofences", all="true")

    async def criar_cerca(self, nome: str, area: str) -> dict:
        r = await self._http.post(
            "/geofences",
            json={"name": nome, "description": "Painel de geocercas", "area": area},
        )
        if r.status_code >= 400:
            raise TraccarErro(f"Criar geocerca: {r.status_code} {r.text[:200]}")
        return r.json()

    async def apagar_cerca(self, geofence_id: int) -> None:
        r = await self._http.delete(f"/geofences/{geofence_id}")
        if r.status_code >= 400 and r.status_code != 404:
            raise TraccarErro(f"Apagar geocerca: {r.status_code} {r.text[:200]}")

    async def vincular(self, device_id: int, geofence_id: int) -> None:
        r = await self._http.post("/permissions", json={"deviceId": device_id, "geofenceId": geofence_id})
        # 400 costuma significar vínculo já existente
        if r.status_code >= 400 and r.status_code != 400:
            raise TraccarErro(f"Vincular: {r.status_code} {r.text[:200]}")

    async def desvincular(self, device_id: int, geofence_id: int) -> None:
        r = await self._http.request(
            "DELETE",
            "/permissions",
            json={"deviceId": device_id, "geofenceId": geofence_id},
        )
        if r.status_code >= 400 and r.status_code not in (400, 404):
            raise TraccarErro(f"Desvincular: {r.status_code} {r.text[:200]}")

    async def enviar_comando(self, device_id: int, tipo: str) -> int:
        """Envia o comando. Retorna o status HTTP: 200 enviado, 202 enfileirado."""
        r = await self._http.post("/commands/send", json={"deviceId": device_id, "type": tipo})
        if r.status_code >= 400:
            raise TraccarErro(f"Comando {tipo}: {r.status_code} {r.text[:200]}")
        return r.status_code

    async def ignicoes_ligadas(self, device_id: int, desde: datetime) -> list[dict]:
        """Eventos `ignitionOn` desde `desde`: pega até um toque rápido entre duas verificações."""
        return await self._get(
            "/reports/events",
            type="ignitionOn",
            deviceId=device_id,
            **{"from": iso_traccar(desde), "to": iso_traccar(datetime.now(UTC))},
        )

    async def respostas_comando(self, device_id: int, desde: datetime) -> list[str]:
        """Respostas do rastreador a comandos recebidas desde `desde`.

        O J16 (protocolo GT06) responde ao comando; o Traccar grava a resposta
        como evento `commandResult` e também no atributo `result` da posição.
        Consultamos os dois para não depender da configuração de eventos.
        """
        agora = datetime.now(UTC)
        params = {
            "deviceId": device_id,
            "from": iso_traccar(desde),
            "to": iso_traccar(agora),
        }
        respostas: list[str] = []
        try:
            eventos = await self._get("/reports/events", type="commandResult", **params)
            for e in eventos:
                texto = (e.get("attributes") or {}).get("result")
                respostas.append(str(texto) if texto else "commandResult")
        except TraccarErro:
            pass
        if respostas:
            return respostas
        posicoes = await self._get("/positions", **params)
        for p in posicoes:
            texto = (p.get("attributes") or {}).get("result")
            if texto:
                respostas.append(str(texto))
        return respostas

    async def autenticar_usuario(self, email: str, senha: str) -> dict | None:
        """Confere login e senha de um usuário do Traccar. Retorna o usuário ou None."""
        async with httpx.AsyncClient(base_url=f"{self.url}/api", timeout=15) as c:
            r = await c.post("/session", data={"email": email, "password": senha})
            if r.status_code != 200:
                return None
            return r.json()
