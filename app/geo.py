"""Geometria das geocercas no formato WKT do Traccar.

Atenção: o Traccar grava as coordenadas como "latitude longitude"
(ao contrário do WKT padrão), por exemplo:
    POLYGON((-23.55 -46.63, -23.56 -46.64, -23.57 -46.62, -23.55 -46.63))
    CIRCLE (-23.55 -46.63, 500)
"""

import math
import re
from dataclasses import dataclass

RAIO_TERRA_M = 6_371_000


@dataclass(frozen=True)
class Poligono:
    pontos: tuple[tuple[float, float], ...]  # (lat, lon)


@dataclass(frozen=True)
class Circulo:
    lat: float
    lon: float
    raio_m: float


Forma = Poligono | Circulo


def _par(texto: str) -> tuple[float, float]:
    lat, lon = texto.split()
    return float(lat), float(lon)


def ler_area(wkt: str) -> Forma | None:
    """Converte a área do Traccar em forma. Retorna None para tipos não suportados."""
    texto = wkt.strip()
    m = re.fullmatch(r"POLYGON\s*\(\((.+)\)\)", texto, re.IGNORECASE)
    if m:
        pontos = tuple(_par(p) for p in m.group(1).split(","))
        if len(pontos) < 3:
            return None
        return Poligono(pontos)
    m = re.fullmatch(r"CIRCLE\s*\((.+),\s*([\d.]+)\s*\)", texto, re.IGNORECASE)
    if m:
        lat, lon = _par(m.group(1))
        return Circulo(lat, lon, float(m.group(2)))
    return None


def poligono_wkt(pontos: list[tuple[float, float]]) -> str:
    if len(pontos) < 3:
        raise ValueError("Polígono precisa de pelo menos 3 pontos")
    fechado = list(pontos)
    if fechado[0] != fechado[-1]:
        fechado.append(fechado[0])
    return "POLYGON((" + ", ".join(f"{lat} {lon}" for lat, lon in fechado) + "))"


def circulo_wkt(lat: float, lon: float, raio_m: float) -> str:
    if raio_m <= 0:
        raise ValueError("Raio precisa ser maior que zero")
    return f"CIRCLE ({lat} {lon}, {raio_m:.1f})"


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância em metros pela fórmula de haversine."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * RAIO_TERRA_M * math.asin(math.sqrt(a))


def contem(forma: Forma, lat: float, lon: float) -> bool:
    if isinstance(forma, Circulo):
        return distancia_m(forma.lat, forma.lon, lat, lon) <= forma.raio_m
    # Ray casting: conta quantas arestas um raio a partir do ponto cruza.
    dentro = False
    pts = forma.pontos
    j = len(pts) - 1
    for i in range(len(pts)):
        yi, xi = pts[i]
        yj, xj = pts[j]
        if (yi > lat) != (yj > lat):
            x_cruzamento = (xj - xi) * (lat - yi) / (yj - yi) + xi
            if lon < x_cruzamento:
                dentro = not dentro
        j = i
    return dentro
