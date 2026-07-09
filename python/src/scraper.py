import logging
from datetime import date, datetime
from io import BytesIO
from typing import Optional

import pandas as pd
import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

EXPORT_URL = "https://www.siogranos.com.ar/Consulta_publica/operaciones_informadas_exportar.aspx"

COLUMN_RENAME = {
    "fechaconcertacion":        "fecha_concertacion",
    "fechadeclaracion":         "fecha_declaracion",
    "fechaoperacion":           "fecha_declaracion",
    "operacion":                "operacion",
    "tipo":                     "tipo",
    "precio":                   "precio",
    "producto":                 "producto",
    "cantidad(tn)":             "cantidad_tn",
    "cantidadtn":               "cantidad_tn",
    "calidad":                  "calidad",
    "provincia":                "procedencia_pcia",
    "procedenciaprovincia":     "procedencia_pcia",
    "localidad":                "procedencia_localidad",
    "procedencialocalidad":     "procedencia_localidad",
    "precio/tnmonto":           "precio_tn_monto",
    "preciotn":                 "precio_tn_monto",
    "preciomonto":              "precio_tn_monto",
    "lugarentrega":             "lugar_entrega",
    "preciopuestoen":           "lugar_entrega",
    "fechaentregadesde":        "fecha_entrega_desde",
    "fechaentregahasta":        "fecha_entrega_hasta",
    "condiciondepago":          "condicion_pago",
    "moneda":                   "moneda",
    "esfinal":                  "es_final",
    "esdestinoFinal":           "es_final",
}


class SiogranosScraper:
    """
    Extrae operaciones informadas de SIOGRANOS usando el formulario
    'EXPORTAR OPERACIONES → GENERAR ARCHIVO'.

    URL: operaciones_informadas_exportar.aspx
    Mecanismo: ASP.NET form POST con __doPostBack('btn_generar_csv','')
    Límite: 180 días por request.
    """

    def __init__(self, fecha_desde: Optional[date] = None, fecha_hasta: Optional[date] = None):
        self.fecha_desde = fecha_desde or date.today()
        self.fecha_hasta = fecha_hasta or date.today()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": EXPORT_URL,
        })

    def _get_viewstate(self) -> dict:
        resp = self.session.get(EXPORT_URL, timeout=30, verify=False)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        vs = {}
        for field in ["__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"]:
            tag = soup.find("input", {"name": field})
            if tag:
                vs[field] = tag.get("value", "")
        logger.info("VIEWSTATE obtenido ✓")
        return vs

    def _build_payload(self, vs: dict) -> dict:
        fmt = "%d/%m/%Y"
        return {
            # ASP.NET hidden fields
            **vs,
            "__EVENTTARGET":   "btn_generar_csv",
            "__EVENTARGUMENT": "",

            # Fechas — nombres exactos del HTML
            "txtFechaOperacionDesde":    self.fecha_desde.strftime(fmt),
            "txtFechaOperacionHasta":    self.fecha_hasta.strftime(fmt),
            "txtFechaConcertacionDesde": self.fecha_desde.strftime(fmt),
            "txtFechaConcertacionHasta": self.fecha_hasta.strftime(fmt),

            # Dropdowns — vacío = TODOS
            "ddlOperacion":      "",
            "ddlTipo":           "",
            "ddlPrecio":         "",
            "ddlProducto":       "",
            "ddlCalidad":        "",
            "ddlProvincia":      "",
            "ddlLocalidad":      "",
            "ddlMoneda":         "",
            "ddlCondicionPago":  "",
            "ddlEsDestinoFinal": "",
            "ddlLugar":          "",

            # Inputs numéricos — vacío = sin filtro
            "txtCantidad":  "",
            "txtPrecioTN":  "",

            # Fechas de entrega — vacío = sin filtro
            "txtFechaEntregaDesde": "",
            "txtFechaEntregaHasta": "",
        }

    def _download(self) -> tuple[bytes, str]:
        vs = self._get_viewstate()
        payload = self._build_payload(vs)

        resp = self.session.post(EXPORT_URL, data=payload, timeout=120, verify=False)
        resp.raise_for_status()

        content_type = resp.headers.get("Content-Type", "")
        if "text/html" in content_type:
            # El servidor devolvió HTML → algo falló (mensaje de error en la página)
            soup = BeautifulSoup(resp.text, "html.parser")
            error_tag = soup.find(id="lblErrorMsg")
            error_msg = error_tag.get_text(strip=True) if error_tag else "sin detalle"
            raise RuntimeError(f"El servidor devolvió HTML en lugar de un archivo. Error: {error_msg}")

        logger.info(
            "Archivo descargado — Content-Type: %s — %s bytes",
            content_type,
            resp.headers.get("Content-Length", "?"),
        )
        return resp.content, content_type

    def _parse(self, content: bytes, content_type: str) -> pd.DataFrame:
        buf = BytesIO(content)

        # Detecta formato por magic bytes
        if content[:2] == b"PK":
            df = pd.read_excel(buf, engine="openpyxl")
        elif content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            df = pd.read_excel(buf, engine="xlrd")
        elif "utf-16" in content_type.lower() or content[:2] in (b"\xff\xfe", b"\xfe\xff"):
            # Siogranos etiqueta esto como "x-msexcel" pero es texto plano en UTF-16
            # sin BOM, así que hay que indicar el orden de bytes explícitamente
            encoding = "utf-16" if content[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le"
            df = pd.read_csv(buf, sep=None, engine="python", encoding=encoding)
        else:
            # CSV (con separador automático)
            df = pd.read_csv(buf, sep=None, engine="python", encoding="latin-1")

        return df

    def _normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        import re

        # Normaliza nombres de columnas
        # el fallback reemplaza cualquier caracter no alfanumerico por "_",
        # asi el nombre final es siempre un identificador valido para BigQuery/Parquet
        df.columns = [
            COLUMN_RENAME.get(
                re.sub(r"[\s/()\-.]", "", c).lower(),
                re.sub(r"[^\w]+", "_", c.strip()).lower()
            )
            for c in df.columns
        ]

        # Tipos fecha
        for col in ["fecha_concertacion", "fecha_declaracion", "fecha_entrega_desde", "fecha_entrega_hasta"]:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], dayfirst=True, errors="coerce").dt.date

        # Tipos numéricos
        for col in ["cantidad_tn", "precio_tn_monto"]:
            if col in df.columns:
                df[col] = (
                    df[col].astype(str)
                    .str.replace(".", "", regex=False)
                    .str.replace(",", ".", regex=False)
                    .str.replace(r"[^\d.]", "", regex=True)
                    .replace("", None)
                    .astype(float)
                )

        df["_ingestion_ts"] = datetime.utcnow()
        df["_source"]       = "siogranos"
        return df

    def extract(self) -> pd.DataFrame:
        logger.info("Extrayendo SIOGRANOS %s → %s", self.fecha_desde, self.fecha_hasta)
        content, content_type = self._download()
        df = self._parse(content, content_type)
        df = self._normalize(df)
        logger.info("Filas extraídas: %d | Columnas: %s", len(df), list(df.columns))
        return df
