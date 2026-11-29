import json

import numpy as np

from firecal.lineas_electricas import (
    TOPE_KM,
    agregar_lineas,
    fuente_lineas,
    leer_lineas,
    linea_mas_cercana,
    voltaje_kv,
)


def _overpass(tmp_path):
    """Respuesta mínima de Overpass: una línea de 220 kV, una de distribución sin voltaje y cosas que se ignoran."""
    elementos = [
        {"type": "way", "tags": {"power": "line", "voltage": "220000;110000", "name": "Línea A"},
         "geometry": [{"lat": -33.0, "lon": -71.5}, {"lat": -33.0, "lon": -71.4}]},
        {"type": "way", "tags": {"power": "minor_line"},
         "geometry": [{"lat": -34.0, "lon": -71.5}, {"lat": -34.0, "lon": -71.4}]},
        {"type": "way", "tags": {"power": "cable"}, "geometry": [{"lat": -35.0, "lon": -71.5}, {"lat": -35.0, "lon": -71.4}]},
        {"type": "way", "tags": {"power": "line"}, "geometry": [{"lat": -36.0, "lon": -71.5}]},  # un solo punto
        {"type": "node", "tags": {"power": "tower"}, "lat": -33.0, "lon": -71.45},
    ]
    ruta = tmp_path / "lineas.json"
    ruta.write_text(json.dumps({"osm3s": {"timestamp_osm_base": "2026-11-28T10:00:00Z"}, "elements": elementos}),
                    encoding="utf-8")
    return ruta


def test_voltaje_en_kv() -> None:
    assert voltaje_kv("220000") == 220
    assert voltaje_kv("220000;110000") == 220           # varios circuitos: el mayor
    assert voltaje_kv("66") == 66                         # algunos lo escriben ya en kV
    assert voltaje_kv("33,5") == 33.5
    assert np.isnan(voltaje_kv(None)) and np.isnan(voltaje_kv("alto"))


def test_leer_lineas_solo_transmision_y_distribucion(tmp_path) -> None:
    t = leer_lineas(_overpass(tmp_path))
    assert list(t["tipo"]) == ["transmision", "distribucion"]  # cable, torre y vía de un punto quedan fuera
    assert t["voltaje_kv"].iat[0] == 220 and np.isnan(t["voltaje_kv"].iat[1])
    assert t.attrs["osm_al"] == "2026-11-28T10:00:00Z"


def test_distancia_a_la_linea_mas_cercana(tmp_path) -> None:
    t = leer_lineas(_overpass(tmp_path))
    # 0,009 grados de latitud ≈ 1 km al norte de la línea A; el segundo punto está a ~110 km de cualquiera
    r = linea_mas_cercana(np.array([-32.991, -38.0]), np.array([-71.45, -71.45]), t)
    assert abs(r["km"].iat[0] - 1.0) < 0.1 and r["kv"].iat[0] == 220 and r["tipo"].iat[0] == "transmision"
    assert np.isnan(r["km"].iat[1]) and not isinstance(r["tipo"].iat[1], str)  # más allá del tope: ninguna conocida


def test_el_tope_deja_sin_dato_y_no_cambia_el_resto(tmp_path) -> None:
    t = leer_lineas(_overpass(tmp_path))
    lejos = -33.0 - (TOPE_KM + 10) / 110.57
    assert np.isnan(linea_mas_cercana(np.array([lejos]), np.array([-71.45]), t)["km"].iat[0])


def test_agregar_lineas_sin_archivo_no_toca_los_incendios() -> None:
    inc = [{"id": "a", "lat": -33.0, "lon": -71.5}]
    salida, bloque = agregar_lineas(inc, None)
    assert salida == inc and bloque == {"disponible": False}  # el front no debe mostrar nada


