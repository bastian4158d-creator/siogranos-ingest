import logging
import os
import sys
from datetime import date, timedelta

from scraper import SiogranosScraper
from storage import GCSParquetStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


def _parse_date_env(key: str, default: date) -> date:
    val = os.environ.get(key)
    if not val:
        return default
    try:
        return date.fromisoformat(val)
    except ValueError:
        logger.warning("Valor inválido para %s: '%s', usando default %s", key, val, default)
        return default


def main():
    today = date.today()
    fecha_desde = _parse_date_env("FECHA_DESDE", today - timedelta(days=1))
    fecha_hasta = _parse_date_env("FECHA_HASTA", today)

    logger.info("=== Siogranos Scraper (simulación) iniciado ===")
    logger.info("Rango de fechas: %s → %s", fecha_desde, fecha_hasta)

    scraper = SiogranosScraper(fecha_desde=fecha_desde, fecha_hasta=fecha_hasta)
    df = scraper.extract()

    if df.empty:
        logger.warning("No hay datos para el rango solicitado. Finalizando.")
        sys.exit(0)

    storage = GCSParquetStorage()
    storage.write(df, partition_date=fecha_desde)

    logger.info("=== Proceso finalizado exitosamente. Filas: %d ===", len(df))


if __name__ == "__main__":
    main()
