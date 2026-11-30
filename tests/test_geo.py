import pytest

from app.geo import (
    Circulo,
    Poligono,
    circulo_wkt,
    contem,
    distancia_m,
    ler_area,
    poligono_wkt,
)

# Quadrado de ~1 km em volta da Praça da Sé (SP)
QUADRADO = [(-23.545, -46.640), (-23.545, -46.630), (-23.555, -46.630), (-23.555, -46.640)]


def test_le_poligono_no_formato_do_traccar():
    forma = ler_area("POLYGON((-23.545 -46.64, -23.545 -46.63, -23.555 -46.63, -23.545 -46.64))")
    assert isinstance(forma, Poligono)
    assert forma.pontos[0] == (-23.545, -46.64)


def test_le_circulo_no_formato_do_traccar():
    assert ler_area("CIRCLE (-23.55 -46.63, 500)") == Circulo(-23.55, -46.63, 500.0)


def test_tipo_nao_suportado_retorna_none():
    assert ler_area("LINESTRING (-23.5 -46.6, -23.6 -46.7)") is None


def test_poligono_ida_e_volta():
    forma = ler_area(poligono_wkt(QUADRADO))
    assert contem(forma, -23.550, -46.635)
    assert not contem(forma, -23.560, -46.635)


def test_poligono_fecha_o_anel():
    assert poligono_wkt(QUADRADO).count("-23.545 -46.64") == 2


@pytest.mark.parametrize(
    ("lat", "lon", "esperado"),
    [(-23.550, -46.635, True), (-23.540, -46.635, False), (-23.550, -46.645, False)],
)
def test_ponto_no_poligono(lat, lon, esperado):
    assert contem(Poligono(tuple(QUADRADO)), lat, lon) is esperado


def test_circulo():
    c = ler_area(circulo_wkt(-23.55, -46.63, 500))
    assert contem(c, -23.551, -46.631)  # ~150 m
    assert not contem(c, -23.56, -46.63)  # ~1,1 km


def test_distancia_haversine():
    # 1 grau de latitude ≈ 111 km
    assert distancia_m(0, 0, 1, 0) == pytest.approx(111_195, rel=1e-3)


def test_geometria_invalida():
    with pytest.raises(ValueError):
        poligono_wkt([(0, 0), (1, 1)])
    with pytest.raises(ValueError):
        circulo_wkt(0, 0, 0)
