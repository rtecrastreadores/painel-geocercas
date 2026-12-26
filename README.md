# Painel de Geocercas com bloqueio automático

[![CI](https://github.com/rtecrastreadores/painel-geocercas/actions/workflows/ci.yml/badge.svg)](https://github.com/rtecrastreadores/painel-geocercas/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

Painel web para empresas de rastreamento que usam o [Traccar](https://www.traccar.org) 4.14. O operador desenha geocercas no mapa e escolhe os veículos de cada uma. Quando um veículo sai da área, o painel envia o comando de bloqueio ao rastreador (testado com o perfil do **J16**, protocolo GT06) e repete até o equipamento confirmar.

Faz parte da minha plataforma de rastreamento personalizada, junto com o app mobile [Rosalvo-rastreamento](https://github.com/rtecrastreadores/Rosalvo-rastreamento).

## Regras do bloqueio

| Situação | O que o painel faz |
|---|---|
| Veículo sai de todas as suas geocercas | Registra a saída e abre um **ciclo de bloqueio** |
| Ciclo ativo e veículo **online** | Envia `engineStop` a cada **30 s** |
| Ciclo ativo e veículo **offline** | Não envia (o comando não chegaria) e registra que está aguardando |
| Rastreador responde ao comando | Ciclo **confirmado**, guarda a resposta do equipamento |
| **10 min** sem resposta | Ciclo **falhou** e aparece um alerta vermelho no painel |
| Ciclo falhou e o veículo volta a ficar online ainda fora | Abre um novo ciclo de 10 min |
| Veículo volta para dentro da geocerca | Cancela o bloqueio em andamento |
| **Bloqueio por ignição** ligado no veículo e a ignição (ou um botão na entrada ACC) aciona | Conta o tempo escolhido (padrão **30 s**) e abre um ciclo de bloqueio |
| Rastreador **recusa** o corte (em movimento ou sem GPS) | Registra a recusa e reenvia a cada 30 s até ele aceitar |
| Operador pede **desbloqueio** | Sempre atendido, mesmo fora da cerca: cancela o bloqueio, envia `engineResume` com as mesmas regras e não bloqueia de novo até o veículo voltar para dentro e sair outra vez |

Toda ação fica no **log com data e hora**: saídas e entradas, cada comando enviado, confirmações, falhas e quem pediu desbloqueio. O log pode ser filtrado por veículo e exportado em CSV.

Proteções:
- A primeira leitura de um veículo recém-vinculado só define se ele está dentro ou fora, sem bloquear.
- Posições sem GPS válido (ou 0,0) são ignoradas, para não parecer uma saída falsa.

> **Atenção:** o painel envia o bloqueio em qualquer velocidade. Quem impede o corte com o veículo andando é o rastreador. Antes de ativar qualquer bloqueio automático, teste em local seguro se o equipamento espera o veículo parar.

## Arquitetura

```mermaid
flowchart LR
    J16[Rastreadores J16] -- GT06 --> T[Traccar 4.14]
    T <-- API REST --> M
    subgraph Container Docker
      M[Monitor<br/>verificação a cada 10 s] --- DB[(SQLite<br/>log e ciclos)]
      API[FastAPI] --- DB
      API --- M
    end
    Op[Operador no navegador<br/>Leaflet] -- HTTPS via Nginx --> API
```

- **Monitor** (`app/monitor.py`): lê dispositivos, últimas posições e geocercas pela API do Traccar e decide se cada veículo está dentro ou fora (`app/geo.py`: polígono por *ray casting*, círculo por haversine). Abre, reenvia e encerra os ciclos de comando.
- **Confirmação**: o J16 responde ao comando e o Traccar grava a resposta (evento `commandResult` e atributo `result` da posição). O painel consulta os dois.
- **Geocercas** ficam no próprio Traccar (`/api/geofences` e `/api/permissions`), então também aparecem no Traccar web. O banco do painel guarda só quais cercas são dele, os ciclos e o log. O banco do Traccar não é alterado diretamente.
- **Login** com usuário do Traccar. Entram administradores e os e-mails listados em `PAINEL_USUARIOS`.

## Rodar a demonstração (sem Traccar)

```bash
docker compose -f docker-compose.demo.yml up --build
```

Abra http://localhost:8000 (qualquer e-mail, senha `demo`). O Traccar falso tem 4 veículos em São Paulo; o `DEMO-0002` anda para o norte e sai de uma cerca desenhada em volta dele. O rastreador falso confirma o bloqueio no 2º envio.

## Instalar no servidor do Traccar

```bash
git clone https://github.com/rtecrastreadores/painel-geocercas.git
cd painel-geocercas
cp .env.example .env    # preencha URL, conta de serviço e usuários
docker compose up -d --build
```

O painel escuta só em `127.0.0.1:8000`. Para acessar de fora, publique pelo Nginx com HTTPS:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Se o servidor usa Apache, o script abaixo cria o site, emite o certificado e não altera os sites existentes:

```bash
sudo ./deploy/instalar-apache.sh painel.suaempresa.com.br
```

Com HTTPS, use `COOKIE_SEGURO=1` no `.env`. O login recusa novas tentativas por 15 minutos depois de 5 senhas erradas do mesmo IP; por isso o proxy precisa enviar o `X-Forwarded-For` (o Apache e o Nginx de exemplo já enviam).

Saúde do serviço: `GET /healthz`, também usado pelo `HEALTHCHECK` do container.

## CI/CD

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):
1. **Lint + testes**: `ruff` e `pytest`. Os cenários de bloqueio rodam com um Traccar falso e um relógio controlado (`tests/test_monitor.py`).
2. **Imagem Docker**: build com cache, teste de fumaça (sobe o painel e o Traccar falso e espera o `/healthz` ficar saudável) e, na `main`, publicação em `ghcr.io/rtecrastreadores/painel-geocercas`.

## Desenvolvimento

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
.venv/bin/uvicorn demo.traccar_falso:app --port 8082 &
TRACCAR_URL=http://127.0.0.1:8082 TRACCAR_USUARIO=a TRACCAR_SENHA=demo SEGREDO_SESSAO=dev \
  DATABASE_URL=sqlite:///.dados/painel.db .venv/bin/uvicorn app.main:app_factory --factory --reload
```

## Autor

Rosalvo Martins
