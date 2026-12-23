"""Incremental Biometric Sync (ETL) from Garmin to BigQuery."""

import logging
import os
import re
import statistics
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from string import Template
from typing import Any

import google.cloud.bigquery as bigquery
import google.cloud.storage as storage
import pandas as pd
from garmin_training_toolkit_sdk.extractors import get_training_status
from garmin_training_toolkit_sdk.extractors.activities import (
    get_activity_hr_zones,
    get_activity_splits,
)
from garmin_training_toolkit_sdk.extractors.biometrics import get_body_composition

from src.utils.config import setup_environment

# Initialize environment
setup_environment()

# Configure logging
log = logging.getLogger(__name__)

# Constants
PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT")
BUCKET_NAME = os.getenv("DATALAKE_BUCKET")
DATASET_NAME = os.getenv("DATASET_NAME", "biometric_data_dev")

if not PROJECT_ID or not BUCKET_NAME:
    log.warning(
        "GOOGLE_CLOUD_PROJECT or DATALAKE_BUCKET not set. Cloud ETL requires these variables."
    )

_SQL_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BQ_IDENT_PART_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def _validate_sql_identifier(name: str, label: str = "identifier") -> str:
    if not name or not _SQL_IDENT_RE.fullmatch(name):
        raise ValueError(f"Invalid SQL {label}: {name!r}")
    return name


def _safe_bq_table_id(project_id: str | None, dataset_id: str | None, table_name: str) -> str:
    if not project_id or not _BQ_IDENT_PART_RE.fullmatch(project_id):
        raise ValueError(f"Invalid BigQuery project_id: {project_id!r}")
    if not dataset_id or not _BQ_IDENT_PART_RE.fullmatch(dataset_id):
        raise ValueError(f"Invalid BigQuery dataset_id: {dataset_id!r}")
    tbl = _validate_sql_identifier(table_name, "table_name")
    return f"{project_id}.{dataset_id}.{tbl}"


_MIN_VALID_EPOCH_SECONDS = 946_684_800  # 2000-01-01T00:00:00Z
_MAX_FUTURE_OFFSET_SECONDS = 86_400 * 365 * 2  # +2 years sanity cap


def _to_duckdb_param(val: Any) -> Any:
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime()
    if hasattr(val, "item"):
        return val.item()
    return val


def _parse_last_sync_value(value: Any) -> pd.Timestamp | None:
    """Parses a BigQuery MAX(date) result into a Timestamp (treating numeric epochs as seconds)."""
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return pd.to_datetime(value, unit="s")
    return pd.to_datetime(value)


def _series_to_epoch_seconds(
    series: pd.Series,
    *,
    col_name: str,
    table_name: str,
) -> pd.Series:
    """Converts datetime/string/numeric series to Unix epoch seconds independent of pandas unit.

    Pandas 3.x defaults to datetime64[us] instead of datetime64[ns], so dividing raw int64
    by 10**9 silently shifts dates into 1970. Using Timedelta floor division works for s/ms/us/ns.
    """
    if pd.api.types.is_bool_dtype(series):
        raise ValueError(
            f"Boolean column cannot be converted to epoch seconds: {table_name}.{col_name}"
        )

    if pd.api.types.is_numeric_dtype(series):
        epoch = pd.to_numeric(series, errors="coerce").round().astype("Int64")
    else:
        dt = pd.to_datetime(series, errors="coerce", utc=True)
        delta_s = (dt - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta("1s")
        epoch = pd.Series(delta_s, index=series.index, dtype="Int64")

    max_valid_epoch = int(datetime.now(UTC).timestamp()) + _MAX_FUTURE_OFFSET_SECONDS
    valid_vals = epoch.dropna()
    bad_vals = valid_vals[(valid_vals < _MIN_VALID_EPOCH_SECONDS) | (valid_vals > max_valid_epoch)]
    if not bad_vals.empty:
        sample = [int(v) for v in bad_vals.head(5).tolist()]
        raise ValueError(
            f"Refusing to write out-of-range Unix epoch seconds {sample} for "
            f"{table_name}.{col_name}. Check datetime resolution/unit conversion."
        )
    return epoch


def get_last_sync_date(table_name: str, user_id: str | None = None) -> pd.Timestamp | None:
    """Queries BigQuery or local DuckDB to find the latest date stored in a table."""
    safe_table = _validate_sql_identifier(table_name, "table_name")
    if os.getenv("STORAGE_MODE") == "local":
        try:
            from src.storage.factory import get_storage_engine

            engine = get_storage_engine(mode="local")
            duckdb_path = getattr(
                engine, "duckdb_path", os.getenv("LOCAL_DUCKDB_PATH", "/app/data/biometric.duckdb")
            )
            import duckdb

            conn = duckdb.connect(duckdb_path)
            try:
                row_cnt = conn.execute(
                    "SELECT count(*) FROM information_schema.tables WHERE table_name = ?",
                    [safe_table],
                ).fetchone()
                exists = bool(row_cnt and row_cnt[0] > 0)
                if exists:
                    describe_sql = Template("DESCRIBE $table").substitute(table=safe_table)
                    cols = [c[0].lower() for c in conn.execute(describe_sql).fetchall()]
                    date_col = (
                        "date"
                        if "date" in cols
                        else ("start_time" if "start_time" in cols else None)
                    )
                    if date_col:
                        if user_id and "user_id" in cols:
                            max_sql = Template(
                                "SELECT MAX($col) FROM $table WHERE user_id = ?"
                            ).substitute(col=date_col, table=safe_table)
                            res = conn.execute(max_sql, [user_id]).fetchone()
                        else:
                            max_sql = Template("SELECT MAX($col) FROM $table").substitute(
                                col=date_col, table=safe_table
                            )
                            res = conn.execute(max_sql).fetchone()
                        if res and res[0]:
                            return pd.to_datetime(res[0])
            finally:
                conn.close()
        except Exception as e:
            log.debug(f"Could not query local DuckDB last sync date for {safe_table}: {e}")
        return None

    if not PROJECT_ID:
        return None

    client = bigquery.Client(project=PROJECT_ID)
    table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, safe_table)
    try:
        query_params: list[bigquery.ScalarQueryParameter] = []
        if user_id:
            query = Template(
                "SELECT MAX(date) as last_date FROM `$table_id` WHERE user_id = @user_id"
            ).substitute(table_id=table_id)
            query_params.append(bigquery.ScalarQueryParameter("user_id", "STRING", user_id))
        else:
            query = Template("SELECT MAX(date) as last_date FROM `$table_id`").substitute(
                table_id=table_id
            )

        job_config = bigquery.QueryJobConfig(query_parameters=query_params)
        results = client.query(query, job_config=job_config).result()
        row = next(results)
        if row.last_date is not None:
            return _parse_last_sync_value(row.last_date)
    except Exception:
        log.info(f"Table {safe_table} not found or empty (user: {user_id}). Starting from scratch.")
    return None


