// Painel de Geocercas — interface web (sem build, JavaScript puro + Leaflet).
"use strict";

const FUSO = "America/Sao_Paulo";
const ATUALIZAR_MS = 10000;

const NOMES_EVENTO = {
  saida_cerca: "Saiu da geocerca",
  entrada_cerca: "Voltou à geocerca",
  comando_enviado: "Comando enviado",
  aguardando_online: "Aguardando online",
  comando_confirmado: "Comando confirmado",
  comando_falhou: "Sem confirmação",
  ciclo_cancelado: "Ciclo cancelado",
  ciclo_reiniciado: "Ciclo reiniciado",
  desbloqueio_solicitado: "Desbloqueio manual",
  bloqueio_solicitado: "Bloqueio manual",
  ignicao_ligada: "Ignição ligada",
  regra_ignicao: "Regra de ignição",
  comando_recusado: "Rastreador recusou",
  cerca_criada: "Geocerca criada",
  cerca_alterada: "Geocerca alterada",
  cerca_apagada: "Geocerca apagada",
  erro: "Erro",
};

const estado = { veiculos: [], cercas: [], logs: [], abaAtual: "veiculos", janela: null, extras: new Set(), escolhidos: new Map() };

// ---------- utilidades ----------

const $ = (sel) => document.querySelector(sel);

function esc(texto) {
  return String(texto ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function dataHora(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("pt-BR", { timeZone: FUSO });
}

async function api(caminho, opcoes = {}) {
  const r = await fetch(caminho, {
    ...opcoes,
    headers: { "Content-Type": "application/json", ...(opcoes.headers || {}) },
    credentials: "same-origin",
  });
  if (r.status === 401) {
    mostrarLogin();
    throw new Error("Sessão expirada");
  }
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(corpo.detail || `Erro ${r.status}`);
  return corpo;
}

// ---------- login ----------

function mostrarLogin() {
  $("#app").classList.add("escondido");
  $("#tela-login").classList.remove("escondido");
}

$("#form-login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const dados = Object.fromEntries(new FormData(ev.target));
  $("#erro-login").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify(dados) });
    ev.target.reset();
    iniciar();
  } catch (e) {
    $("#erro-login").textContent = e.message;
  }
});

$("#sair").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  location.reload();
});

// ---------- mapa ----------

const mapa = L.map("mapa").setView([-7.957, -36.205], 13);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap",
}).addTo(mapa);

const camadaCercas = new L.FeatureGroup().addTo(mapa);
const camadaVeiculos = new L.LayerGroup().addTo(mapa);
const marcadores = new Map();
let enquadrado = false;

mapa.addControl(
  new L.Control.Draw({
    draw: {
      polygon: { allowIntersection: false, showArea: true },
      circle: true,
      polyline: false,
      rectangle: false,
      marker: false,
      circlemarker: false,
    },
  })
);

L.drawLocal.draw.toolbar.buttons.polygon = "Desenhar geocerca (polígono)";
L.drawLocal.draw.toolbar.buttons.circle = "Desenhar geocerca (círculo)";

mapa.on(L.Draw.Event.CREATED, (ev) => {
  const camada = ev.layer;
  let geometria;
  if (ev.layerType === "circle") {
    const c = camada.getLatLng();
    geometria = { tipo: "circulo", centro: [c.lat, c.lng], raio_m: camada.getRadius() };
  } else {
    geometria = { tipo: "poligono", pontos: camada.getLatLngs()[0].map((p) => [p.lat, p.lng]) };
  }
  camadaCercas.addLayer(camada);
  abrirJanelaCerca({ nova: true, geometria, camadaTemporaria: camada });
});

function corVeiculo(v) {
  if (v.ciclo) return "#ef6c00";
  if (v.status !== "online") return "#8a93a3";
  if (v.monitorado && v.dentro === false) return "#c62828";
  return "#2e7d32";
}

function desenharVeiculos() {
  const vistos = new Set();
  for (const v of estado.veiculos) {
    if (v.lat == null) continue;
    vistos.add(v.id);
    let m = marcadores.get(v.id);
    if (!m) {
      m = L.circleMarker([v.lat, v.lon], { radius: 8, weight: 2, color: "#fff", fillOpacity: 1 });
      m.addTo(camadaVeiculos);
      marcadores.set(v.id, m);
    }
    m.setLatLng([v.lat, v.lon]);
    m.setStyle({ fillColor: corVeiculo(v) });
    m.bindTooltip(esc(v.nome));
    m.bindPopup(() => popupVeiculo(v));
  }
  for (const [id, m] of marcadores) {
    if (!vistos.has(id)) {
      camadaVeiculos.removeLayer(m);
      marcadores.delete(id);
    }
  }
  if (!enquadrado && marcadores.size) {
    mapa.fitBounds(L.featureGroup([...marcadores.values()]).getBounds().pad(0.2));
    enquadrado = true;
  }
}