def test_agregar_lineas_con_datos(tmp_path) -> None:
    t = leer_lineas(_overpass(tmp_path))
    inc = [{"id": "cerca", "lat": -32.991, "lon": -71.45}, {"id": "lejos", "lat": -38.0, "lon": -71.45}]
    salida, bloque = agregar_lineas(inc, t)
    assert salida[0]["linea_electrica_km"] == 1.0 and salida[0]["linea_electrica_kv"] == 220
    assert salida[0]["linea_electrica_tipo"] == "transmision"
    assert salida[1]["linea_electrica_km"] is None and salida[1]["linea_electrica_tipo"] is None
    assert inc[0].keys() == {"id", "lat", "lon"}  # no modifica la entrada
    assert bloque["disponible"] is True and bloque["tope_km"] == TOPE_KM and bloque["lineas"] == 2
    assert bloque["tipos"] == ["distribucion", "transmision"] and bloque["osm_al"] == "2026-11-28T10:00:00Z"
    assert bloque["fuente"] == "OpenStreetMap (ODbL), power=line y power=minor_line"
    assert "no están todas" in bloque["nota"]
    json.dumps(salida)  # tiene que ser serializable (nada de NaN ni tipos numpy)


def test_lineas_por_comuna_recorta_y_omite_comunas_sin_lineas(tmp_path) -> None:
    import geopandas as gpd
    from shapely.geometry import box

    from firecal.lineas_electricas import lineas_por_comuna

    lineas = leer_lineas(_overpass(tmp_path))
    comunas = gpd.GeoDataFrame({"region_id": ["A", "B"]},
                               geometry=[box(-71.47, -33.05, -71.43, -32.95), box(-60.0, -40.0, -59.9, -39.9)],
                               crs="EPSG:4326")
    r = lineas_por_comuna(lineas, comunas)
    assert list(r) == ["A"]  # B no tiene líneas: sin archivo
    f = r["A"]["features"]
    assert len(f) == 1 and f[0]["properties"] == {"tipo": "transmision", "kv": 220, "nombre": "Línea A"}
    xs = [c[0] for c in f[0]["geometry"]["coordinates"]]
    assert min(xs) > -71.5 and max(xs) < -71.4  # recortada (margen de 2 km), no la línea entera
    json.dumps(r)  # JSON válido (sin NaN)


def test_margen_de_la_comuna_incluye_1_9_km_y_excluye_2_5_km() -> None:
    """Con el polígono simplificado antes del buffer, el margen de 2 km se sigue respetando."""
    import geopandas as gpd
    from shapely.geometry import LineString, box

    from firecal.lineas_electricas import BUFFER_COMUNA_M, CRS_METRICO, lineas_por_comuna

    assert BUFFER_COMUNA_M == 2000
    # Comuna cuadrada de 10 km en UTM 19S (cerca de Valparaíso); líneas norte-sur al oeste del borde izquierdo
    x0, y0 = 260_000, 6_340_000
    comuna = gpd.GeoDataFrame({"region_id": ["X"]}, geometry=[box(x0, y0, x0 + 10_000, y0 + 10_000)], crs=CRS_METRICO)
    lineas = gpd.GeoDataFrame(
        {"tipo": ["transmision", "transmision"], "voltaje_kv": [110.0, 220.0], "nombre": ["a 1,9 km", "a 2,5 km"]},
        geometry=[LineString([(x0 - 1_900, y0 + 1_000), (x0 - 1_900, y0 + 9_000)]),
                  LineString([(x0 - 2_500, y0 + 1_000), (x0 - 2_500, y0 + 9_000)])],
        crs=CRS_METRICO).to_crs("EPSG:4326")
    r = lineas_por_comuna(lineas, comuna.to_crs("EPSG:4326"))
    assert [f["properties"]["nombre"] for f in r["X"]["features"]] == ["a 1,9 km"]


def test_fuente_segun_tipos_presentes(tmp_path) -> None:
    assert fuente_lineas(["transmision"]) == "OpenStreetMap (ODbL), power=line"
    assert fuente_lineas(["distribucion", "transmision"]) == "OpenStreetMap (ODbL), power=line y power=minor_line"
    assert fuente_lineas(["distribucion"]) == "OpenStreetMap (ODbL), power=minor_line"
    # Solo transmisión descargada (sin --incluir-distribucion): el bloque no debe decir minor_line
    solo = leer_lineas(_overpass(tmp_path)).query("tipo == 'transmision'")
    _, bloque = agregar_lineas([{"id": "a", "lat": -33.0, "lon": -71.5}], solo)
    assert bloque["fuente"] == "OpenStreetMap (ODbL), power=line" and bloque["tipos"] == ["transmision"]
