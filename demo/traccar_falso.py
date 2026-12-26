"""Traccar falso para demonstração e testes locais do painel.

Simula a API REST do Traccar 4.14 com 4 veículos em São Paulo.
O veículo "DEMO-0002" sai andando para o norte; o "DEMO-0004" fica offline.
O rastreador responde ao bloqueio a partir do 2º envio.

    uvicorn demo.traccar_falso:app --port 8082
"""

import itertools
import math
import time
from datetime import UTC, datetime

from fastapi import FastAPI, Form, Request, Response

app = FastAPI(title="Traccar falso")
INICIO = time.time()
_ids = itertools.count(100)

VEICULOS = {
    1: {
        "name": "DEMO-0001",
        "uniqueId": "860000000000001",
        "base": (-23.5505, -46.6333),
        "move": 0.0,
        "status": "online",
    },
    2: {
        "name": "DEMO-0002",
        "uniqueId": "860000000000002",
        "base": (-23.5520, -46.6350),
        "move": 0.00008,
        "status": "online",
    },
    3: {
        "name": "DEMO-0003",
        "uniqueId": "860000000000003",
        "base": (-23.5490, -46.6310),
        "move": 0.0,
        "status": "online",
    },
    4: {
        "name": "DEMO-0004",
        "uniqueId": "860000000000004",
        "base": (-23.5600, -46.6400),
        "move": 0.0,
        "status": "offline",
    },
}
CERCAS: dict[int, dict] = {}
ENVIOS: dict[int, int] = {}
RESPOSTAS: list[dict] = []
IGNICAO: dict[int, bool] = {}
EVENTOS: list[dict] = []


def agora_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+00:00")


def posicao(device_id: int) -> dict:
    v = VEICULOS[device_id]
    t = time.time() - INICIO
    lat = v["base"][0] + v["move"] * t  # anda para o norte
    lon = v["base"][1] + 0.0003 * math.sin(t / 60)
    return {
        "id": device_id,
        "deviceId": device_id,
        "latitude": lat,
        "longitude": lon,
        "speed": 25 if v["move"] else 0,
        "valid": True,
        "fixTime": agora_iso(),
        "attributes": {"ignition": IGNICAO.get(device_id, False)},
    }


@app.post("/api/session")
async def sessao(email: str = Form(...), password: str = Form(...)):
    if password != "demo":
        return Response(status_code=401)
    return {"id": 1, "name": "Admin", "email": email, "administrator": True}


def _dispositivo(i: int) -> dict:
    v = VEICULOS[i]
    return {
        "id": i,
        "name": v["name"],
        "uniqueId": v["uniqueId"],
        "status": v["status"],
        "lastUpdate": agora_iso(),
        "positionId": 1000 + i,
    }


@app.get("/api/devices")
async def dispositivos(request: Request):
    ids = [int(x) for x in request.query_params.getlist("id")]
    if ids:
        return [_dispositivo(i) for i in ids if i in VEICULOS]
    if request.query_params.get("all") == "true":
        return [_dispositivo(i) for i in VEICULOS]
    return [_dispositivo(1)]  # como no Traccar real: sem all=true, só os ligados ao usuário


@app.get("/api/positions")
async def posicoes(request: Request):
    if "from" in request.query_params:
        device_id = int(request.query_params["deviceId"])
        desde = datetime.strptime(request.query_params["from"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        return [r["posicao"] for r in RESPOSTAS if r["deviceId"] == device_id and r["quando"] >= desde]
    ids = [int(x) - 1000 for x in request.query_params.getlist("id")]
    return [{**posicao(i), "id": 1000 + i} for i in ids if i in VEICULOS]


@app.get("/api/geofences")
async def cercas():
    return list(CERCAS.values())


@app.post("/api/geofences")
async def criar_cerca(dados: dict):
    gid = next(_ids)
    CERCAS[gid] = {"id": gid, "name": dados["name"], "area": dados["area"], "attributes": {}}
    return CERCAS[gid]


@app.delete("/api/geofences/{gid}")
async def apagar_cerca(gid: int):
    CERCAS.pop(gid, None)
    return Response(status_code=204)


@app.post("/api/permissions")
async def vincular():
    return Response(status_code=204)


@app.delete("/api/permissions")
async def desvincular():
    return Response(status_code=204)


@app.post("/api/commands/send")
async def comando(dados: dict):
    device_id = dados["deviceId"]
    ENVIOS[device_id] = ENVIOS.get(device_id, 0) + 1
    if ENVIOS[device_id] >= 2:
        texto = (
            "Cut off the fuel supply: Success!" if dados["type"] == "engineStop" else "Restore fuel supply: Success!"
        )
        RESPOSTAS.append(
            {
                "deviceId": device_id,
                "quando": datetime.now(UTC),
                "posicao": {**posicao(device_id), "attributes": {"result": texto}},
            }
        )
        ENVIOS[device_id] = 0
    return dados


@app.get("/api/reports/events")
async def eventos(type: str = "", deviceId: int = 0):
    return [e for e in EVENTOS if e["type"] == type and e["deviceId"] == deviceId]


@app.post("/demo/ignicao/{device_id}/{ligada}")
async def ignicao(device_id: int, ligada: bool):
    """Simula o fio de ignição: POST /demo/ignicao/1/true"""
    if ligada and not IGNICAO.get(device_id):
        EVENTOS.append({"id": next(_ids), "type": "ignitionOn", "deviceId": device_id, "eventTime": agora_iso()})
    IGNICAO[device_id] = ligada
    return {"ok": True}