function selosVeiculo(v) {
  let html = `<span class="selo ${esc(v.status)}">${esc(v.status)}</span>`;
  if (v.monitorado && v.dentro !== null) {
    html += v.dentro ? '<span class="selo dentro">na geocerca</span>' : '<span class="selo fora">fora da geocerca</span>';
  }
  if (v.regra_ignicao) {
    html += v.regra_ignicao.disparo_em
      ? `<span class="selo ciclo">bloqueia às ${esc(new Date(v.regra_ignicao.disparo_em).toLocaleTimeString("pt-BR", { timeZone: FUSO }))}</span>`
      : `<span class="selo dentro">ignição: bloqueia em ${v.regra_ignicao.atraso_s} s</span>`;
  }
  if (v.ciclo) html += `<span class="selo ciclo">${esc(v.ciclo.tipo)}: ${v.ciclo.tentativas} envio(s)</span>`;
  return html;
}

function popupVeiculo(v) {
  const div = document.createElement("div");
  div.innerHTML = `
    <strong>${esc(v.nome)}</strong><br>
    ${selosVeiculo(v)}<br>
    <span class="sutil">${v.velocidade_kmh ?? 0} km/h · ${esc(dataHora(v.ultima_atualizacao))}</span><br><br>
    ${BOTOES_COMANDO}<br><br>
    <button data-acao="ignicao">${v.regra_ignicao ? "Desligar bloqueio por ignição" : "Bloquear ao ligar a ignição"}</button>`;
  ligarComandos(div, v);
  div.querySelector('[data-acao="ignicao"]').addEventListener("click", () => alternarRegraIgnicao(v));
  return div;
}

async function alternarRegraIgnicao(v) {
  const caminho = `/api/veiculos/${v.id}/regra-ignicao`;
  try {
    if (v.regra_ignicao) {
      if (!confirm(`Desligar o bloqueio por ignição de ${v.nome}?`)) return;
      await api(caminho, { method: "DELETE" });
    } else {
      const resposta = prompt(
        `Bloquear ${v.nome} quantos segundos depois de a ignição ligar? (10 a 600)\n\n` +
          "ATENÇÃO: o comando sai em qualquer velocidade. Só ative depois de testar, em local seguro, que o rastreador espera o veículo parar.",
        "30"
      );
      if (resposta === null) return;
      const atraso_s = Number(resposta);
      if (!Number.isInteger(atraso_s) || atraso_s < 10 || atraso_s > 600) return alert("Digite um número de 10 a 600.");
      await api(caminho, { method: "PUT", body: JSON.stringify({ atraso_s }) });
    }
    mapa.closePopup();
    await atualizar();
  } catch (e) {
    alert(e.message);
  }
}

const BOTOES_COMANDO = `<button data-acao="bloquear" class="bloquear">Bloquear</button>
  <button data-acao="desbloquear" class="perigo">Desbloquear</button>`;

function ligarComandos(el, v) {
  el.querySelector('[data-acao="bloquear"]').addEventListener("click", () => comandar(v, "bloquear"));
  el.querySelector('[data-acao="desbloquear"]').addEventListener("click", () => comandar(v, "desbloquear"));
}

async function comandar(v, acao) {
  const texto =
    acao === "bloquear"
      ? `BLOQUEAR ${v.nome}?\n\nO motor será cortado mesmo com o veículo andando. O comando é reenviado a cada 30 s (só com o veículo online) por até 10 min, até o rastreador confirmar.`
      : `Desbloquear ${v.nome}?\n\nO comando é reenviado a cada 30 s por até 10 min até o rastreador confirmar, mesmo fora da geocerca.`;
  if (!confirm(texto)) return;
  try {
    await api(`/api/veiculos/${v.id}/${acao}`, { method: "POST" });
    estado.extras.add(v.id);
    await atualizar();
  } catch (e) {
    alert(e.message);
  }
}

function desenharCercas() {
  camadaCercas.clearLayers();
  for (const c of estado.cercas) {
    if (!c.geometria) continue;
    const estilo = { color: "#1565c0", weight: 2, fillOpacity: 0.08 };
    const camada =
      c.geometria.tipo === "circulo"
        ? L.circle(c.geometria.centro, { ...estilo, radius: c.geometria.raio_m })
        : L.polygon(c.geometria.pontos, estilo);
    camada.bindTooltip(esc(c.nome));
    camadaCercas.addLayer(camada);
  }
}

