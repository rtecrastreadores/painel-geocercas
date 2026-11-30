"""Vigia das geocercas e envio de comandos com novas tentativas.

Regras:
- O veículo sai de todas as geocercas dele → abre um ciclo de bloqueio.
- Dentro do ciclo, a cada 30 s: se o veículo está online, envia o bloqueio;
  se está offline, pula a tentativa (o comando não chegaria ao rastreador).
- O ciclo termina quando o rastreador responde ao comando (confirmado),
  quando passam 10 minutos (falhou, alerta no painel) ou quando o veículo
  volta para dentro da cerca (cancelado).
- Ciclo que falhou recomeça quando o veículo volta a ficar online ainda fora.
- Desbloqueio pedido pelo operador sempre vale: cancela o bloqueio em
  andamento, envia o desbloqueio com as mesmas regras de tentativa e impede
  novo bloqueio até o veículo voltar para dentro e sair de novo.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .config import Config
from .geo import Forma, contem, ler_area
from .models import Cerca, Ciclo, EstadoVeiculo, Log, Vinculo
from .traccar import Traccar, TraccarErro

log = logging.getLogger("monitor")


def agora_utc() -> datetime:
    """Horário UTC sem fuso (é assim que vai para o banco)."""
    return datetime.now(UTC).replace(tzinfo=None)


def posicao_confiavel(p: dict) -> bool:
    """Ignora posições sem GPS válido: uma coordenada 0,0 pareceria saída da cerca."""
    if p.get("valid") is False:
        return False
    lat, lon = p.get("latitude"), p.get("longitude")
    if lat is None or lon is None:
        return False
    return not (abs(lat) < 1e-6 and abs(lon) < 1e-6)


class Monitor:
    def __init__(
        self,
        config: Config,
        traccar: Traccar,
        sessoes: sessionmaker,
        relogio: Callable[[], datetime] = agora_utc,
    ):
        self.config = config
        self.traccar = traccar
        self.sessoes = sessoes
        self.relogio = relogio
        self.nomes: dict[int, str] = {}
        self.status: dict[int, str] = {}
        self.ultimo_tick: datetime | None = None
        self.ultimo_erro: str | None = None
        self.catalogo: dict[int, dict] = {}
        self.catalogo_em: datetime | None = None
        self.ultimos: dict[int, dict] = {}
        self._trava = asyncio.Lock()

    # ---------- utilidades ----------

    def _log(self, s: Session, tipo: str, detalhe: str, device_id=None, usuario="automatico"):
        s.add(
            Log(
                quando=self.relogio(),
                device_id=device_id,
                veiculo=self.nomes.get(device_id, "") if device_id else "",
                tipo=tipo,
                detalhe=detalhe,
                usuario=usuario,
            )
        )
        log.info("[%s] %s %s", tipo, self.nomes.get(device_id, device_id), detalhe)

    def _ciclo_ativo(self, s: Session, device_id: int) -> Ciclo | None:
        return s.scalar(select(Ciclo).where(Ciclo.device_id == device_id, Ciclo.status == "ativo"))

    def _estado(self, s: Session, device_id: int) -> EstadoVeiculo:
        estado = s.get(EstadoVeiculo, device_id)
        if estado is None:
            estado = EstadoVeiculo(device_id=device_id, desbloqueio_manual=False)
            s.add(estado)
        return estado

    def _abrir_ciclo(self, s: Session, device_id: int, tipo: str, usuario="automatico") -> Ciclo:
        ciclo = Ciclo(
            device_id=device_id,
            tipo=tipo,
            status="ativo",
            inicio=self.relogio(),
            tentativas=0,
            aviso_offline=False,
            alerta_visto=False,
            solicitado_por=usuario,
        )
        s.add(ciclo)
        s.flush()
        return ciclo

    # ---------- laço principal ----------

    async def rodar(self) -> None:
        while True:
            try:
                await self.tick()
                self.ultimo_erro = None
            except Exception as e:
                self.ultimo_erro = str(e)
                log.exception("Falha no tick")
            await asyncio.sleep(self.config.intervalo_tick)

    async def atualizar_catalogo(self, forcar: bool = False) -> None:
        """Lista enxuta da frota inteira, para busca e nomes (renovada a cada minuto)."""
        agora = self.relogio()
        if not forcar and self.catalogo_em and agora - self.catalogo_em < timedelta(seconds=60):
            return
        frota = await self.traccar.catalogo()
        self.catalogo = {
            d["id"]: {
                "id": d["id"],
                "nome": d.get("name") or str(d["id"]),
                "imei": d.get("uniqueId") or "",
                "placa": d.get("placa") or (d.get("attributes") or {}).get("placa") or "",
                "status": d.get("status") or "unknown",
                "positionId": d.get("positionId") or 0,
            }
            for d in frota
        }
        for i, v in self.catalogo.items():
            self.nomes.setdefault(i, v["nome"])
        self.catalogo_em = agora

    async def consultar(self, ids: list[int]) -> dict[int, dict]:
        """Estado atual de alguns veículos: dispositivo + última posição."""
        dispositivos = await self.traccar.dispositivos(ids)
        posicoes = await self.traccar.posicoes([d["positionId"] for d in dispositivos if d.get("positionId")])
        pos = {p["deviceId"]: p for p in posicoes}
        saida = {}
        for d in dispositivos:
            self.nomes[d["id"]] = d.get("name") or str(d["id"])
            saida[d["id"]] = {"dispositivo": d, "posicao": pos.get(d["id"])}
        return saida

    async def tick(self) -> None:
        async with self._trava:
            try:
                await self.atualizar_catalogo()
            except TraccarErro as e:
                log.warning("Catálogo da frota não atualizado: %s", e)
            cercas_traccar = await self.traccar.cercas()
            with self.sessoes() as s:
                vigiados = {v.device_id for v in s.scalars(select(Vinculo))}
                vigiados |= {c.device_id for c in s.scalars(select(Ciclo).where(Ciclo.status == "ativo"))}
            atual = await self.consultar(sorted(vigiados))
            self.ultimos = atual

            status_antes = self.status
            self.status = {i: (e["dispositivo"].get("status") or "unknown") for i, e in atual.items()}
            pos_por_device = {i: e["posicao"] for i, e in atual.items() if e["posicao"]}

            with self.sessoes.begin() as s:
                formas = self._formas_monitoradas(s, cercas_traccar)
                cercas_por_device: dict[int, list[Forma]] = {}
                for v in s.scalars(select(Vinculo)):
                    if v.geofence_id in formas:
                        cercas_por_device.setdefault(v.device_id, []).append(formas[v.geofence_id])

                for device_id, suas_formas in cercas_por_device.items():
                    self._atualizar_posicao(s, device_id, suas_formas, pos_por_device.get(device_id))
                    self._talvez_reiniciar(s, device_id, status_antes.get(device_id))

            await self._processar_ciclos()
            self.ultimo_tick = self.relogio()

    def _formas_monitoradas(self, s: Session, cercas_traccar: list[dict]) -> dict[int, Forma]:
        nossas = {c.geofence_id for c in s.scalars(select(Cerca))}
        formas: dict[int, Forma] = {}
        for g in cercas_traccar:
            if g["id"] in nossas:
                forma = ler_area(g.get("area", ""))
                if forma is not None:
                    formas[g["id"]] = forma
        return formas

    def _atualizar_posicao(self, s: Session, device_id: int, formas: list[Forma], pos: dict | None):
        estado = self._estado(s, device_id)
        estado.status_traccar = self.status.get(device_id)
        if pos is None or not posicao_confiavel(pos):
            return
        dentro = any(contem(f, pos["latitude"], pos["longitude"]) for f in formas)
        anterior = estado.dentro
        estado.dentro = dentro
        if anterior is None or anterior == dentro:
            return

        coords = f"{pos['latitude']:.6f}, {pos['longitude']:.6f}"
        if not dentro:
            self._log(s, "saida_cerca", f"Saiu da geocerca em {coords}", device_id)
            ciclo = self._ciclo_ativo(s, device_id)
            if ciclo is not None and ciclo.tipo == "desbloqueio":
                # Nova saída vale mais que um desbloqueio antigo ainda sem resposta.
                ciclo.status = "cancelado"
                ciclo.fim = self.relogio()
                self._log(s, "ciclo_cancelado", "Desbloqueio pendente cancelado: nova saída da cerca", device_id)
                ciclo = None
            if ciclo is None:
                self._abrir_ciclo(s, device_id, "bloqueio")
        else:
            self._log(s, "entrada_cerca", f"Voltou para a geocerca em {coords}", device_id)
            estado.desbloqueio_manual = False
            ciclo = self._ciclo_ativo(s, device_id)
            # Só o bloqueio automático é cancelado; o pedido pelo operador continua valendo.
            if ciclo is not None and ciclo.tipo == "bloqueio" and ciclo.solicitado_por == "automatico":
                ciclo.status = "cancelado"
                ciclo.fim = self.relogio()
                self._log(s, "ciclo_cancelado", "Bloqueio cancelado: voltou para a cerca", device_id)

    def _talvez_reiniciar(self, s: Session, device_id: int, status_antes: str | None):
        """Ciclo de bloqueio que falhou recomeça quando o veículo volta a ficar online."""
        if status_antes == "online" or self.status.get(device_id) != "online":
            return
        estado = self._estado(s, device_id)
        if estado.dentro is not False or estado.desbloqueio_manual:
            return
        if self._ciclo_ativo(s, device_id) is not None:
            return
        ultimo = s.scalar(select(Ciclo).where(Ciclo.device_id == device_id).order_by(Ciclo.id.desc()).limit(1))
        if ultimo is not None and ultimo.tipo == "bloqueio" and ultimo.status == "falhou":
            self._abrir_ciclo(s, device_id, "bloqueio")
            self._log(
                s, "ciclo_reiniciado", "Voltou a ficar online fora da cerca: novas tentativas de bloqueio", device_id
            )

    async def _processar_ciclos(self, somente_device: int | None = None) -> None:
        with self.sessoes() as s:
            consulta = select(Ciclo).where(Ciclo.status == "ativo")
            if somente_device is not None:
                consulta = consulta.where(Ciclo.device_id == somente_device)
            ids = [c.id for c in s.scalars(consulta)]
        for ciclo_id in ids:
            try:
                await self._processar_ciclo(ciclo_id)
            except TraccarErro as e:
                with self.sessoes.begin() as s:
                    ciclo = s.get(Ciclo, ciclo_id)
                    self._log(s, "erro", str(e), ciclo.device_id if ciclo else None)

    async def _processar_ciclo(self, ciclo_id: int) -> None:
        agora = self.relogio()
        with self.sessoes() as s:
            ciclo = s.get(Ciclo, ciclo_id)
            if ciclo is None or ciclo.status != "ativo":
                return
            device_id, tipo = ciclo.device_id, ciclo.tipo
            primeira, ultima = ciclo.primeira_tentativa, ciclo.ultima_tentativa
            inicio, aviso_offline = ciclo.inicio, ciclo.aviso_offline

        nome_cmd = "bloqueio" if tipo == "bloqueio" else "desbloqueio"

        # 1) O rastreador já respondeu?
        if primeira is not None:
            respostas = await self.traccar.respostas_comando(device_id, primeira.replace(tzinfo=UTC))
            if respostas:
                with self.sessoes.begin() as s:
                    ciclo = s.get(Ciclo, ciclo_id)
                    ciclo.status = "confirmado"
                    ciclo.fim = agora
                    ciclo.resposta = respostas[-1]
                    self._log(
                        s,
                        "comando_confirmado",
                        f"Rastreador confirmou o {nome_cmd} após {ciclo.tentativas} envio(s): {respostas[-1]}",
                        device_id,
                    )
                return

        # 2) Passou o prazo?
        if agora - inicio >= timedelta(seconds=self.config.janela_tentativas):
            with self.sessoes.begin() as s:
                ciclo = s.get(Ciclo, ciclo_id)
                ciclo.status = "falhou"
                ciclo.fim = agora
                minutos = self.config.janela_tentativas // 60
                self._log(
                    s,
                    "comando_falhou",
                    f"Sem confirmação do {nome_cmd} em {minutos} min ({ciclo.tentativas} envio(s))",
                    device_id,
                )
            return

        # 3) Hora de mandar de novo?
        if ultima is not None and agora - ultima < timedelta(seconds=self.config.intervalo_reenvio):
            return

        if self.status.get(device_id) != "online":
            if not aviso_offline:
                with self.sessoes.begin() as s:
                    ciclo = s.get(Ciclo, ciclo_id)
                    ciclo.aviso_offline = True
                    self._log(
                        s,
                        "aguardando_online",
                        f"Veículo offline: {nome_cmd} será enviado quando ficar online",
                        device_id,
                    )
            return

        comando = self.config.comando_bloqueio if tipo == "bloqueio" else self.config.comando_desbloqueio
        codigo = await self.traccar.enviar_comando(device_id, comando)
        with self.sessoes.begin() as s:
            ciclo = s.get(Ciclo, ciclo_id)
            ciclo.tentativas += 1
            ciclo.ultima_tentativa = agora
            if ciclo.primeira_tentativa is None:
                ciclo.primeira_tentativa = agora
            situacao = "enfileirado no Traccar" if codigo == 202 else "enviado"
            self._log(
                s,
                "comando_enviado",
                f"{nome_cmd.capitalize()} ({comando}) {situacao}, tentativa {ciclo.tentativas}",
                device_id,
            )

    # ---------- ações do operador ----------

    async def solicitar_desbloqueio(self, device_id: int, usuario: str) -> None:
        await self.solicitar_comando(device_id, "desbloqueio", usuario)

    async def solicitar_bloqueio(self, device_id: int, usuario: str) -> None:
        await self.solicitar_comando(device_id, "bloqueio", usuario)

    async def solicitar_comando(self, device_id: int, tipo: str, usuario: str) -> None:
        """Bloqueio ou desbloqueio pedido pelo operador, para qualquer veículo, a qualquer momento.

        Cancela o comando em andamento e abre um ciclo novo com as mesmas regras
        (30 s entre envios, só online, até 10 min ou até o rastreador confirmar).
        """
        async with self._trava:
            # O veículo pode não estar em cerca nenhuma: consulta o status dele agora.
            atual = await self.consultar([device_id])
            if device_id not in atual:
                raise TraccarErro(f"Veículo {device_id} não encontrado no Traccar")
            self.status[device_id] = atual[device_id]["dispositivo"].get("status") or "unknown"
            with self.sessoes.begin() as s:
                ciclo = self._ciclo_ativo(s, device_id)
                if ciclo is not None:
                    ciclo.status = "cancelado"
                    ciclo.fim = self.relogio()
                    self._log(
                        s,
                        "ciclo_cancelado",
                        f"{ciclo.tipo.capitalize()} cancelado: operador pediu {tipo}",
                        device_id,
                        usuario,
                    )
                estado = self._estado(s, device_id)
                # Desbloqueio manual impede novo bloqueio automático até o veículo
                # voltar para a cerca; bloqueio manual desfaz essa trava.
                estado.desbloqueio_manual = tipo == "desbloqueio"
                self._abrir_ciclo(s, device_id, tipo, usuario)
                self._log(s, f"{tipo}_solicitado", f"{tipo.capitalize()} solicitado pelo operador", device_id, usuario)
            await self._processar_ciclos(somente_device=device_id)
