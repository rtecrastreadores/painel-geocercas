"""Cenários do bloqueio automático com um Traccar falso e relógio controlado."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import Config
from app.geo import circulo_wkt
from app.models import Cerca, Ciclo, Log, Vinculo, criar_sessoes
from app.monitor import Monitor

DENTRO = (-23.550, -46.630)
FORA = (-23.600, -46.630)  # ~5,5 km do centro
CERCA_ID = 7
CARRO = 1


class TraccarFalso:
    def __init__(self, relogio):
        self.relogio = relogio
        self.status = "online"
        self.pos = DENTRO
        self.valid = True
        self.enviados: list[tuple[datetime, int, str]] = []
        self.respostas: list[tuple[datetime, str]] = []

    def _dispositivo(self):
        return {"id": CARRO, "name": "ABC-1234", "status": self.status, "positionId": 500}

    async def catalogo(self):
        return [self._dispositivo()]

    async def dispositivos(self, ids):
        return [self._dispositivo()] if CARRO in ids else []

    async def posicoes(self, position_ids):
        lat, lon = self.pos
        p = {"id": 500, "deviceId": CARRO, "latitude": lat, "longitude": lon, "valid": self.valid, "speed": 0}
        return [p] if 500 in position_ids else []

    async def cercas(self):
        return [{"id": CERCA_ID, "name": "Pátio", "area": circulo_wkt(-23.55, -46.63, 1000)}]

    async def enviar_comando(self, device_id, tipo):
        self.enviados.append((self.relogio(), device_id, tipo))
        return 200

    async def respostas_comando(self, device_id, desde):
        desde = desde.replace(tzinfo=None)
        return [t for quando, t in self.respostas if quando >= desde]

    def responder(self, texto="Cut off the fuel supply: Success!"):
        self.respostas.append((self.relogio(), texto))


class Relogio:
    def __init__(self):
        self.t = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC).replace(tzinfo=None)

    def __call__(self):
        return self.t

    def avancar(self, segundos):
        self.t += timedelta(seconds=segundos)


@pytest.fixture
def cenario():
    relogio = Relogio()
    traccar = TraccarFalso(relogio)
    sessoes = criar_sessoes("sqlite://")
    with sessoes.begin() as s:
        s.add(Cerca(geofence_id=CERCA_ID, nome="Pátio", criada_em=relogio(), criada_por="teste"))
        s.add(Vinculo(geofence_id=CERCA_ID, device_id=CARRO))
    config = Config(
        traccar_url="http://traccar",
        traccar_usuario="x",
        traccar_senha="x",
        usuarios_painel=frozenset(),
        segredo_sessao="x",
        database_url="sqlite://",
    )
    monitor = Monitor(config, traccar, sessoes, relogio=relogio)
    return monitor, traccar, relogio, sessoes


def tick(monitor):
    asyncio.run(monitor.tick())


def ciclos(sessoes):
    with sessoes() as s:
        return list(s.scalars(select(Ciclo).order_by(Ciclo.id)))


def tipos_log(sessoes):
    with sessoes() as s:
        return [item.tipo for item in s.scalars(select(Log).order_by(Log.id))]


def bloqueios(traccar):
    return [e for e in traccar.enviados if e[2] == "engineStop"]


def test_primeira_leitura_fora_nao_bloqueia(cenario):
    monitor, traccar, _relogio, sessoes = cenario
    traccar.pos = FORA
    tick(monitor)
    assert traccar.enviados == []
    assert ciclos(sessoes) == []


def test_saida_da_cerca_envia_bloqueio_e_reenvia_a_cada_30s(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)  # dentro
    traccar.pos = FORA
    tick(monitor)
    assert len(bloqueios(traccar)) == 1
    assert "saida_cerca" in tipos_log(sessoes)

    relogio.avancar(10)
    tick(monitor)
    assert len(bloqueios(traccar)) == 1  # ainda não deu 30 s

    relogio.avancar(20)
    tick(monitor)
    assert len(bloqueios(traccar)) == 2


def test_confirmacao_encerra_o_ciclo(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.pos = FORA
    tick(monitor)
    relogio.avancar(5)
    traccar.responder()
    relogio.avancar(30)
    tick(monitor)
    [ciclo] = ciclos(sessoes)
    assert ciclo.status == "confirmado"
    assert "Success" in ciclo.resposta
    assert len(bloqueios(traccar)) == 1


def test_offline_nao_envia_e_envia_quando_fica_online(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.status = "offline"
    traccar.pos = FORA
    tick(monitor)
    relogio.avancar(30)
    tick(monitor)
    assert bloqueios(traccar) == []
    assert tipos_log(sessoes).count("aguardando_online") == 1

    traccar.status = "online"
    relogio.avancar(30)
    tick(monitor)
    assert len(bloqueios(traccar)) == 1


def test_dez_minutos_sem_resposta_falha_e_gera_alerta(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.pos = FORA
    for _ in range(21):  # 0 s .. 600 s
        tick(monitor)
        relogio.avancar(30)
    [ciclo] = ciclos(sessoes)
    assert ciclo.status == "falhou"
    assert len(bloqueios(traccar)) == 20  # 600 s / 30 s
    assert "comando_falhou" in tipos_log(sessoes)


def test_falhou_recomeca_quando_volta_online_fora_da_cerca(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.status = "offline"
    traccar.pos = FORA
    for _ in range(22):
        tick(monitor)
        relogio.avancar(30)
    assert ciclos(sessoes)[0].status == "falhou"

    traccar.status = "online"
    tick(monitor)
    assert [c.status for c in ciclos(sessoes)] == ["falhou", "ativo"]
    assert len(bloqueios(traccar)) == 1
    assert "ciclo_reiniciado" in tipos_log(sessoes)


def test_volta_para_a_cerca_cancela_o_bloqueio(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.pos = FORA
    tick(monitor)
    traccar.pos = DENTRO
    relogio.avancar(30)
    tick(monitor)
    [ciclo] = ciclos(sessoes)
    assert ciclo.status == "cancelado"
    assert len(bloqueios(traccar)) == 1


def test_desbloqueio_manual_fora_da_cerca_e_atendido(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    traccar.pos = FORA
    tick(monitor)
    asyncio.run(monitor.solicitar_desbloqueio(CARRO, "operador@empresa.com"))

    assert traccar.enviados[-1][2] == "engineResume"
    bloqueio, desbloqueio = ciclos(sessoes)
    assert bloqueio.status == "cancelado"
    assert desbloqueio.tipo == "desbloqueio" and desbloqueio.status == "ativo"

    # Continua fora da cerca, mas não volta a bloquear.
    relogio.avancar(5)
    traccar.responder("Restore fuel supply: Success!")
    for _ in range(5):
        relogio.avancar(30)
        tick(monitor)
    assert len(bloqueios(traccar)) == 1
    assert ciclos(sessoes)[1].status == "confirmado"


def test_depois_do_desbloqueio_manual_nova_saida_bloqueia_de_novo(cenario):
    monitor, traccar, relogio, _sessoes = cenario
    tick(monitor)
    traccar.pos = FORA
    tick(monitor)
    asyncio.run(monitor.solicitar_desbloqueio(CARRO, "op"))
    traccar.pos = DENTRO
    relogio.avancar(30)
    tick(monitor)
    traccar.pos = FORA
    relogio.avancar(30)
    tick(monitor)
    assert len(bloqueios(traccar)) == 2


def test_posicao_sem_gps_valido_nao_dispara(cenario):
    monitor, traccar, _relogio, _sessoes = cenario
    tick(monitor)
    traccar.pos = (0.0, 0.0)
    tick(monitor)
    traccar.pos = FORA
    traccar.valid = False
    tick(monitor)
    assert traccar.enviados == []


def test_desbloqueio_de_veiculo_fora_de_qualquer_cerca(cenario):
    monitor, traccar, relogio, sessoes = cenario
    with sessoes.begin() as s:
        s.query(Vinculo).delete()
    # Sem tick antes: o status vem da consulta feita no próprio desbloqueio.
    asyncio.run(monitor.solicitar_desbloqueio(CARRO, "op"))
    assert traccar.enviados[-1][2] == "engineResume"


def test_bloqueio_manual_a_qualquer_momento(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)  # dentro da cerca
    asyncio.run(monitor.solicitar_bloqueio(CARRO, "op"))
    assert bloqueios(traccar) and len(bloqueios(traccar)) == 1
    relogio.avancar(30)
    tick(monitor)
    assert len(bloqueios(traccar)) == 2  # reenvia a cada 30 s
    assert "bloqueio_solicitado" in tipos_log(sessoes)


def test_bloqueio_manual_nao_e_cancelado_ao_entrar_na_cerca(cenario):
    monitor, traccar, relogio, sessoes = cenario
    traccar.pos = FORA
    tick(monitor)
    asyncio.run(monitor.solicitar_bloqueio(CARRO, "op"))
    traccar.pos = DENTRO
    relogio.avancar(30)
    tick(monitor)
    assert ciclos(sessoes)[-1].status == "ativo"
    assert len(bloqueios(traccar)) == 2


def test_bloqueio_manual_cancela_desbloqueio_pendente(cenario):
    monitor, traccar, relogio, sessoes = cenario
    tick(monitor)
    asyncio.run(monitor.solicitar_desbloqueio(CARRO, "op"))
    asyncio.run(monitor.solicitar_bloqueio(CARRO, "op"))
    desbloqueio, bloqueio = ciclos(sessoes)
    assert desbloqueio.status == "cancelado"
    assert bloqueio.tipo == "bloqueio" and bloqueio.status == "ativo"
