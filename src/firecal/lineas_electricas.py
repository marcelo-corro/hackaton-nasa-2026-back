"""Líneas eléctricas conocidas (OpenStreetMap) y distancia de cada incendio activo a la más cercana.

Por qué: en un incendio, cerca de una línea de alta tensión el humo puede provocar arcos eléctricos y no se puede
combatir ni lanzar agua (entrevista a un brigadista de CONAF, 21-11-2026). Los mapas de terreno no las traen.

Qué es y qué NO es:
- Son las líneas que alguien dibujó en OpenStreetMap con `power=line` (transmisión y subtransmisión) y, si se pide,
  `power=minor_line` (distribución). OSM no está completo: sobre todo la distribución rural puede faltar.
- Por eso "no hay línea cerca" NUNCA quiere decir "no hay línea". El texto que llega al usuario dice "línea conocida".
- Distancia en línea recta desde el centro de los focos más recientes del incendio, sobre UTM 19S (EPSG:32719); el
  error de escala en Chile continental es menor al 1 %.

Entrada: respuesta JSON de Overpass (`out geom`) que baja scripts/11b_descargar_lineas.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

CRS_METRICO = "EPSG:32719"
TIPO_LINEA = {"line": "transmision", "minor_line": "distribucion"}
TOPE_KM = 50.0  # más lejos que esto se informa "ninguna conocida a menos de 50 km"
DECIMALES_KM = 1


def voltaje_kv(texto: str | None) -> float:
    """Voltaje de la etiqueta `voltage` de OSM, en kV (el mayor si hay varios: "220000;110000"). NaN si no se entiende."""
    if not texto:
        return float("nan")
    valores = []
    for numero in re.findall(r"\d+(?:[.,]\d+)?", texto):
        v = float(numero.replace(",", "."))
        valores.append(v / 1000 if v >= 1000 else v)  # OSM guarda volts; algunos ponen kV
    return max(valores) if valores else float("nan")


ETIQUETA_OSM = {v: k for k, v in TIPO_LINEA.items()}  # "transmision" -> "line"


def fuente_lineas(tipos) -> str:
    """Texto de `fuente` según los tipos realmente presentes: solo transmisión -> "power=line"; ambos -> los dos."""
    etiquetas = [f"power={ETIQUETA_OSM[t]}" for t in ("transmision", "distribucion") if t in set(tipos)]
    return "OpenStreetMap (ODbL)" + (", " + " y ".join(etiquetas) if etiquetas else "")


def leer_lineas(ruta: Path) -> gpd.GeoDataFrame:
    """Respuesta JSON de Overpass → líneas con `tipo`, `voltaje_kv` y `nombre`, en EPSG:4326."""
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    geoms, tipos, kv, nombres = [], [], [], []
    for e in datos["elements"]:
        if e.get("type") != "way" or len(e.get("geometry", [])) < 2:
            continue
        etiquetas = e.get("tags", {})
        if etiquetas.get("power") not in TIPO_LINEA:
            continue
        geoms.append(shapely.linestrings([(p["lon"], p["lat"]) for p in e["geometry"]]))
        tipos.append(TIPO_LINEA[etiquetas["power"]])
        kv.append(voltaje_kv(etiquetas.get("voltage")))
        nombres.append(etiquetas.get("name"))
    tabla = gpd.GeoDataFrame({"tipo": tipos, "voltaje_kv": kv, "nombre": nombres}, geometry=geoms, crs="EPSG:4326")
    tabla.attrs["osm_al"] = datos.get("osm3s", {}).get("timestamp_osm_base")
    return tabla


def linea_mas_cercana(lat: np.ndarray, lon: np.ndarray, lineas: gpd.GeoDataFrame) -> pd.DataFrame:
    """Por punto: km a la línea conocida más cercana, su voltaje (kV, NaN si no figura) y su tipo.

    Más allá de TOPE_KM, la distancia queda en NaN (y el tipo en None).
    """
    puntos = gpd.GeoSeries(gpd.points_from_xy(np.asarray(lon, float), np.asarray(lat, float)), crs="EPSG:4326")
    n = len(puntos)
    vacio = pd.DataFrame({"km": np.full(n, np.nan), "kv": np.full(n, np.nan), "tipo": pd.Series([None] * n, dtype=object)})
    if n == 0 or len(lineas) == 0:
        return vacio
    plano = lineas.to_crs(CRS_METRICO).reset_index(drop=True)
    arbol = shapely.STRtree(plano.geometry.values)
    pares, dist = arbol.query_nearest(puntos.to_crs(CRS_METRICO).values, return_distance=True, all_matches=False)
    km = np.full(n, np.nan)
    kv = np.full(n, np.nan)
    tipo: list[str | None] = [None] * n
    for i_punto, i_linea, d in zip(pares[0], pares[1], dist):
        if d / 1000 <= TOPE_KM:
            km[i_punto] = round(d / 1000, DECIMALES_KM)
            kv[i_punto] = plano["voltaje_kv"].iat[i_linea]
            tipo[i_punto] = plano["tipo"].iat[i_linea]
    return pd.DataFrame({"km": km, "kv": kv, "tipo": pd.Series(tipo, dtype=object)})


def _numero(x: float) -> float | None:
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)


def _texto(x: object) -> str | None:
    """pandas guarda los vacíos como NaN, que en JSON no es válido: se vuelve a None."""
    return x if isinstance(x, str) else None


def agregar_lineas(incendios: list[dict], lineas: gpd.GeoDataFrame | None) -> tuple[list[dict], dict]:
    """Suma `linea_electrica_km`, `linea_electrica_kv` y `linea_electrica_tipo` a cada incendio (copias).

    Devuelve los incendios y el bloque `lineas_electricas` del archivo. Sin líneas (`None`) no se agrega nada a los
    incendios y el bloque dice `disponible: false`: el front no debe mostrar nada, ni "sin líneas".
    Con líneas, un incendio sin ninguna a menos de TOPE_KM queda con `linea_electrica_km: null`.
    """
    nota = ("Líneas eléctricas conocidas de OpenStreetMap (colaborativo): no están todas, sobre todo las de "
            "distribución en zonas rurales. Que no aparezca una línea cerca no quiere decir que no exista.")
    if lineas is None:
        return incendios, {"disponible": False}
    cercana = linea_mas_cercana(np.array([i["lat"] for i in incendios]), np.array([i["lon"] for i in incendios]), lineas)
    salida = []
    for inc, (_, fila) in zip(incendios, cercana.iterrows()):
        kv = _numero(fila["kv"])
        salida.append({**inc, "linea_electrica_km": _numero(fila["km"]),
                       "linea_electrica_kv": None if kv is None else round(kv),
                       "linea_electrica_tipo": _texto(fila["tipo"])})
    bloque = {"disponible": True, "fuente": fuente_lineas(lineas["tipo"]), "tipos": sorted(set(lineas["tipo"])),
              "tope_km": TOPE_KM, "osm_al": lineas.attrs.get("osm_al"),
              "lineas": int(len(lineas)), "nota": nota}
    return salida, bloque


BUFFER_COMUNA_M = 2000.0  # se muestra un poco más allá del límite: una línea que pasa justo afuera también importa
SIMPLIFICAR_M = 20.0  # tolerancia de simplificación: a esa escala el trazado se ve igual y el archivo pesa mucho menos
DECIMALES_COORD = 4  # ~11 m
# El polígono de la comuna se simplifica antes de aplicar el margen: los de Patagonia tienen cientos de miles de
# vértices (Natales, 614 mil) y el buffer de 2 km tardaba minutos por comuna. Con 100 m el área de la zona cambia
# menos de 0,1 % (medido en Tortel y Natales) y el paso 17 baja de ~15 min a ~1-2 min.
SIMPLIFICAR_COMUNA_M = 100.0


def lineas_por_comuna(lineas: gpd.GeoDataFrame, comunas: gpd.GeoDataFrame) -> dict[str, dict]:
    """Líneas recortadas a cada comuna (con 2 km de margen) como GeoJSON FeatureCollection, solo comunas con líneas.

    `comunas` trae `region_id` (código de comuna) y su polígono. Cada línea sale con `tipo`, `kv` y `nombre`. El
    trazado se simplifica a ~20 m y las coordenadas se redondean a 4 decimales; el orden es determinista.
    """
    if len(lineas) == 0 or len(comunas) == 0:
        return {}
    ln = lineas.to_crs(CRS_METRICO).reset_index(drop=True)
    arbol = shapely.STRtree(ln.geometry.values)
    salida: dict[str, dict] = {}
    for rid, poligono in sorted(zip(comunas["region_id"].astype(str), comunas.to_crs(CRS_METRICO).geometry)):
        zona = poligono.simplify(SIMPLIFICAR_COMUNA_M, preserve_topology=True).buffer(BUFFER_COMUNA_M)
        features = []
        for i in sorted(arbol.query(zona, predicate="intersects")):
            recorte = ln.geometry.iat[i].intersection(zona)
            if recorte.is_empty:
                continue
            recorte = recorte.simplify(SIMPLIFICAR_M)
            piezas = list(recorte.geoms) if hasattr(recorte, "geoms") else [recorte]
            kv = _numero(ln["voltaje_kv"].iat[i])
            for pieza in piezas:
                if pieza.geom_type != "LineString" or pieza.is_empty:
                    continue
                g = gpd.GeoSeries([pieza], crs=CRS_METRICO).to_crs("EPSG:4326").iat[0]
                coords = [[round(x, DECIMALES_COORD), round(y, DECIMALES_COORD)] for x, y in g.coords]
                if len(coords) < 2:
                    continue
                features.append({"type": "Feature",
                                 "properties": {"tipo": ln["tipo"].iat[i], "kv": None if kv is None else round(kv),
                                                "nombre": _texto(ln["nombre"].iat[i])},
                                 "geometry": {"type": "LineString", "coordinates": coords}})
        if features:
            salida[rid] = {"type": "FeatureCollection", "features": features}
    return salida