def _upsert_to_local_storage(
    df: pd.DataFrame,
    table_name: str,
    unique_key: str | list[str] = "date",
    user_id: str | None = None,
) -> None:
    """Stores DataFrame into local DuckDB and canonical LocalStorageEngine entities."""
    if df.empty:
        return

    import uuid

    import duckdb

    from src.storage.factory import get_storage_engine

    if user_id and "user_id" not in df.columns:
        df = df.copy()
        df["user_id"] = user_id

    engine = get_storage_engine(mode="local")
    duckdb_path = getattr(
        engine, "duckdb_path", os.getenv("LOCAL_DUCKDB_PATH", "/app/data/biometric.duckdb")
    )

    safe_table = _validate_sql_identifier(table_name, "table_name")
    conn = duckdb.connect(duckdb_path)
    try:
        conn.register("_temp_incoming", df)
        row_cnt = conn.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [safe_table]
        ).fetchone()
        exists = bool(row_cnt and row_cnt[0] > 0)
        if not exists:
            create_sql = Template("CREATE TABLE $table AS SELECT * FROM _temp_incoming").substitute(
                table=safe_table
            )
            conn.execute(create_sql)
            log.info(f"Created local DuckDB table '{safe_table}' with {len(df)} rows.")
        else:
            describe_sql = Template("DESCRIBE $table").substitute(table=safe_table)
            existing_cols = [c[0].lower() for c in conn.execute(describe_sql).fetchall()]
            keys = [unique_key] if isinstance(unique_key, str) else list(unique_key)
            key_cols = [
                _validate_sql_identifier(k, "column")
                for k in keys
                if k.lower() in existing_cols and k in df.columns
            ]

            if key_cols:
                clause_entries: list[tuple[str, list[Any]]] = []
                for _, row in df.iterrows():
                    parts: list[str] = []
                    row_params: list[Any] = []
                    for k in key_cols:
                        val = row[k]
                        if pd.isna(val):
                            continue
                        parts.append(f"{k} = ?")
                        row_params.append(_to_duckdb_param(val))
                    if user_id and "user_id" in existing_cols:
                        parts.append("user_id = ?")
                        row_params.append(user_id)
                    if parts:
                        clause_entries.append((f"({' AND '.join(parts)})", row_params))
                for i in range(0, len(clause_entries), 500):
                    batch = clause_entries[i : i + 500]
                    batch_clauses = [entry[0] for entry in batch]
                    batch_params: list[Any] = [p for entry in batch for p in entry[1]]
                    del_sql = Template("DELETE FROM $table WHERE $where_clause").substitute(
                        table=safe_table,
                        where_clause=" OR ".join(batch_clauses),
                    )
                    try:
                        conn.execute(del_sql, batch_params)
                    except Exception as e:
                        log.debug(f"DuckDB delete before upsert failed: {e}")

            matching_cols = [
                _validate_sql_identifier(str(c), "column")
                for c in df.columns
                if str(c).lower() in existing_cols
            ]
            if matching_cols:
                cols_str = ", ".join(matching_cols)
                insert_sql = Template(
                    "INSERT INTO $table ($cols) SELECT $cols FROM _temp_incoming"
                ).substitute(table=safe_table, cols=cols_str)
                conn.execute(insert_sql)
    except Exception as e:
        log.warning(f"DuckDB local sync warning for {safe_table}: {e}")
    finally:
        conn.close()

    # Update canonical tables for Dashboard
    try:
        if table_name == "recent_activities":
            activities_to_insert = []
            for _, row in df.iterrows():
                act_dict = {
                    "activity_id": str(row.get("id") or row.get("activity_id") or uuid.uuid4()),
                    "activity_name": str(row.get("name") or row.get("activity_name") or "Activity"),
                    "activity_type": str(row.get("type") or row.get("activity_type") or "running"),
                    "start_time": str(
                        row.get("date") or row.get("start_time") or datetime.now(UTC).isoformat()
                    ),
                    "duration_seconds": float(
                        row.get("moving_duration_sec")
                        or row.get("duration_sec")
                        or row.get("duration_seconds")
                        or 0.0
                    ),
                    "distance_meters": float(
                        row.get("distance_m") or row.get("distance_meters") or 0.0
                    ),
                    "avg_heart_rate": float(row.get("avg_hr") or row.get("avg_heart_rate") or 0.0)
                    if pd.notna(row.get("avg_hr") or row.get("avg_heart_rate"))
                    else None,
                    "max_heart_rate": float(row.get("max_hr") or row.get("max_heart_rate") or 0.0)
                    if pd.notna(row.get("max_hr") or row.get("max_heart_rate"))
                    else None,
                    "aerobic_training_effect": float(row.get("aerobic_training_effect") or 0.0)
                    if pd.notna(row.get("aerobic_training_effect"))
                    else None,
                    "anaerobic_training_effect": float(row.get("anaerobic_training_effect") or 0.0)
                    if pd.notna(row.get("anaerobic_training_effect"))
                    else None,
                    "trimp": float(row.get("trimp") or 0.0) if pd.notna(row.get("trimp")) else None,
                    "summary": row.get("summary") or {},
                }
                activities_to_insert.append(act_dict)
            if activities_to_insert:
                engine.insert_activities(user_id or "default_user", activities_to_insert)
                log.info(
                    f"✅ Synced {len(activities_to_insert)} activities into LocalStorageEngine."
                )

        elif table_name in ("daily_physiology", "hrv_history", "sleep_history"):
            phys_records = []
            for _, row in df.iterrows():
                d_str = str(row.get("date"))[:10]
                rec = {
                    "date": d_str,
                    "resting_heart_rate": int(row["resting_heart_rate"])
                    if "resting_heart_rate" in row and pd.notna(row["resting_heart_rate"])
                    else None,
                    "hrv_sdnn": float(row["hrv_sdnn"])
                    if "hrv_sdnn" in row and pd.notna(row["hrv_sdnn"])
                    else None,
                    "hrv_rmssd": float(row["hrv_rmssd"])
                    if "hrv_rmssd" in row and pd.notna(row["hrv_rmssd"])
                    else (
                        float(row["avg_hrv"])
                        if "avg_hrv" in row and pd.notna(row["avg_hrv"])
                        else None
                    ),
                    "body_battery_max": int(row["body_battery_max"])
                    if "body_battery_max" in row and pd.notna(row["body_battery_max"])
                    else None,
                    "body_battery_min": int(row["body_battery_min"])
                    if "body_battery_min" in row and pd.notna(row["body_battery_min"])
                    else None,
                    "stress_avg": int(row["stress_avg"])
                    if "stress_avg" in row and pd.notna(row["stress_avg"])
                    else None,
                    "sleep_duration_seconds": float(row["duration_sec"])
                    if "duration_sec" in row and pd.notna(row["duration_sec"])
                    else None,
                    "sleep_score": int(row["quality"])
                    if "quality" in row and pd.notna(row["quality"])
                    else None,
                    "body_battery_charged_sleep": int(row["body_battery_charged_sleep"])
                    if "body_battery_charged_sleep" in row
                    and pd.notna(row["body_battery_charged_sleep"])
                    else None,
                }
                phys_records.append(rec)
            if phys_records:
                engine.insert_daily_physiology(user_id or "default_user", phys_records)
                log.info(
                    f"✅ Synced {len(phys_records)} {table_name} records into LocalStorageEngine."
                )
    except Exception as e:
        log.warning(f"Could not map {table_name} to LocalStorageEngine canonical tables: {e}")


