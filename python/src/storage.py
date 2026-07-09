import logging
import os
from datetime import date, datetime, timezone
from io import BytesIO

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import storage

logger = logging.getLogger(__name__)

# gs://bastian-raw-lab-bucket/operaciones_informadas/date=2026-07-04/hour=14/operaciones_informadas_0_20260704_143000.parquet
TABLA = "operaciones_informadas"


class GCSParquetStorage:
    """
    Escribe DataFrames como Parquet en GCS con partición Hive por momento de ingesta.

    Estructura resultante:
        gs://<bucket>/<tabla>/date=YYYY-MM-DD/hour=HH/<tabla>_0_YYYYMMDD_HHMMSS.parquet

    Variables de entorno requeridas:
        GCS_BUCKET           : nombre del bucket (ej: bastian-raw-lab-bucket)
        GOOGLE_CLOUD_PROJECT : proyecto GCP que paga la llamada (ej: bastian-process-lab)
    """

    def __init__(self):
        self.bucket_name = os.environ["GCS_BUCKET"]
        self.client = storage.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])
        self.bucket = self.client.bucket(self.bucket_name)

    def write(self, df: pd.DataFrame, partition_date: date) -> None:
        if df.empty:
            logger.warning("DataFrame vacío, no se escribe nada")
            return

        arrow_table = _df_to_arrow(df)

        # Partición Hive por momento de ingesta (no por fecha_concertacion del dato)
        now = datetime.now(timezone.utc)
        file_name = f"{TABLA}_0_{now.strftime('%Y%m%d_%H%M%S')}.parquet"
        gcs_path = (
            f"{TABLA}/"
            f"date={now.strftime('%Y-%m-%d')}/"
            f"hour={now.strftime('%H')}/"
            f"{file_name}"
        )

        buf = BytesIO()
        pq.write_table(
            arrow_table,
            buf,
            compression="snappy",
        )
        buf.seek(0)

        blob = self.bucket.blob(gcs_path)
        blob.upload_from_file(buf, content_type="application/octet-stream")

        logger.info(
            "Escrito gs://%s/%s (%d filas, %.1f KB)",
            self.bucket_name,
            gcs_path,
            len(df),
            buf.tell() / 1024,
        )


def _df_to_arrow(df: pd.DataFrame) -> pa.Table:
    df = df.copy()

    date_cols = ["fecha_concertacion", "fecha_declaracion", "fecha_entrega_desde", "fecha_entrega_hasta"]
    for col in date_cols:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.date

    float_cols = ["cantidad_tn", "precio_tn_monto"]
    for col in float_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # forzar tipo string explicito: sin esto, pandas puede inferir float
    # cuando el lote viene todo vacio, rompiendo el esquema entre archivos
    string_cols = ["calidad_adicional"]
    for col in string_cols:
        if col in df.columns:
            df[col] = df[col].astype("string").astype(object).where(df[col].notna(), None)

    return pa.Table.from_pandas(df, preserve_index=False)
