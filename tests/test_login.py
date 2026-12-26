"""Login do painel: limite de tentativas e cookie."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import Config
from app.limite import LimiteLogin, ip_cliente
from app.main import criar_app

CONFIG = Config(
    traccar_url="http://traccar",
    traccar_usuario="x",
    traccar_senha="x",
    usuarios_painel=frozenset({"operador"}),
    segredo_sessao="x",
    database_url="sqlite://",
)


class TraccarFalso:
    async def autenticar_usuario(self, email, senha):
        return {"email": email, "administrator": False} if senha == "certa" else None

    async def fechar(self):
        pass


@pytest.fixture
def cliente():
    return TestClient(criar_app(CONFIG, TraccarFalso(), iniciar_monitor=False))


def entrar(cliente, senha, ip="1.1.1.1", email="operador"):
    return cliente.post("/api/login", json={"email": email, "senha": senha}, headers={"X-Forwarded-For": ip})


def test_cinco_senhas_erradas_bloqueiam_so_aquele_ip(cliente):
    assert [entrar(cliente, "errada").status_code for _ in range(6)] == [401] * 5 + [429]
    assert entrar(cliente, "certa").status_code == 429
    assert entrar(cliente, "certa", ip="2.2.2.2").status_code == 200


def test_ip_inventado_pelo_cliente_nao_fura_o_limite(cliente):
    for i in range(5):
        entrar(cliente, "errada", ip=f"9.9.9.{i}, 1.1.1.1")
    assert entrar(cliente, "certa", ip="8.8.8.8, 1.1.1.1").status_code == 429


def test_acertar_zera_a_contagem(cliente):
    for _ in range(4):
        entrar(cliente, "errada")
    assert entrar(cliente, "certa").status_code == 200
    assert entrar(cliente, "errada").status_code == 401


def test_usuario_fora_da_lista_nao_entra(cliente):
    assert entrar(cliente, "certa", email="outro").status_code == 403


def test_limite_expira():
    agora = [0.0]
    limite = LimiteLogin(maximo=1, janela_s=900, relogio=lambda: agora[0])
    limite.falhou("a")
    assert limite.bloqueado("a")
    agora[0] = 901
    assert not limite.bloqueado("a")


def test_ip_sem_proxy():
    assert ip_cliente(None, "127.0.0.1") == "127.0.0.1"


@pytest.mark.parametrize("seguro", [True, False])
def test_cookie_seguro_segue_a_configuracao(seguro):
    app = criar_app(replace(CONFIG, cookie_seguro=seguro), TraccarFalso(), iniciar_monitor=False)
    cookie = entrar(TestClient(app), "certa").headers["set-cookie"].lower()
    assert ("secure" in cookie) is seguro
    assert "httponly" in cookie