def upsert_to_bq(
    df: pd.DataFrame,
    table_name: str,
    unique_key: str | list[str] = "date",
    user_id: str | None = None,
) -> None:
    if df.empty:
        return
    if user_id:
        df["user_id"] = user_id
    if os.getenv("STORAGE_MODE") == "local":
        _upsert_to_local_storage(df, table_name, unique_key=unique_key, user_id=user_id)
        return
    """Performs an atomic UPSERT in BigQuery.

    Automatically aligns DataFrame types with target table schema.
    Supports single or composite unique keys.

    Args:
        df: DataFrame containing the data to upload.
        table_name: Target BigQuery table name.
        unique_key: Column name or list of column names used as unique identifier for merging.
        user_id: Optional user ID to add to each row.
    """
    if df.empty:
        return

    # Add user_id to the dataframe before uploading
    if user_id:
        df["user_id"] = user_id

    safe_table = _validate_sql_identifier(table_name, "table_name")
    client = bigquery.Client(project=PROJECT_ID)
    target_table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, safe_table)

    # 0. Align types with target table to avoid schema mismatches
    try:
        target_table = client.get_table(target_table_id)
        target_schema = {f.name: f.field_type for f in target_table.schema}

        for col in df.columns:
            if col in target_schema:
                bqt = target_schema[col]
                if bqt in ("INTEGER", "INT64"):
                    if col == "date" or col.endswith("_at"):
                        df[col] = _series_to_epoch_seconds(
                            df[col], col_name=col, table_name=table_name
                        )
                    else:
                        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
                elif bqt in ("FLOAT", "FLOAT64"):
                    df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
                elif bqt == "STRING":
                    df[col] = df[col].astype(str).replace("None", None).replace("nan", None)
                elif bqt == "DATETIME":
                    # BigQuery DATETIME does not support timezones. Strip if present.
                    df[col] = pd.to_datetime(df[col], errors="coerce").dt.tz_localize(None)
                elif bqt == "TIMESTAMP":
                    df[col] = pd.to_datetime(df[col], errors="coerce", utc=True)
                elif bqt == "DATE":
                    df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
                elif bqt in ("BOOLEAN", "BOOL"):
                    df[col] = df[col].astype(bool)
    except Exception as e:
        log.warning(f"Could not align types for {table_name} (might be a new table): {e}")

    staging_table_name = f"{safe_table}_staging_{int(datetime.now().timestamp())}"
    staging_table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, staging_table_name)

    try:
        # 1. Load data to staging table
        job_config = bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE")
        client.load_table_from_dataframe(df, staging_table_id, job_config=job_config).result()

        # 2. Sync Schema (Add missing columns to target table)
        staging_table = client.get_table(staging_table_id)
        try:
            target_table = client.get_table(target_table_id)
            target_fields = {f.name for f in target_table.schema}
            missing_fields = [f for f in staging_table.schema if f.name not in target_fields]

            if missing_fields:
                log.info(
                    f"Updating schema for {table_name}: adding fields {[f.name for f in missing_fields]} (user: {user_id})."
                )
                new_schema = list(target_table.schema) + missing_fields
                target_table.schema = new_schema
                client.update_table(target_table, ["schema"])
        except Exception as e:
            log.warning(f"Schema sync for {table_name} failed: {e}. Attempting MERGE anyway.")

        # 3. Perform MERGE
        cols = [_validate_sql_identifier(field.name, "column") for field in staging_table.schema]
        raw_keys = [unique_key] if isinstance(unique_key, str) else list(unique_key)
        keys = [_validate_sql_identifier(k, "key") for k in raw_keys]
        exclude_update_keys = set(keys + ["user_id"])

        # Fetch target schema map
        target_table = client.get_table(target_table_id)
        target_schema_map = {f.name: f.field_type for f in target_table.schema}

        update_clauses = []
        insert_exprs = []
        for c in cols:
            bqt = target_schema_map.get(c, "STRING")
            if bqt == "TIMESTAMP":
                expr = f"SAFE_CAST(S.`{c}` AS TIMESTAMP)"
            elif bqt in ("FLOAT", "FLOAT64"):
                expr = f"SAFE_CAST(S.`{c}` AS FLOAT64)"
            elif bqt in ("INTEGER", "INT64"):
                expr = f"SAFE_CAST(S.`{c}` AS INT64)"
            elif bqt in ("BOOLEAN", "BOOL"):
                expr = f"SAFE_CAST(S.`{c}` AS BOOL)"
            else:
                expr = f"S.`{c}`"

            if c not in exclude_update_keys:
                update_clauses.append(f"T.`{c}` = {expr}")
            insert_exprs.append(expr)

        update_set = ", ".join(update_clauses)
        insert_cols = ", ".join([f"`{c}`" for c in cols])
        insert_values = ", ".join(insert_exprs)

        on_conditions = [f"T.`{k}` = S.`{k}`" for k in keys]
        if user_id and "user_id" not in keys:
            on_conditions.append("T.`user_id` = S.`user_id`")
        on_clause = " AND ".join(on_conditions)

        merge_query = Template("""
            MERGE `$target_table_id` T
            USING `$staging_table_id` S
            ON $on_clause
            WHEN MATCHED THEN
                UPDATE SET $update_set
            WHEN NOT MATCHED THEN
                INSERT ($insert_cols) VALUES ($insert_values)
        """).substitute(
            target_table_id=target_table_id,
            staging_table_id=staging_table_id,
            on_clause=on_clause,
            update_set=update_set,
            insert_cols=insert_cols,
            insert_values=insert_values,
        )

        client.query(merge_query).result()
        log.info(
            f"Successfully merged {len(df)} rows into {table_name} using key(s) '{keys}' (user: {user_id})."
        )
    finally:
        client.delete_table(staging_table_id, not_found_ok=True)


