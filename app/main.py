"""API HTTP do painel e servidor da página web."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from starlette.middleware.sessions import SessionMiddleware

from . import config as cfg
from .geo import Circulo, circulo_wkt, ler_area, poligono_wkt
from .limite import LimiteLogin, ip_cliente
from .models import Cerca, Ciclo, EstadoVeiculo, Log, RegraIgnicao, Vinculo, criar_sessoes
from .monitor import Monitor, agora_utc
from .traccar import Traccar, TraccarErro

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Sem isto o httpx registra cada consulta ao Traccar (3 a cada 10 s).
logging.getLogger("httpx").setLevel(logging.WARNING)

ESTATICOS = Path(__file__).parent / "static"


def iso(dt):
    """Datas do banco (UTC sem fuso) para ISO com Z; a tela converte para o horário local."""
    return dt.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z") if dt else None


def criar_app(
    config: cfg.Config | None = None, traccar: Traccar | None = None, iniciar_monitor: bool = True
) -> FastAPI:
    config = config or cfg.carregar()
    traccar = traccar or Traccar(config.traccar_url, config.traccar_usuario, config.traccar_senha)
    sessoes = criar_sessoes(config.database_url)
    monitor = Monitor(config, traccar, sessoes)

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI):
        tarefa = asyncio.create_task(monitor.rodar()) if iniciar_monitor else None
        yield
        if tarefa:
            tarefa.cancel()
        await traccar.fechar()

    app = FastAPI(
        title="Painel de Geocercas", lifespan=ciclo_de_vida, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.segredo_sessao,
        session_cookie="painel_sessao",
        max_age=12 * 3600,
        same_site="strict",
        https_only=config.cookie_seguro,
    )
    app.state.monitor = monitor
    app.state.sessoes = sessoes

    def usuario_atual(request: Request) -> str:
        email = request.session.get("usuario")
        if not email:
            raise HTTPException(401, "Faça login")
        return email

    # ---------- login ----------

    class Login(BaseModel):
        email: str
        senha: str

    limite = LimiteLogin()

    @app.post("/api/login")
    async def login(dados: Login, request: Request):
        ip = ip_cliente(request.headers.get("x-forwarded-for"), request.client.host if request.client else None)
        if limite.bloqueado(ip):
            raise HTTPException(429, "Muitas tentativas. Espere 15 minutos.")
        # Conta antes de consultar: tentativas simultâneas também entram no limite.
        limite.falhou(ip)
        usuario = await traccar.autenticar_usuario(dados.email, dados.senha)
        if usuario is None:
            raise HTTPException(401, "E-mail ou senha inválidos")
        email = (usuario.get("email") or dados.email).lower()
        if not (usuario.get("administrator") or email in config.usuarios_painel):
            raise HTTPException(403, "Usuário sem permissão para o painel")
        limite.acertou(ip)
        request.session["usuario"] = email
        return {"usuario": email}

    @app.post("/api/logout")
    async def logout(request: Request):
        request.session.clear()
        return {"ok": True}

    @app.get("/api/eu")
    async def eu(usuario: str = Depends(usuario_atual)):
        return {"usuario": usuario}

    # ---------- saúde ----------

    @app.get("/healthz")
    async def saude():
        return {
            "ok": monitor.ultimo_erro is None,
            "ultimo_tick": iso(monitor.ultimo_tick),
            "erro": monitor.ultimo_erro,
        }

    # ---------- veículos ----------

    @app.get("/api/veiculos/busca")
    async def buscar_veiculos(q: str = "", _: str = Depends(usuario_atual)):
        """Busca na frota inteira por nome, placa ou IMEI (até 50 resultados)."""
        termo = q.strip().lower()
        try:
            await monitor.atualizar_catalogo()
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        if len(termo) < 2:
            # Sem busca: os veículos online, em ordem de nome (os 100 primeiros).
            online = sorted(
                (v for v in monitor.catalogo.values() if v["status"] == "online"), key=lambda v: v["nome"].lower()
            )
            return [{k: v[k] for k in ("id", "nome", "imei", "placa", "status")} for v in online[:100]]
        achados = []
        for v in monitor.catalogo.values():
            if termo in v["nome"].lower() or termo in v["imei"].lower() or termo in v["placa"].lower():
                achados.append({k: v[k] for k in ("id", "nome", "imei", "placa", "status")})
                if len(achados) >= 50:
                    break
        return achados

    @app.get("/api/frota/resumo")
    async def resumo_frota(_: str = Depends(usuario_atual)):
        try:
            await monitor.atualizar_catalogo()
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        total = len(monitor.catalogo)
        online = sum(1 for v in monitor.catalogo.values() if v["status"] == "online")
        return {"total": total, "online": online}

    @app.get("/api/veiculos/nomes")
    async def nomes_veiculos(ids: str, _: str = Depends(usuario_atual)):
        """Nome e status de veículos pelo id (para mostrar os escolhidos numa geocerca)."""
        lista = [int(x) for x in ids.split(",") if x.strip().isdigit()][:2000]
        return [
            {
                "id": i,
                "nome": monitor.nomes.get(i, str(i)),
                "status": monitor.catalogo.get(i, {}).get("status", "unknown"),
            }
            for i in lista
        ]

    @app.get("/api/veiculos")
    async def veiculos(ids: str = "", _: str = Depends(usuario_atual)):
        """Veículos monitorados (em alguma geocerca ou com comando em andamento), mais os `ids` pedidos."""
        with sessoes() as s:
            estados = {e.device_id: e for e in s.scalars(select(EstadoVeiculo))}
            ativos = {c.device_id: c for c in s.scalars(select(Ciclo).where(Ciclo.status == "ativo"))}
            monitorados = {v.device_id for v in s.scalars(select(Vinculo))}
            regras = {r.device_id: r for r in s.scalars(select(RegraIgnicao))}
        extras = {int(x) for x in ids.split(",") if x.strip().isdigit()}
        try:
            atual = await monitor.consultar(sorted(monitorados | set(ativos) | set(regras) | extras))
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        saida = []
        for item in atual.values():
            d, p = item["dispositivo"], item["posicao"]
            e = estados.get(d["id"])
            c = ativos.get(d["id"])
            r = regras.get(d["id"])
            saida.append(
                {
                    "id": d["id"],
                    "nome": d.get("name"),
                    "placa": d.get("uniqueId"),
                    "status": d.get("status"),
                    "ultima_atualizacao": d.get("lastUpdate"),
                    "lat": p.get("latitude") if p else None,
                    "lon": p.get("longitude") if p else None,
                    "velocidade_kmh": round((p.get("speed") or 0) * 1.852, 1) if p else None,
                    "monitorado": d["id"] in monitorados,
                    "dentro": e.dentro if e else None,
                    "desbloqueio_manual": e.desbloqueio_manual if e else False,
                    "regra_ignicao": {"atraso_s": r.atraso_s, "disparo_em": iso(r.disparo_em)} if r else None,
                    "ciclo": ({"tipo": c.tipo, "tentativas": c.tentativas, "inicio": iso(c.inicio)} if c else None),
                }
            )
        return saida

    @app.post("/api/veiculos/{device_id}/bloquear")
    async def bloquear(device_id: int, usuario: str = Depends(usuario_atual)):
        try:
            await monitor.solicitar_bloqueio(device_id, usuario)
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}

    @app.post("/api/veiculos/{device_id}/desbloquear")
    async def desbloquear(device_id: int, usuario: str = Depends(usuario_atual)):
        try:
            await monitor.solicitar_desbloqueio(device_id, usuario)
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}

    class NovaRegraIgnicao(BaseModel):
        atraso_s: int = Field(default=30, ge=10, le=600)

    @app.put("/api/veiculos/{device_id}/regra-ignicao")
    async def ligar_regra_ignicao(device_id: int, dados: NovaRegraIgnicao, usuario: str = Depends(usuario_atual)):
        try:
            await monitor.definir_regra_ignicao(device_id, dados.atraso_s, usuario)
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}

    @app.delete("/api/veiculos/{device_id}/regra-ignicao")
    async def desligar_regra_ignicao(device_id: int, usuario: str = Depends(usuario_atual)):
        try:
            await monitor.definir_regra_ignicao(device_id, None, usuario)
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}

    # ---------- geocercas ----------

    class NovaCerca(BaseModel):
        nome: str = Field(min_length=1, max_length=200)
        tipo: str  # poligono | circulo
        pontos: list[tuple[float, float]] | None = None  # [[lat, lon], ...]
        centro: tuple[float, float] | None = None
        raio_m: float | None = None
        device_ids: list[int] = []

    class Veiculos(BaseModel):
        device_ids: list[int]

    async def _salvar_vinculos(geofence_id: int, novos: set[int]):
        with sessoes() as s:
            atuais = {v.device_id for v in s.scalars(select(Vinculo).where(Vinculo.geofence_id == geofence_id))}
        for d in novos - atuais:
            await traccar.vincular(d, geofence_id)
        for d in atuais - novos:
            await traccar.desvincular(d, geofence_id)
        with sessoes.begin() as s:
            s.execute(delete(Vinculo).where(Vinculo.geofence_id == geofence_id))
            for d in novos:
                s.add(Vinculo(geofence_id=geofence_id, device_id=d))
            for d in novos - atuais:
                # Começa sem estado: a primeira posição define dentro/fora sem disparar bloqueio.
                e = s.get(EstadoVeiculo, d)
                if e is not None:
                    e.dentro = None

    @app.get("/api/cercas")
    async def listar_cercas(_: str = Depends(usuario_atual)):
        try:
            areas = {g["id"]: g.get("area", "") for g in await traccar.cercas()}
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        with sessoes() as s:
            cercas = list(s.scalars(select(Cerca).order_by(Cerca.nome)))
            vinculos = list(s.scalars(select(Vinculo)))
        saida = []
        for c in cercas:
            forma = ler_area(areas.get(c.geofence_id, ""))
            if forma is None:
                geometria = None
            elif isinstance(forma, Circulo):
                geometria = {"tipo": "circulo", "centro": [forma.lat, forma.lon], "raio_m": forma.raio_m}
            else:
                geometria = {"tipo": "poligono", "pontos": [list(p) for p in forma.pontos]}
            saida.append(
                {
                    "id": c.geofence_id,
                    "nome": c.nome,
                    "criada_em": iso(c.criada_em),
                    "criada_por": c.criada_por,
                    "geometria": geometria,
                    "device_ids": [v.device_id for v in vinculos if v.geofence_id == c.geofence_id],
                }
            )
        return saida

    @app.post("/api/cercas")
    async def criar_cerca(dados: NovaCerca, usuario: str = Depends(usuario_atual)):
        try:
            if dados.tipo == "poligono" and dados.pontos:
                area = poligono_wkt(dados.pontos)
            elif dados.tipo == "circulo" and dados.centro and dados.raio_m:
                area = circulo_wkt(dados.centro[0], dados.centro[1], dados.raio_m)
            else:
                raise ValueError("Geometria incompleta")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        try:
            g = await traccar.criar_cerca(dados.nome, area)
            with sessoes.begin() as s:
                s.add(Cerca(geofence_id=g["id"], nome=dados.nome, criada_em=agora_utc(), criada_por=usuario))
                s.add(
                    Log(
                        quando=agora_utc(),
                        tipo="cerca_criada",
                        detalhe=f"Geocerca '{dados.nome}' criada",
                        usuario=usuario,
                    )
                )
            await _salvar_vinculos(g["id"], set(dados.device_ids))
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        return {"id": g["id"]}

    @app.put("/api/cercas/{geofence_id}/veiculos")
    async def mudar_veiculos(geofence_id: int, dados: Veiculos, usuario: str = Depends(usuario_atual)):
        with sessoes() as s:
            cerca = s.get(Cerca, geofence_id)
            if cerca is None:
                raise HTTPException(404, "Geocerca não encontrada")
            nome = cerca.nome
        try:
            await _salvar_vinculos(geofence_id, set(dados.device_ids))
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        with sessoes.begin() as s:
            s.add(
                Log(
                    quando=agora_utc(),
                    tipo="cerca_alterada",
                    detalhe=f"Veículos da geocerca '{nome}': {len(dados.device_ids)}",
                    usuario=usuario,
                )
            )
        return {"ok": True}

    @app.delete("/api/cercas/{geofence_id}")
    async def apagar_cerca(geofence_id: int, usuario: str = Depends(usuario_atual)):
        with sessoes() as s:
            cerca = s.get(Cerca, geofence_id)
            if cerca is None:
                raise HTTPException(404, "Geocerca não encontrada")
            nome = cerca.nome
        try:
            await traccar.apagar_cerca(geofence_id)
        except TraccarErro as e:
            raise HTTPException(502, str(e)) from e
        with sessoes.begin() as s:
            s.execute(delete(Vinculo).where(Vinculo.geofence_id == geofence_id))
            s.execute(delete(Cerca).where(Cerca.geofence_id == geofence_id))
            s.add(Log(quando=agora_utc(), tipo="cerca_apagada", detalhe=f"Geocerca '{nome}' apagada", usuario=usuario))
        return {"ok": True}

    # ---------- log e alertas ----------

    @app.get("/api/logs")
    async def logs(limite: int = 200, device_id: int | None = None, _: str = Depends(usuario_atual)):
        limite = max(1, min(limite, 2000))
        with sessoes() as s:
            q = select(Log).order_by(Log.id.desc()).limit(limite)
            if device_id is not None:
                q = q.where(Log.device_id == device_id)
            return [
                {
                    "id": item.id,
                    "quando": iso(item.quando),
                    "veiculo": item.veiculo,
                    "device_id": item.device_id,
                    "tipo": item.tipo,
                    "detalhe": item.detalhe,
                    "usuario": item.usuario,
                }
                for item in s.scalars(q)
            ]

    @app.get("/api/alertas")
    async def alertas(_: str = Depends(usuario_atual)):
        with sessoes() as s:
            falhas = s.scalars(
                select(Ciclo).where(Ciclo.status == "falhou", Ciclo.alerta_visto.is_(False)).order_by(Ciclo.id.desc())
            )
            return [
                {
                    "id": c.id,
                    "device_id": c.device_id,
                    "veiculo": monitor.nomes.get(c.device_id, str(c.device_id)),
                    "tipo": c.tipo,
                    "tentativas": c.tentativas,
                    "fim": iso(c.fim),
                }
                for c in falhas
            ]

    @app.post("/api/alertas/{ciclo_id}/visto")
    async def alerta_visto(ciclo_id: int, _: str = Depends(usuario_atual)):
        with sessoes.begin() as s:
            c = s.get(Ciclo, ciclo_id)
            if c is not None:
                c.alerta_visto = True
        return {"ok": True}

    # ---------- página ----------

    app.mount("/static", StaticFiles(directory=ESTATICOS), name="static")

    @app.get("/")
    async def pagina():
        return FileResponse(ESTATICOS / "index.html")

    return app


def app_factory() -> FastAPI:
    return criar_app()