// ---------- listas ----------

function itemBusca(v) {
  const li = document.createElement("li");
  li.innerHTML = `
    <div class="info">
      <div class="nome">${esc(v.nome)}</div>
      <div><span class="selo ${esc(v.status)}">${esc(v.status)}</span><span class="sutil">${esc(v.placa || v.imei || "")}</span></div>
    </div>
    <button data-acao="mapa">Ver no mapa</button>
    ${BOTOES_COMANDO}`;
  li.querySelector('[data-acao="mapa"]').addEventListener("click", () => verNoMapa(v.id));
  ligarComandos(li, v);
  return li;
}

async function verNoMapa(id) {
  estado.extras.add(id);
  await atualizar();
  const m = marcadores.get(id);
  if (m) {
    mapa.setView(m.getLatLng(), 16);
    m.openPopup();
  } else {
    alert("Esse veículo não tem posição registrada no Traccar.");
  }
}

let buscaTimer = null;
async function buscarFrota() {
  const termo = $("#busca").value.trim();
  const lista = $("#lista-busca");
  lista.innerHTML = '<li class="sutil">Buscando…</li>';
  try {
    const achados = await api(`/api/veiculos/busca?q=${encodeURIComponent(termo.length >= 2 ? termo : "")}`);
    lista.innerHTML = achados.length ? "" : '<li class="sutil">Nenhum veículo encontrado.</li>';
    if (termo.length < 2) {
      const r = await api("/api/frota/resumo");
      lista.insertAdjacentHTML(
        "afterbegin",
        `<li class="sutil">Frota: ${r.total.toLocaleString("pt-BR")} veículos, ${r.online.toLocaleString("pt-BR")} online. Abaixo, os ${achados.length} primeiros online. Use a busca para achar qualquer um.</li>`
      );
    }
    achados.forEach((v) => lista.appendChild(itemBusca(v)));
    if (termo.length >= 2 && achados.length === 50) lista.insertAdjacentHTML("beforeend", '<li class="sutil">Mostrando os 50 primeiros. Refine a busca.</li>');
  } catch (e) {
    lista.innerHTML = `<li class="erro">${esc(e.message)}</li>`;
  }
}

function desenharListaVeiculos() {
  const lista = $("#lista-veiculos");
  lista.innerHTML = "";
  const ordenados = estado.veiculos.filter((v) => v.monitorado || v.ciclo || v.regra_ignicao).sort((a, b) => String(a.nome).localeCompare(b.nome));
  if (!ordenados.length) lista.innerHTML = '<li class="sutil">Nenhum veículo monitorado ainda.</li>';
  for (const v of ordenados) {
    const li = document.createElement("li");
    li.innerHTML = `
      <div class="info">
        <div class="nome">${esc(v.nome)}</div>
        <div>${selosVeiculo(v)}</div>
      </div>
      ${BOTOES_COMANDO}`;
    li.querySelector(".nome").addEventListener("click", () => {
      const m = marcadores.get(v.id);
      if (m) {
        mapa.setView(m.getLatLng(), 16);
        m.openPopup();
      }
    });
    ligarComandos(li, v);
    lista.appendChild(li);
  }
}

function desenharListaCercas() {
  const lista = $("#lista-cercas");
  lista.innerHTML = "";
  if (!estado.cercas.length) lista.innerHTML = '<li class="sutil">Nenhuma geocerca ainda.</li>';
  for (const c of estado.cercas) {
    const li = document.createElement("li");
    li.innerHTML = `
      <div class="info">
        <div class="nome">${esc(c.nome)}</div>
        <div class="sutil">${c.device_ids.length} veículo(s) · por ${esc(c.criada_por)} em ${esc(dataHora(c.criada_em))}</div>
      </div>
      <button data-acao="veiculos">Veículos</button>
      <button data-acao="apagar" class="perigo">Apagar</button>`;
    li.querySelector(".nome").addEventListener("click", () => {
      camadaCercas.eachLayer((l) => {
        if (l.getTooltip()?.getContent() === esc(c.nome)) mapa.fitBounds(l.getBounds().pad(0.3));
      });
    });
    li.querySelector('[data-acao="veiculos"]').addEventListener("click", () => abrirJanelaCerca({ nova: false, cerca: c }));
    li.querySelector('[data-acao="apagar"]').addEventListener("click", async () => {
      if (!confirm(`Apagar a geocerca "${c.nome}"? Os veículos dela deixam de ser bloqueados automaticamente.`)) return;
      try {
        await api(`/api/cercas/${c.id}`, { method: "DELETE" });
        await carregarCercas();
      } catch (e) {
        alert(e.message);
      }
    });
    lista.appendChild(li);
  }
}

