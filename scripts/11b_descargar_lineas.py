"""Paso 11b: descarga las líneas eléctricas de Chile (OpenStreetMap, ODbL) → data/raw/osm/lineas_electricas_cl.json.

Sirven para decir, en cada incendio activo, a qué distancia queda la línea eléctrica conocida más cercana
(firecal.lineas_electricas, usado por 15_exportar_avance.py).

- Por defecto solo `power=line` (transmisión y subtransmisión, ~27.000 km en OSM). `--incluir-distribucion` suma
  `power=minor_line`: es mucho más grande y la consulta a Overpass puede demorar o cortarse.
- Cambian poco: si el archivo tiene menos de 30 días no se vuelve a bajar (`--forzar` lo obliga).
- NO es un paso crítico: si Overpass falla, se avisa y la actualización diaria sigue sin ese dato (con el archivo
  anterior, si existe). Termina siempre con código 0.

Uso:
    python scripts/11b_descargar_lineas.py
    python scripts/11b_descargar_lineas.py --incluir-distribucion --forzar
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
sys.stdout.reconfigure(encoding="utf-8")
from firecal import config  # noqa: E402

DESTINO = config.DATA_DIR / "raw" / "osm" / "lineas_electricas_cl.json"
REGISTRO = config.DATA_DIR / "raw" / "registro_descargas.csv"
CAMPOS_REGISTRO = ["fecha_utc", "fuente", "url", "archivo", "bytes", "sha256", "estado"]
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
DIAS_VIGENTE = 30


def consulta(incluir_distribucion: bool) -> str:
    clases = "line|minor_line" if incluir_distribucion else "line"
    return (f'[out:json][timeout:900];area["ISO3166-1"="CL"][admin_level=2]->.c;'
            f'way["power"~"^({clases})$"](area.c);out geom;')


def vigente() -> bool:
    return DESTINO.exists() and DESTINO.stat().st_size > 0 and (time.time() - DESTINO.stat().st_mtime) < DIAS_VIGENTE * 86400


def anotar(estado: str, url: str) -> None:
    nuevo = not REGISTRO.exists()
    REGISTRO.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(DESTINO.read_bytes()).hexdigest()
    with REGISTRO.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_REGISTRO)
        if nuevo:
            w.writeheader()
        w.writerow({"fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "fuente": "OpenStreetMap vía Overpass API (ODbL): líneas eléctricas", "url": url,
                    "archivo": DESTINO.name, "bytes": DESTINO.stat().st_size, "sha256": h, "estado": estado})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--incluir-distribucion", action="store_true", help="suma power=minor_line (mucho más grande)")
    parser.add_argument("--forzar", action="store_true", help="baja aunque el archivo tenga menos de 30 días")
    args = parser.parse_args()
    if vigente() and not args.forzar:
        print(f"Líneas eléctricas: el archivo tiene menos de {DIAS_VIGENTE} días, no se vuelve a bajar.")
        return 0
    q = consulta(args.incluir_distribucion)
    try:
        sesion = requests.Session()
        sesion.headers["User-Agent"] = "firecal/0.1 (descarga de datos publicos)"
        r = sesion.post(OVERPASS_URL, data={"data": q}, timeout=1800)
        r.raise_for_status()
        datos = r.json()
        if not datos.get("elements"):
            raise IOError(f"Overpass no devolvió líneas: {str(datos.get('remark', ''))[:200]}")
    except Exception as e:  # paso opcional: nunca debe impedir la actualización diaria
        print(f"AVISO: no se pudieron bajar las líneas eléctricas ({type(e).__name__}: {e}). "
              + ("Se usa el archivo anterior." if DESTINO.exists() else "Los incendios saldrán sin ese dato."))
        return 0
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    DESTINO.write_bytes(r.content)
    estado = f"descargado ({len(datos['elements']):,} líneas; OSM al {datos['osm3s']['timestamp_osm_base']})"
    anotar(estado, f"{OVERPASS_URL} :: {q}")
    print(f"Líneas eléctricas: {estado} → {DESTINO} ({DESTINO.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