def _filter_new_telemetry_rows(
    df_telemetry: pd.DataFrame,
    user_id: str | None = None,
) -> pd.DataFrame:
    """Drops rows whose activity_id already exists in latest_activity_telemetry.

    Prevents duplicate rows when manual syncs run with days_back=7 and use WRITE_APPEND.
    """
    if df_telemetry.empty or "activity_id" not in df_telemetry.columns:
        return df_telemetry

    candidate_ids = sorted({str(aid) for aid in df_telemetry["activity_id"].dropna().tolist()})
    if not candidate_ids:
        return df_telemetry

    existing_ids: set[str] = set()
    if os.getenv("STORAGE_MODE") == "local":
        try:
            import duckdb

            from src.storage.factory import get_storage_engine

            engine = get_storage_engine(mode="local")
            duckdb_path = getattr(
                engine, "duckdb_path", os.getenv("LOCAL_DUCKDB_PATH", "/app/data/biometric.duckdb")
            )
            conn = duckdb.connect(duckdb_path)
            try:
                row_cnt = conn.execute(
                    "SELECT count(*) FROM information_schema.tables WHERE table_name = ?",
                    ["latest_activity_telemetry"],
                ).fetchone()
                if row_cnt and row_cnt[0] > 0:
                    cols = [
                        c[0].lower()
                        for c in conn.execute("DESCRIBE latest_activity_telemetry").fetchall()
                    ]
                    placeholders = ", ".join(["?"] * len(candidate_ids))
                    params: list[Any] = list(candidate_ids)
                    sql = (
                        "SELECT DISTINCT CAST(activity_id AS VARCHAR) "
                        f"FROM latest_activity_telemetry WHERE CAST(activity_id AS VARCHAR) IN ({placeholders})"
                    )
                    if user_id and "user_id" in cols:
                        sql += " AND user_id = ?"
                        params.append(user_id)
                    existing_ids = {str(r[0]) for r in conn.execute(sql, params).fetchall()}
            finally:
                conn.close()
        except Exception as e:
            log.debug(f"Could not check existing local telemetry IDs: {e}")
            return df_telemetry
    elif PROJECT_ID:
        try:
            bq_client = bigquery.Client(project=PROJECT_ID)
            table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, "latest_activity_telemetry")
            query_params: list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter] = [
                bigquery.ArrayQueryParameter("activity_ids", "STRING", candidate_ids),
            ]
            where_clause = "CAST(activity_id AS STRING) IN UNNEST(@activity_ids)"
            if user_id:
                where_clause += " AND user_id = @user_id"
                query_params.append(bigquery.ScalarQueryParameter("user_id", "STRING", user_id))
            query = Template(
                "SELECT DISTINCT CAST(activity_id AS STRING) AS activity_id "
                "FROM `$table_id` WHERE $where_clause"
            ).substitute(table_id=table_id, where_clause=where_clause)
            job_config = bigquery.QueryJobConfig(query_parameters=query_params)
            existing_ids = {
                str(r.activity_id) for r in bq_client.query(query, job_config=job_config).result()
            }
        except Exception as e:
            log.warning(
                f"Could not check existing BigQuery telemetry IDs (proceeding with append): {e}"
            )
            return df_telemetry

    if not existing_ids:
        return df_telemetry

    filtered = df_telemetry[~df_telemetry["activity_id"].astype(str).isin(existing_ids)].copy()
    skipped_count = len(existing_ids)
    log.info(
        f"Skipped duplicate telemetry append for {skipped_count} already-synced activity(ies): "
        f"{sorted(existing_ids)} (user: {user_id})."
    )
    return filtered


def upload_to_bq(
    df: pd.DataFrame,
    table_name: str,
    folder_name: str,
    mode: str = "WRITE_APPEND",
    user_id: str | None = None,
) -> None:
    """Uploads data to a native BigQuery table.

    Also archives a copy to GCS as Parquet.

    Args:
        df: DataFrame containing the data to upload.
        table_name: Target BigQuery table name.
        folder_name: Folder name for GCS archival.
        mode: BigQuery write disposition (e.g., 'WRITE_APPEND').
        user_id: Optional user ID to add to each row.
    """
    if df.empty:
        return

    # Add user_id to the dataframe before uploading
    if user_id:
        df["user_id"] = user_id

    if os.getenv("STORAGE_MODE") == "local":
        _upsert_to_local_storage(df, table_name, user_id=user_id)
        return

    client = bigquery.Client(project=PROJECT_ID)
    table_id = f"{PROJECT_ID}.{DATASET_NAME}.{table_name}"

    job_config = bigquery.LoadJobConfig(write_disposition=mode)

    if mode == "WRITE_APPEND":
        job_config.schema_update_options = [
            bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION,
            bigquery.SchemaUpdateOption.ALLOW_FIELD_RELAXATION,
        ]

    job = client.load_table_from_dataframe(df, table_id, job_config=job_config)
    job.result()

    # Archive to GCS as Parquet for audit
    try:
        local_path = Path(tempfile.gettempdir()) / f"{table_name}.parquet"
        df.to_parquet(local_path, engine="pyarrow", index=False)
        gcs_client = storage.Client(project=PROJECT_ID)
        bucket = gcs_client.bucket(BUCKET_NAME)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = f"_{user_id}" if user_id else ""
        blob_path = f"archive/{folder_name}/{table_name}{suffix}_{timestamp}.parquet"
        bucket.blob(blob_path).upload_from_filename(str(local_path))
    except Exception as e:
        log.warning(f"GCS archival failed (but BQ load succeeded): {e}")

    log.info(f"Synced {len(df)} rows to {table_id} ({mode}) (user: {user_id}).")


def get_current_user_metrics(user_id: str | None = None) -> tuple[int | None, int | None]:
    """Queries BigQuery or local storage to find the current max_hr and resting_hr."""
    if os.getenv("STORAGE_MODE") == "local" or not PROJECT_ID:
        try:
            from src.storage.factory import get_storage_engine

            p = get_storage_engine(mode="local").get_user_profile(user_id or "default_user")
            return p.get("max_hr"), p.get("resting_hr")
        except Exception:
            return None, None

    client = bigquery.Client(project=PROJECT_ID)
    table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, "user_profile")
    try:
        query_params: list[bigquery.ScalarQueryParameter] = []
        if user_id:
            query = Template(
                "SELECT max_hr, resting_hr FROM `$table_id` WHERE user_id = @user_id LIMIT 1"
            ).substitute(table_id=table_id)
            query_params.append(bigquery.ScalarQueryParameter("user_id", "STRING", user_id))
        else:
            query = Template("SELECT max_hr, resting_hr FROM `$table_id` LIMIT 1").substitute(
                table_id=table_id
            )
        job_config = bigquery.QueryJobConfig(query_parameters=query_params)
        results = client.query(query, job_config=job_config).result()
        row = next(results)
        return row.max_hr, row.resting_hr
    except Exception:
        return None, None


