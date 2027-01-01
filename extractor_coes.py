"""Descarga del COES los días que faltan en el histórico de generación RER.

En cada ejecución compara el histórico con el calendario (desde FECHA_INICIO
hasta ayer, hora de Perú) y descarga solo los días faltantes. Si el COES
publica tarde o falla una descarga, el día se recupera en la siguiente ejecución.
"""
import io
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

BASE_URL = "https://www.coes.org.pe/portal/browser/download?url=Post%20Operaci%C3%B3n%2FReportes%2FIEOD"
CSV_FILE = "historico_generacion_rer.csv"
HOJA = "GENERACION RER"
FECHA_INICIO = date(2026, 1, 1)
# Si el último día guardado tiene más de estos días de atraso, la tarea marca error.
MAX_ATRASO_DIAS = 3

# El COES usa "Setiembre"; se prueba también "Septiembre" por si lo cambia.
MESES = {
    1: ["01_Enero"], 2: ["02_Febrero"], 3: ["03_Marzo"], 4: ["04_Abril"],
    5: ["05_Mayo"], 6: ["06_Junio"], 7: ["07_Julio"], 8: ["08_Agosto"],
    9: ["09_Setiembre", "09_Septiembre"], 10: ["10_Octubre"],
    11: ["11_Noviembre"], 12: ["12_Diciembre"],
}
INTERVALOS = [f"{m // 60:02d}:{m % 60:02d}" for m in range(30, 1441, 30)]


def ayer_peru():
    return (datetime.now(timezone.utc) - timedelta(hours=5)).date() - timedelta(days=1)


def construir_urls(fecha):
    return [
        f"{BASE_URL}%2F{fecha:%Y}%2F{carpeta}%2F{fecha:%d}%2FAnexoA_{fecha:%d%m}.xlsx"
        for carpeta in MESES[fecha.month]
    ]


def descargar_excel(fecha, intentos=2):
    """Devuelve el contenido del Excel, o None si no está disponible."""
    for url in construir_urls(fecha):
        for intento in range(intentos):
            try:
                res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
                # Un .xlsx real es un ZIP y empieza con "PK"; una página de error no.
                if res.status_code == 200 and res.content.startswith(b"PK"):
                    return res.content
                break
            except requests.RequestException as e:
                print(f"  Error de conexión ({intento + 1}/{intentos}): {e}")
                time.sleep(3)
    return None


def procesar_excel(contenido, fecha):
    df_raw = pd.read_excel(io.BytesIO(contenido), sheet_name=HOJA, header=None, engine="openpyxl")

    # Fila 7: nombres de las centrales. Filas 8 a 55: 48 valores cada 30 minutos.
    columnas = {}
    for i, nombre in enumerate(df_raw.iloc[6]):
        nombre = str(nombre).strip() if pd.notna(nombre) else ""
        if nombre.startswith(("C.E.", "CE ", "C.S.", "CS ")):
            columnas.setdefault(nombre, i)
    if not columnas:
        raise ValueError("no se encontraron centrales C.E. / C.S. en la fila 7")

    datos = df_raw.iloc[7:55]
    if len(datos) != 48:
        raise ValueError(f"se esperaban 48 intervalos y hay {len(datos)}")

    df = pd.DataFrame({"Fecha": [fecha.isoformat()] * 48, "Intervalo": INTERVALOS})
    for nombre, i in columnas.items():
        df[nombre] = pd.to_numeric(datos[i], errors="coerce").values
    if df.drop(columns=["Fecha", "Intervalo"]).abs().sum().sum() == 0:
        raise ValueError("el archivo no tiene datos de generación")
    return df


def main():
    historico = pd.read_csv(CSV_FILE) if os.path.exists(CSV_FILE) else None
    existentes = set(historico["Fecha"]) if historico is not None else set()

    ayer = ayer_peru()
    dias = [FECHA_INICIO + timedelta(days=n) for n in range((ayer - FECHA_INICIO).days + 1)]
    faltantes = [d for d in dias if d.isoformat() not in existentes]
    print(f"Días por recuperar: {len(faltantes)}")

    nuevos, fallidos = [], []
    for d in faltantes:
        contenido = descargar_excel(d)
        if contenido is None:
            print(f"{d}: no disponible en el COES")
            fallidos.append(d)
            continue
        try:
            nuevos.append(procesar_excel(contenido, d))
            print(f"{d}: OK")
        except Exception as e:
            print(f"{d}: archivo no válido ({e})")
            fallidos.append(d)

    if nuevos:
        partes = ([historico] if historico is not None else []) + nuevos
        historico = pd.concat(partes, ignore_index=True)
        historico = historico.sort_values(["Fecha", "Intervalo"], kind="stable")
        historico.to_csv(CSV_FILE, index=False, encoding="utf-8")
    print(f"Días agregados: {len(nuevos)}")

    if fallidos:
        print("::warning::No se pudieron obtener: " + ", ".join(map(str, fallidos)))
    if historico is None:
        print("::error::No hay ningún dato en el histórico")
        return 1
    ultimo = date.fromisoformat(historico["Fecha"].max())
    if (ayer - ultimo).days > MAX_ATRASO_DIAS:
        print(f"::error::El histórico está atrasado: el último día guardado es {ultimo}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
