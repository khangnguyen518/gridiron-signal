"""Shared BigQuery load helper, following the same Parquet-load pattern as
portfolio_workflow.py's warehouse_setup (portfolio/portfolio_workflow.py:775-792):
write to Parquet first so BigQuery reads the real inferred schema rather than
guessing from a JSON/CSV sample, then load with WRITE_TRUNCATE."""

import tempfile
from pathlib import Path

import polars as pl
from google.cloud import bigquery

RAW_DATASET = "ff_raw"


def load_dataframe(df: pl.DataFrame, table_name: str, append: bool = False) -> int:
    """Loads df into `{project}.ff_raw.{table_name}`. Replaces the table's
    contents by default; pass append=True to add rows without clearing what's
    already there (used when backfilling one season at a time so an earlier
    season's rows aren't wiped by a later season's load). Returns the row
    count written.

    A 0-row DataFrame has no columns for Parquet to infer a schema from,
    which BigQuery's load job rejects outright -- happens for real when
    backfilling the in-progress current season's *actual stats* before any
    games have been played (the /stats endpoint legitimately returns
    nothing yet). Skip the load rather than crash; there's nothing to write."""
    if df.height == 0:
        print(f"[bq_helpers] {table_name}: 0 rows, skipping load")
        return 0
    bq = bigquery.Client()
    dataset_id = f"{bq.project}.{RAW_DATASET}"
    bq.create_dataset(dataset_id, exists_ok=True)
    table_id = f"{dataset_id}.{table_name}"

    with tempfile.TemporaryDirectory() as tmp:
        parquet_path = Path(tmp) / "raw.parquet"
        df.write_parquet(parquet_path)
        with open(parquet_path, "rb") as f:
            load_job = bq.load_table_from_file(
                f, table_id,
                job_config=bigquery.LoadJobConfig(
                    source_format=bigquery.SourceFormat.PARQUET,
                    write_disposition="WRITE_APPEND" if append else "WRITE_TRUNCATE",
                ),
            )
        load_job.result()
    return df.height


def delete_season_rows(table_name: str, season: int) -> None:
    """Deletes existing rows for one season before an append-mode reload, so
    re-running a backfill/update for a season you've already loaded doesn't
    duplicate rows."""
    bq = bigquery.Client()
    table_id = f"{bq.project}.{RAW_DATASET}.{table_name}"
    try:
        bq.get_table(table_id)
    except Exception:
        return  # table doesn't exist yet -- nothing to delete
    bq.query(f"DELETE FROM `{table_id}` WHERE season = {season}").result()