function desenharLog() {
  const corpo = $("#tabela-log tbody");
  corpo.innerHTML = estado.logs
    .map(
      (l) => `<tr class="${esc(l.tipo)}">
        <td class="quando">${esc(dataHora(l.quando))}</td>
        <td>${esc(l.veiculo)}</td>
        <td>${esc(NOMES_EVENTO[l.tipo] || l.tipo)}</td>
        <td>${esc(l.detalhe)}</td>
        <td>${esc(l.usuario)}</td></tr>`
    )
    .join("");
}

function atualizarFiltroLog() {
  const sel = $("#filtro-log");
  const atual = sel.value;
  sel.innerHTML = '<option value="">Todos os veículos</option>' +
    [...estado.veiculos].sort((a, b) => String(a.nome).localeCompare(b.nome))
      .map((v) => `<option value="${v.id}">${esc(v.nome)}</option>`).join("");
  sel.value = atual;
}

$("#busca").addEventListener("input", () => {
  clearTimeout(buscaTimer);
  buscaTimer = setTimeout(buscarFrota, 350);
});
$("#filtro-log").addEventListener("change", carregarLog);

$("#exportar").addEventListener("click", () => {
  const linhas = [["data_hora", "veiculo", "evento", "detalhe", "usuario"]].concat(
    estado.logs.map((l) => [dataHora(l.quando), l.veiculo, NOMES_EVENTO[l.tipo] || l.tipo, l.detalhe, l.usuario])
  );
  const csv = linhas.map((cols) => cols.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(";")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" }));
  a.download = `log-geocercas-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
});

// ---------- abas ----------

document.querySelectorAll("aside nav button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("aside nav button").forEach((x) => x.classList.toggle("ativa", x === b));
    estado.abaAtual = b.dataset.aba;
    for (const aba of ["veiculos", "cercas", "log"]) {
      $(`#aba-${aba}`).classList.toggle("escondido", aba !== estado.abaAtual);
    }
    if (estado.abaAtual === "log") carregarLog();
  })
);

// ---------- janela de geocerca ----------

function abrirJanelaCerca(janela) {
  estado.janela = janela;
  $("#titulo-cerca").textContent = janela.nova ? "Nova geocerca" : `Veículos de "${janela.cerca.nome}"`;
  $("#campo-nome").classList.toggle("escondido", !janela.nova);
  $("#form-cerca").nome.value = "";
  $("#busca-cerca").value = "";
  $("#resultado-cerca").innerHTML = "";
  estado.escolhidos = new Map();
  desenharEscolhidos();
  $("#janela-cerca").classList.remove("escondido");
  if (!janela.nova && janela.cerca.device_ids.length) {
    api(`/api/veiculos/nomes?ids=${janela.cerca.device_ids.join(",")}`).then((lista) => {
      lista.forEach((v) => estado.escolhidos.set(v.id, v));
      desenharEscolhidos();
    });
  }
}

function desenharEscolhidos() {
  const caixa = $("#escolha-veiculos");
  const itens = [...estado.escolhidos.values()].sort((a, b) => String(a.nome).localeCompare(b.nome));
  $("#total-escolhidos").textContent = `${itens.length} veículo(s) escolhido(s)`;
  caixa.innerHTML = itens.length ? "" : '<p class="sutil">Busque acima e clique em "Adicionar".</p>';
  for (const v of itens) {
    const linha = document.createElement("div");
    linha.className = "linha";
    linha.innerHTML = `<span class="espaco">${esc(v.nome)} <span class="selo ${esc(v.status)}">${esc(v.status)}</span></span><button type="button">Remover</button>`;
    linha.querySelector("button").addEventListener("click", () => {
      estado.escolhidos.delete(v.id);
      desenharEscolhidos();
    });
    caixa.appendChild(linha);
  }
}