def get_wellness_stats(client: Any, days: int = 7) -> tuple[int | None, int | None]:
    """Retrieves heart rate statistics from wellness data for the last N days.

    Args:
        client: Garmin authentication client.
        days: Number of days to look back.

    Returns:
        A tuple of (average_resting_hr, peak_max_hr).
    """
    if not client.display_name:
        try:
            settings = client.get_userprofile_settings()
            client.display_name = settings.get("displayName")
        except Exception as e:
            log.warning(f"Could not retrieve display_name for wellness sync: {e}")

    resting_hrs = []
    max_hrs = []

    for i in range(1, days + 1):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            hr_data = client.get_heart_rates(date)
            if hr_data:
                rhr = hr_data.get("restingHeartRate")
                mhr = hr_data.get("maxHeartRate")
                if rhr:
                    resting_hrs.append(rhr)
                if mhr:
                    max_hrs.append(mhr)
        except Exception as e:
            log.debug(f"Wellness data for {date} not available: {e}")

    avg_rhr = round(statistics.mean(resting_hrs)) if resting_hrs else None
    peak_mhr = max(max_hrs) if max_hrs else None

    return avg_rhr, peak_mhr


def get_manual_weigh_ins(client: Any, start_date: str, end_date: str) -> list[dict[str, Any]]:
    """Fetches manual weight entries that might not appear in body composition.

    Args:
        client: Garmin authentication client.
        start_date: Start date string (YYYY-MM-DD).
        end_date: End date string (YYYY-MM-DD).

    Returns:
        A list of dictionaries containing manual weigh-in data.
    """
    weigh_ins = []
    try:
        data = client.get_weigh_ins(start_date, end_date)
        if data and "dailyWeightSummaries" in data:
            for summary in data["dailyWeightSummaries"]:
                for m in summary.get("allWeightMetrics", []):
                    weigh_ins.append(
                        {
                            "date": m.get("calendarDate"),
                            "weight_kg": (m.get("weight") / 1000.0 if m.get("weight") else None),
                            "bmi": m.get("bmi"),
                            "fat_percentage": m.get("bodyFat"),
                            "muscle_mass_kg": (
                                m.get("muscleMass") / 1000.0 if m.get("muscleMass") else None
                            ),
                        }
                    )
    except Exception as e:
        log.warning(f"Manual weigh-in fetch failed: {e}")
    return weigh_ins


