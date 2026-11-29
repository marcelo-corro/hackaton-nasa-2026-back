"""Paso 17: líneas eléctricas conocidas recortadas por comuna → public/lineas/{region_id}.geojson (contrato 0.10).

Para que los bomberos de cada municipalidad vean el trazado eléctrico de su zona en el mapa y planifiquen con él.
Se corre DESPUÉS de 09_exportar.py y 11b_descargar_lineas.py, y ANTES de 10_publicar.py. Si no hay archivo de líneas
(Overpass falló) no escribe nada, saca `lineas` del manifest y termina bien: el front no muestra la capa.

Solo se escriben las comunas que tienen alguna línea; el manifest lista cuáles. Una comuna sin archivo significa
"OpenStreetMap no tiene líneas registradas ahí", NO "no hay líneas".

Uso:
    python scripts/17_exportar_lineas.py
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import geopandas as gpd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
sys.stdout.reconfigure(encoding="utf-8")
from firecal import config  # noqa: E402
from firecal.lineas_electricas import (  # noqa: E402
    BUFFER_COMUNA_M,
    SIMPLIFICAR_M,
    fuente_lineas,
    leer_lineas,
    lineas_por_comuna,
)

CARPETA = "lineas"
NOTA = ("Líneas eléctricas conocidas de OpenStreetMap (colaborativo): no están todas, sobre todo las de distribución "
        "en zonas rurales. Que no aparezca una línea no quiere decir que no exista. Confirma con la distribuidora.")


def main() -> int:
    publico = config.PUBLIC_DIR
    ruta_manifest = publico / "manifest.json"
    if not ruta_manifest.exists():
        print("Falta public/manifest.json: corre primero scripts/09_exportar.py.")
        return 1
    m = json.loads(ruta_manifest.read_text(encoding="utf-8"))
    destino = publico / CARPETA
    shutil.rmtree(destino, ignore_errors=True)
    m.pop("lineas", None)
    ruta_lineas = config.DATA_DIR / "raw" / "osm" / "lineas_electricas_cl.json"
    if not ruta_lineas.exists():
        ruta_manifest.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Sin líneas eléctricas descargadas: no se exporta la capa por comuna.")
        return 0
    lineas = leer_lineas(ruta_lineas)
    comunas = gpd.read_parquet(config.INTERIM_DIR / "comunas.parquet")
    por_comuna = lineas_por_comuna(lineas, comunas)
    destino.mkdir(parents=True, exist_ok=True)
    for rid, fc in por_comuna.items():
        (destino / f"{rid}.geojson").write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    m["lineas"] = {"disponible": True, "carpeta": f"{CARPETA}/", "comunas": sorted(por_comuna),
                   "fuente": fuente_lineas(lineas["tipo"]), "tipos": sorted(set(lineas["tipo"])),
                   "osm_al": lineas.attrs.get("osm_al"), "margen_m": BUFFER_COMUNA_M, "simplificado_m": SIMPLIFICAR_M,
                   "nota": NOTA}
    ruta_manifest.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    mb = sum(p.stat().st_size for p in destino.glob("*.geojson")) / 1e6
    print(f"{len(por_comuna)} de {len(comunas)} comunas con líneas conocidas; {mb:.1f} MB -> {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