let buscaCercaTimer = null;
async function buscarParaCerca() {
  const termo = $("#busca-cerca").value.trim();
  const caixa = $("#resultado-cerca");
  caixa.innerHTML = "";
  if (termo.length < 2) return;
  const achados = await api(`/api/veiculos/busca?q=${encodeURIComponent(termo)}`).catch(() => []);
  if (!achados.length) caixa.innerHTML = '<p class="sutil">Nenhum veículo encontrado.</p>';
  for (const v of achados) {
    const linha = document.createElement("div");
    linha.className = "linha";
    const ja = estado.escolhidos.has(v.id);
    linha.innerHTML = `<span class="espaco">${esc(v.nome)} <span class="selo ${esc(v.status)}">${esc(v.status)}</span></span>
      <button type="button" ${ja ? "disabled" : ""}>${ja ? "Adicionado" : "Adicionar"}</button>`;
    linha.querySelector("button").addEventListener("click", (ev) => {
      estado.escolhidos.set(v.id, v);
      ev.target.textContent = "Adicionado";
      ev.target.disabled = true;
      desenharEscolhidos();
    });
    caixa.appendChild(linha);
  }
}

function fecharJanelaCerca() {
  if (estado.janela?.camadaTemporaria) camadaCercas.removeLayer(estado.janela.camadaTemporaria);
  estado.janela = null;
  $("#janela-cerca").classList.add("escondido");
}

$("#busca-cerca").addEventListener("input", () => {
  clearTimeout(buscaCercaTimer);
  buscaCercaTimer = setTimeout(buscarParaCerca, 350);
});
$("#busca-cerca").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") ev.preventDefault(); // Enter na busca não salva a geocerca
});

$("#cancelar-cerca").addEventListener("click", fecharJanelaCerca);

$("#form-cerca").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const janela = estado.janela;
  const device_ids = [...estado.escolhidos.keys()];
  try {
    if (janela.nova) {
      const nome = ev.target.nome.value.trim();
      if (!nome) return alert("Dê um nome para a geocerca.");
      await api("/api/cercas", { method: "POST", body: JSON.stringify({ nome, device_ids, ...janela.geometria }) });
    } else {
      await api(`/api/cercas/${janela.cerca.id}/veiculos`, { method: "PUT", body: JSON.stringify({ device_ids }) });
    }
    fecharJanelaCerca();
    await carregarCercas();
    await atualizar();
  } catch (e) {
    alert(e.message);
  }
});

// ---------- dados ----------

async function carregarCercas() {
  estado.cercas = await api("/api/cercas");
  desenharCercas();
  desenharListaCercas();
}

async function carregarLog() {
  const id = $("#filtro-log").value;
  estado.logs = await api(`/api/logs?limite=500${id ? `&device_id=${id}` : ""}`);
  desenharLog();
}

async function atualizarAlertas() {
  const alertas = await api("/api/alertas");
  const caixa = $("#alertas");
  caixa.innerHTML = "";
  for (const a of alertas) {
    const div = document.createElement("div");
    div.className = "alerta";
    div.innerHTML = `<strong>⚠ ${esc(a.veiculo)}</strong>
      <span>${a.tipo === "bloqueio" ? "Bloqueio" : "Desbloqueio"} sem confirmação do rastreador após ${a.tentativas} envio(s) — ${esc(dataHora(a.fim))}.
      Se o veículo está numa geocerca, o painel tenta de novo quando ele voltar a ficar online; se não, use o botão de novo.</span>
      <span class="espaco"></span><button>Ciente</button>`;
    div.querySelector("button").addEventListener("click", async () => {
      await api(`/api/alertas/${a.id}/visto`, { method: "POST" });
      atualizarAlertas();
    });
    caixa.appendChild(div);
  }
}

async function atualizarSaude() {
  try {
    const s = await (await fetch("/healthz")).json();
    $("#saude").textContent = s.ok ? `Monitor ativo · ${dataHora(s.ultimo_tick)}` : `⚠ Monitor com erro: ${s.erro}`;
  } catch {
    $("#saude").textContent = "⚠ Sem conexão com o painel";
  }
}

async function atualizar() {
  estado.veiculos = await api(`/api/veiculos?ids=${[...estado.extras].join(",")}`);
  desenharVeiculos();
  desenharListaVeiculos();
  atualizarFiltroLog();
  await atualizarAlertas();
  atualizarSaude();
  if (estado.abaAtual === "log") await carregarLog();
}

let timer = null;

async function iniciar() {
  const eu = await api("/api/eu");
  $("#usuario").textContent = eu.usuario;
  $("#tela-login").classList.add("escondido");
  $("#app").classList.remove("escondido");
  mapa.invalidateSize();
  await carregarCercas();
  await atualizar();
  buscarFrota();
  clearInterval(timer);
  timer = setInterval(() => atualizar().catch(console.error), ATUALIZAR_MS);
}

iniciar().catch(() => mostrarLogin());