def run_etl(
    user_id: str | None = None,
    days_back: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[str] | None:
    """Runs the incremental ETL process for a given user with safety constraints.

    Args:
        user_id: The ID of the user.
        days_back: Number of days to look back from end_date.
        start_date: Explicit start date (YYYY-MM-DD).
        end_date: Explicit end date (YYYY-MM-DD), defaults to now.

    Returns:
        A list of IDs of newly synced activities, or None.
    """
    log.info(f"Starting Biometric Sync for user: {user_id}...")

    from src.utils.provider_factory import get_provider

    try:
        provider = get_provider(user_id=user_id, refresh=True)
        client = getattr(provider, "client", None)
    except Exception as e:
        log.error(f"Authentication failed for user {user_id}: {e}")
        from src.utils.notifications import send_proactive_notification

        send_proactive_notification(
            user_id=str(user_id or os.getenv("DEFAULT_USER_ID", "default_user")),
            message="?????? **Action Required:** Your Garmin connection has expired or is invalid. Please reconnect by typing `/garmin_login` to generate a new link.",
        )
        return None

    if not client:
        log.error(f"Garmin authentication client not found in Provider for user {user_id}.")
        return None

    # Calculate effective date range
    final_end = datetime.now()
    if end_date:
        try:
            final_end = datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            log.error(f"Invalid end_date format: {end_date}. Using now().")

    final_start = None
    if start_date:
        try:
            final_start = datetime.strptime(start_date, "%Y-%m-%d")
        except ValueError:
            log.error(
                f"Invalid start_date format: {start_date}. Falling back to incremental logic."
            )

    if not final_start:
        if days_back:
            final_start = final_end - timedelta(days=days_back)
        else:
            last_act_date = get_last_sync_date("recent_activities", user_id=user_id)
            if last_act_date and last_act_date.year > 1990:
                final_start = last_act_date - timedelta(days=1)
            else:
                # SAFETY CAP: Default to 3 days if no history found to avoid massive accidental downloads
                final_start = final_end - timedelta(days=3)
                log.warning(
                    f"No valid previous sync date found for user {user_id}. "
                    f"Applying safety cap: syncing only from {final_start.date()}."
                )

    log.info(f"Sync range: {final_start.date()} to {final_end.date()} (user: {user_id}).")

    # --- 1. Incremental Activities ---
    activities = provider.get_activities(final_start.date(), final_end.date())
    newly_synced_ids = []

    last_act_date = get_last_sync_date("recent_activities", user_id=user_id)

    if activities:
        if days_back is not None:
            new_activities = activities
        else:
            new_activities = [
                a
                for a in activities
                if not last_act_date
                or pd.to_datetime(a.date).tz_localize(None) > last_act_date.tz_localize(None)
            ]

        if new_activities:
            all_telemetry = []
            activity_summaries = []
            all_swim_lengths = []
            all_hr_zones = []

            for act in new_activities:
                log.info(f"Fetching telemetry for new activity: {act.name} ({act.id})")
                newly_synced_ids.append(str(act.id))
                telemetry = provider.get_telemetry(str(act.id))

                avg_pwr = None
                max_pwr_calc = None
                if telemetry and telemetry.ticks:
                    df_t = pd.DataFrame([t.model_dump() for t in telemetry.ticks])
                    df_t["activity_id"] = str(act.id)
                    df_t["activity_name"] = act.name
                    all_telemetry.append(df_t)

                    if "power_w" in df_t.columns:
                        valid_pwr = df_t[df_t["power_w"] > 0]["power_w"]
                        if not valid_pwr.empty:
                            avg_pwr = float(valid_pwr.mean())
                            max_pwr_calc = float(valid_pwr.max())

                # Fetch HR zones if client is available
                client = getattr(provider, "client", None)
                if client:
                    try:
                        hr_zones = get_activity_hr_zones(client, act.id)
                        if hr_zones:
                            df_z = pd.DataFrame([z.model_dump() for z in hr_zones])
                            df_z["activity_id"] = str(act.id)
                            all_hr_zones.append(df_z)
                    except Exception as e:
                        log.warning(f"Failed to fetch HR zones for {act.id}: {e}")

                    # Fetch Swimming Lengths if swimming activity
                    if act.type in ("lap_swimming", "open_water_swimming"):
                        try:
                            splits = get_activity_splits(client, act.id)
                            swim_lengths = []
                            for split in splits:
                                if split.lengths:
                                    for length in split.lengths:
                                        ld = length.model_dump()
                                        ld["activity_id"] = str(act.id)
                                        # Compute derived metrics
                                        dist = ld.get("distance_m") or 0.0
                                        dur = ld.get("duration_sec") or 0.0
                                        strk = ld.get("total_strokes")
                                        ld["pace_per_100m_sec"] = (
                                            round((dur / dist) * 100, 2) if dist > 0 else None
                                        )
                                        ld["stroke_rate"] = (
                                            round(strk / (dur / 60), 2)
                                            if dur > 0 and strk is not None
                                            else None
                                        )
                                        swim_lengths.append(ld)
                            if swim_lengths:
                                df_l = pd.DataFrame(swim_lengths)
                                all_swim_lengths.append(df_l)
                        except Exception as e:
                            log.warning(f"Failed to fetch swim lengths for {act.id}: {e}")

                summary = act.model_dump()
                summary["avg_power"] = float(avg_pwr) if avg_pwr is not None else None
                if max_pwr_calc is not None:
                    summary["max_power"] = max_pwr_calc
                activity_summaries.append(summary)

            df_act = pd.DataFrame(activity_summaries)
            if "splits" in df_act.columns:
                df_act.drop(columns=["splits"], inplace=True)

            # Ensure numeric types in df_act
            numeric_float_cols = [
                "pool_length_m",
                "total_strokes",
                "avg_swolf",
                "moving_duration_sec",
                "elapsed_duration_sec",
                "min_hr",
                "avg_swim_cadence",
                "avg_strokes_per_length",
                "avg_stroke_distance_m",
                "max_speed_mps",
                "recovery_hr",
            ]
            for col in numeric_float_cols:
                if col in df_act.columns:
                    df_act[col] = pd.to_numeric(df_act[col], errors="coerce")

            upsert_to_bq(df_act, "recent_activities", unique_key="id", user_id=user_id)

            if all_swim_lengths:
                all_swim_lengths = [d for d in all_swim_lengths if not d.empty]
                if all_swim_lengths:
                    df_all_swim_lengths = pd.concat(all_swim_lengths)
                    upsert_to_bq(
                        df_all_swim_lengths,
                        "swim_length_telemetry",
                        unique_key=["activity_id", "length_index"],
                        user_id=user_id,
                    )

            if all_hr_zones:
                all_hr_zones = [d for d in all_hr_zones if not d.empty]
                if all_hr_zones:
                    df_all_hr_zones = pd.concat(all_hr_zones)
                    upsert_to_bq(
                        df_all_hr_zones,
                        "activity_hr_zones",
                        unique_key=["activity_id", "zone_number"],
                        user_id=user_id,
                    )

            if all_telemetry:
                all_telemetry = [d for d in all_telemetry if not d.empty]
                if all_telemetry:
                    df_telemetry = pd.concat(all_telemetry)
                    if "run_walk_index" in df_telemetry.columns:
                        df_telemetry["run_walk_index"] = df_telemetry["run_walk_index"].astype(
                            float
                        )
                    df_telemetry = _filter_new_telemetry_rows(df_telemetry, user_id=user_id)
                    if df_telemetry.empty:
                        log.info(
                            f"All telemetry rows already synced for user {user_id}; skipping WRITE_APPEND."
                        )
                    else:
                        upload_to_bq(
                            df_telemetry,
                            "latest_activity_telemetry",
                            "telemetry",
                            mode="WRITE_APPEND",
                            user_id=user_id,
                        )
        else:
            log.info(f"No new activities to sync for user {user_id}.")

    # --- 3. Incremental Sleep ---
    last_sleep_date = get_last_sync_date("sleep_history", user_id=user_id)
    start_sleep = (
        (last_sleep_date - timedelta(days=3))
        if last_sleep_date
        else (final_end - timedelta(days=7))
    )
    intra_sleep_hrv_by_date = {}

    if start_sleep.date() <= final_end.date():
        log.info(
            f"Syncing Sleep from {start_sleep.date()} to {final_end.date()} (user: {user_id})..."
        )
        sleep_data = provider.get_sleep_history(start_sleep.date(), final_end.date())
        log.info(f"Retrieved {len(sleep_data)} sleep records from Provider.")
        if sleep_data:
            # 1. Prepare sleep_history records
            sleep_records = []
            hrv_readings_all = []

            for s in sleep_data:
                s_dict = s.model_dump()
                # Pop nested non-scalar fields not belonging to sleep_history table
                hrv_readings = s_dict.pop("hrv_readings", [])
                bb_change = s_dict.pop("body_battery_change", None)
                s_dict.pop("avg_overnight_hrv", None)

                sleep_records.append(s_dict)

                # Process 5-minute raw HRV readings if available
                if hrv_readings:
                    s_date = str(s.date)[:10]
                    vals = []
                    for ts_ms, hrv_val in hrv_readings:
                        hrv_readings_all.append(
                            {
                                "date": s_date,
                                "timestamp_ms": int(ts_ms),
                                "hrv_value": float(hrv_val),
                            }
                        )
                        vals.append(float(hrv_val))

                    if len(vals) >= 2:
                        half_idx = len(vals) // 2
                        first_half = vals[:half_idx]
                        second_half = vals[half_idx:]
                        avg_first = sum(first_half) / len(first_half) if first_half else None
                        avg_second = sum(second_half) / len(second_half) if second_half else None

                        # Simple linear regression slope: y = mx + c where x is reading index 0..N-1
                        n = len(vals)
                        x_mean = (n - 1) / 2.0
                        y_mean = sum(vals) / n
                        numerator = sum((i - x_mean) * (vals[i] - y_mean) for i in range(n))
                        denominator = sum((i - x_mean) ** 2 for i in range(n))
                        slope = (numerator / denominator) if denominator != 0 else 0.0

                        intra_sleep_hrv_by_date[s_date] = {
                            "hrv_first_half_avg": avg_first,
                            "hrv_second_half_avg": avg_second,
                            "hrv_decay_slope": slope,
                        }

                # Update body_battery_charged_sleep in daily_physiology if present
                if bb_change is not None:
                    try:
                        df_bb = pd.DataFrame(
                            [
                                {
                                    "date": str(s.date)[:10],
                                    "body_battery_charged_sleep": int(bb_change),
                                }
                            ]
                        )
                        upsert_to_bq(df_bb, "daily_physiology", unique_key="date", user_id=user_id)
                    except Exception as bb_err:
                        log.debug(
                            f"Could not persist body_battery_charged_sleep for {s.date}: {bb_err}"
                        )

            # Persist raw 5-minute HRV readings into hrv_readings_history
            if hrv_readings_all:
                try:
                    from src.storage.factory import get_storage_engine

                    storage_engine = get_storage_engine()
                    storage_engine.insert_hrv_readings(user_id or "default_user", hrv_readings_all)
                    log.info(
                        f"✅ Ingested {len(hrv_readings_all)} 5-min epoch readings into hrv_readings_history."
                    )
                except Exception as hrv_err:
                    log.warning(f"Failed to insert hrv_readings_history: {hrv_err}")

            df_sleep = pd.DataFrame(sleep_records)
            try:
                int_cols = [
                    "start",
                    "end",
                    "duration_sec",
                    "deep_sec",
                    "light_sec",
                    "rem_sec",
                    "awake_sec",
                    "quality",
                    "restless_moments",
                ]
                for col in int_cols:
                    if col in df_sleep.columns:
                        df_sleep[col] = df_sleep[col].astype("Int64")

                upsert_to_bq(df_sleep, "sleep_history", unique_key="date", user_id=user_id)
            except Exception as e:
                log.error(f"Sleep sync failed during upload: {e}")

    # --- 3b. Incremental HRV ---
    last_hrv_date = get_last_sync_date("hrv_history", user_id=user_id)
    start_hrv = (
        (last_hrv_date - timedelta(days=3)) if last_hrv_date else (final_end - timedelta(days=7))
    )

    if start_hrv.date() <= final_end.date():
        log.info(f"Syncing HRV from {start_hrv.date()} to {final_end.date()} (user: {user_id})...")
        hrv_data = provider.get_hrv_history(start_hrv.date(), final_end.date())
        log.info(f"Retrieved {len(hrv_data)} HRV records from Provider.")
        if hrv_data:
            df_hrv = pd.DataFrame([h.model_dump() for h in hrv_data])
            # The SDK was updated to use 'last_night_avg', but our BigQuery schema expects 'avg_hrv'
            if "last_night_avg" in df_hrv.columns:
                df_hrv.rename(columns={"last_night_avg": "avg_hrv"}, inplace=True)

            # Enrich with intra-sleep metrics calculated from 5-min sleep readings
            if intra_sleep_hrv_by_date:
                for col in ["hrv_first_half_avg", "hrv_second_half_avg", "hrv_decay_slope"]:
                    if col not in df_hrv.columns:
                        df_hrv[col] = None

                for idx, row in df_hrv.iterrows():
                    d_key = str(row["date"])[:10]
                    if d_key in intra_sleep_hrv_by_date:
                        metrics = intra_sleep_hrv_by_date[d_key]
                        df_hrv.at[idx, "hrv_first_half_avg"] = metrics.get("hrv_first_half_avg")
                        df_hrv.at[idx, "hrv_second_half_avg"] = metrics.get("hrv_second_half_avg")
                        df_hrv.at[idx, "hrv_decay_slope"] = metrics.get("hrv_decay_slope")

            try:
                upsert_to_bq(df_hrv, "hrv_history", unique_key="date", user_id=user_id)
            except Exception as e:
                log.error(f"HRV sync failed during upload: {e}")

    # --- 3c. Incremental Daily Physiology ---
    last_daily_date = get_last_sync_date("daily_physiology", user_id=user_id)
    start_daily = (
        (last_daily_date - timedelta(days=1))
        if last_daily_date
        else (final_end - timedelta(days=7))
    )

    if start_daily.date() <= final_end.date():
        log.info(
            f"Syncing Daily Physiology from {start_daily.date()} to {final_end.date()} (user: {user_id})..."
        )
        daily_phys = get_daily_physiology(
            client, start_daily.strftime("%Y-%m-%d"), final_end.strftime("%Y-%m-%d")
        )
        if daily_phys:
            try:
                df_daily = pd.DataFrame(daily_phys)
                upsert_to_bq(df_daily, "daily_physiology", unique_key="date", user_id=user_id)
            except Exception as e:
                log.error(f"Daily physiology sync failed during upload: {e}")

    # --- 4. Training Status ---
    status = get_training_status(client, final_end.strftime("%Y-%m-%d"))
    if status:
        if status.vo2max is None and os.getenv("STORAGE_MODE") != "local" and PROJECT_ID:
            try:
                recent_table_id = _safe_bq_table_id(PROJECT_ID, DATASET_NAME, "recent_activities")
                query = Template(
                    "SELECT vo2max FROM `$table_id` "
                    "WHERE vo2max IS NOT NULL AND user_id = @user_id "
                    "ORDER BY date DESC LIMIT 1"
                ).substitute(table_id=recent_table_id)
                job_config = bigquery.QueryJobConfig(
                    query_parameters=[
                        bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                    ]
                )
                bq_client = bigquery.Client(project=PROJECT_ID)
                results = bq_client.query(query, job_config=job_config).result()
                try:
                    row = next(results)
                    if row.vo2max:
                        status.vo2max = row.vo2max
                        log.info(f"Patched VO2 Max from latest activity: {row.vo2max}")
                except StopIteration:
                    pass
            except Exception as e:
                log.debug("Could not patch VO2 max from activity: %s", e)

        upsert_to_bq(
            pd.DataFrame([status.model_dump()]),
            "training_status",
            unique_key="user_id",
            user_id=user_id,
        )

    # --- 5. User Profile ---
    try:
        log.info(f"Syncing User Profile & Wellness Metrics for user {user_id}...")
        profile = provider.get_user_profile()
        if profile:
            curr_max, curr_rest = get_current_user_metrics(user_id=user_id)
            avg_rhr, peak_mhr = get_wellness_stats(client)

            df_profile = pd.DataFrame([profile.model_dump()])

            if pd.isna(df_profile["max_hr"].iloc[0]):
                potential_maxes = [m for m in [peak_mhr, curr_max] if m]
                fallback_max = max(potential_maxes) if potential_maxes else None
                if fallback_max:
                    df_profile.loc[0, "max_hr"] = fallback_max
                    log.info(f"Patched Max HR with highest fallback: {fallback_max}")

            if pd.isna(df_profile["resting_hr"].iloc[0]):
                fallback_rest = avg_rhr or curr_rest
                if fallback_rest:
                    df_profile.loc[0, "resting_hr"] = fallback_rest
                    log.info(f"Patched Resting HR with fallback: {fallback_rest}")

            df_profile["updated_at"] = datetime.now(UTC)
            upsert_to_bq(df_profile, "user_profile", unique_key="user_id", user_id=user_id)
    except Exception as e:
        log.warning(f"User Profile sync failed: {e}")

    # --- 6. Body Composition ---
    try:
        last_body_date = get_last_sync_date("body_composition", user_id=user_id)
        start_body = (
            (last_body_date + timedelta(days=1))
            if last_body_date
            else (final_end - timedelta(days=7))
        )

        if start_body.date() <= final_end.date():
            start_str = start_body.strftime("%Y-%m-%d")
            end_str = final_end.strftime("%Y-%m-%d")

            log.info(f"Syncing Body Composition from {start_str} to {end_str} (user: {user_id})...")
            body_data = get_body_composition(client, start_str, end_str)
            df_body = (
                pd.DataFrame([b.model_dump() for b in body_data]) if body_data else pd.DataFrame()
            )

            manual_data = get_manual_weigh_ins(client, start_str, end_str)
            if manual_data:
                df_manual = pd.DataFrame(manual_data)
                dfs_to_concat = [d for d in [df_body, df_manual] if not d.empty]
                if dfs_to_concat:
                    df_body = pd.concat(dfs_to_concat).drop_duplicates(
                        subset=["date"], keep="first"
                    )

            if not df_body.empty:
                df_body["date"] = pd.to_datetime(df_body["date"]).dt.date
                df_body = df_body.dropna(subset=["date"])

                profile = provider.get_user_profile()
                if profile and profile.height_cm:
                    height_m = profile.height_cm / 100.0
                    df_body["bmi"] = df_body.apply(
                        lambda row: (
                            round(row["weight_kg"] / (height_m**2), 1)
                            if pd.isna(row["bmi"])
                            else row["bmi"]
                        ),
                        axis=1,
                    )

                for col in ["weight_kg", "bmi", "fat_percentage", "muscle_mass_kg"]:
                    if col in df_body.columns:
                        df_body[col] = df_body[col].astype(float)
                upsert_to_bq(df_body, "body_composition", unique_key="date", user_id=user_id)
    except Exception as e:
        log.warning(f"Body Composition sync failed: {e}")

    # --- 7. Scheduled Workouts ---
    try:
        log.info(f"Syncing Scheduled Workouts for user {user_id}...")
        now = datetime.now()
        end_window = now + timedelta(days=14)

        # 1. Fetch from Garmin
        all_calendar_items = provider.get_calendar_range(now.date(), end_window.date())

        # 2. Only proceed if we got a valid response (list)
        if all_calendar_items is not None:
            if os.getenv("STORAGE_MODE") != "local" and PROJECT_ID:
                try:
                    bq_client = bigquery.Client(project=PROJECT_ID)
                    workouts_table_id = _safe_bq_table_id(
                        PROJECT_ID, DATASET_NAME, "scheduled_workouts"
                    )
                    delete_query = Template("""
                        DELETE FROM `$table_id`
                        WHERE user_id = @user_id
                        AND date >= @start_date
                        AND date <= @end_date
                    """).substitute(table_id=workouts_table_id)
                    job_config = bigquery.QueryJobConfig(
                        query_parameters=[
                            bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                            bigquery.ScalarQueryParameter(
                                "start_date", "DATE", now.date().isoformat()
                            ),
                            bigquery.ScalarQueryParameter(
                                "end_date", "DATE", end_window.date().isoformat()
                            ),
                        ]
                    )
                    bq_client.query(delete_query, job_config=job_config).result()
                except Exception as e:
                    log.warning(f"Could not wipe BigQuery scheduled workouts: {e}")

            df_cal = pd.DataFrame(all_calendar_items)
            if not df_cal.empty:
                df_cal["date"] = pd.to_datetime(df_cal["date"])
                # Filter strictly to the window and to 'workout' types
                df_cal = df_cal[
                    (df_cal["date"].dt.date >= now.date())
                    & (df_cal["date"].dt.date <= end_window.date())
                ]

                if "itemType" in df_cal.columns:
                    df_cal = df_cal[df_cal["itemType"] == "workout"]

                if not df_cal.empty:
                    if "calendarItemId" in df_cal.columns:
                        df_cal["id"] = df_cal["calendarItemId"].fillna(df_cal.get("id", pd.NA))
                    elif "id" in df_cal.columns:
                        df_cal["id"] = df_cal["id"]
                    else:
                        return newly_synced_ids

                    df_cal = df_cal.drop_duplicates(subset=["id"])

                    final_cal = pd.DataFrame()
                    final_cal["id"] = df_cal["id"]
                    final_cal["workout_id"] = df_cal.get("workoutId", pd.NA)
                    final_cal["title"] = df_cal.get("title", "Untitled Workout")
                    final_cal["date"] = df_cal["date"].dt.date
                    final_cal["sport_type"] = df_cal.get("sportTypeKey", "running")
                    final_cal["description"] = ""
                    final_cal["duration_sec"] = df_cal.get("duration", 0)
                    final_cal["distance_m"] = df_cal.get("distance", 0)
                    final_cal["updated_at"] = datetime.now(UTC)

                    upload_to_bq(
                        final_cal,
                        "scheduled_workouts",
                        "biometrics",
                        mode="WRITE_APPEND",
                        user_id=user_id,
                    )
                else:
                    log.info(f"No workouts found in Garmin calendar range for {user_id}.")
            else:
                log.info(f"Garmin calendar is empty for {user_id} in the requested window.")
        else:
            log.warning(
                f"Garmin calendar fetch failed (None) for {user_id}. Skipping BigQuery wipe."
            )
    except Exception as e:
        log.warning(f"Scheduled Workouts sync failed: {e}")

    log.info(f"Incremental Sync Complete for user {user_id}!")
    return newly_synced_ids


def get_daily_physiology(client: Any, start_date: str, end_date: str) -> list[dict[str, Any]]:
    """Fetches daily physiology summaries from Garmin.

    Args:
        client: Garmin authentication client.
        start_date: Start date string (YYYY-MM-DD).
        end_date: End date string (YYYY-MM-DD).

    Returns:
        A list of dictionaries containing daily physiological metrics.
    """
    daily_data = []
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")

    if not client.display_name:
        try:
            settings = client.get_userprofile_settings()
            client.display_name = settings.get("displayName")
        except Exception as e:
            log.warning(f"Could not retrieve display_name for daily physiology sync: {e}")
            return []

    current_dt = start_dt
    while current_dt <= end_dt:
        date_str = current_dt.strftime("%Y-%m-%d")
        try:
            # get_user_summary provides RHR, stress, steps, etc.
            summary = client.get_user_summary(date_str)
            if summary:
                # Body battery end of day requires parsing the timeseries
                bb_data = client.get_body_battery(date_str)
                last_bb = None
                if bb_data and isinstance(bb_data, list):
                    # Usually get_body_battery returns a list with one dict for the day
                    day_data = bb_data[0]
                    bb_series = day_data.get("bodyBatteryValuesArray", [])
                    if bb_series:
                        # Each entry is [timestamp_ms, bb_value]
                        # We take the value from the last entry
                        last_bb = bb_series[-1][1]

                daily_data.append(
                    {
                        "date": date_str,
                        "resting_heart_rate": summary.get("restingHeartRate"),
                        "max_heart_rate": summary.get("maxHeartRate"),
                        "all_day_stress_avg": summary.get("averageStressLevel"),
                        "body_battery_end_of_day": last_bb,
                        "total_steps": summary.get("totalSteps"),
                        "updated_at": datetime.now(UTC),
                    }
                )
        except Exception as e:
            log.warning(f"Failed to fetch daily physiology for {date_str}: {e}")
        current_dt += timedelta(days=1)

    return daily_data


if __name__ == "__main__":
    run_etl()
