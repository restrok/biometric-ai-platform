import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from datetime import UTC, date, datetime
from string import Template
from typing import Any

import google.cloud.firestore as firestore
from google.cloud import bigquery
from google.cloud.firestore_v1.base_query import FieldFilter

from src.storage.base import StorageEngine
from src.utils.config import get_config

log = logging.getLogger(__name__)

_BQ_IDENT_PART_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_BQ_TABLE_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _validate_bq_part(value: str | None, pattern: re.Pattern[str], label: str) -> str:
    if not value or not pattern.fullmatch(value):
        raise ValueError(f"Invalid BigQuery {label}: {value!r}")
    return value


def _safe_bq_table_id(
    project_id: str | None, dataset_id: str | None, table_name: str | None
) -> str:
    proj = _validate_bq_part(project_id, _BQ_IDENT_PART_RE, "project_id")
    ds = _validate_bq_part(dataset_id, _BQ_IDENT_PART_RE, "dataset_id")
    tbl = _validate_bq_part(table_name, _BQ_TABLE_NAME_RE, "table_name")
    return f"{proj}.{ds}.{tbl}"


class GCPStorageEngine(StorageEngine):
    """Storage engine using Firestore for OLTP and BigQuery for analytical data and vector search."""

    def __init__(self, project_id: str | None = None, dataset_id: str | None = None):
        config = get_config()
        self.project_id = project_id or config.get("project_id")
        self.dataset_id = dataset_id or config.get("dataset_id")
        self.knowledge_table = config.get("knowledge_base_table", "exercise_science_knowledge")

        self._db: firestore.Client | None = None
        self._bq: bigquery.Client | None = None
        self._users_cache: tuple[float, list[str]] | None = None
        log.info(
            f"☁️ GCPStorageEngine initialized for project: {self.project_id}, dataset: {self.dataset_id}"
        )

    @property
    def db(self) -> firestore.Client:
        if self._db is None:
            self._db = firestore.Client(project=self.project_id)
        return self._db

    @property
    def bq(self) -> bigquery.Client:
        if self._bq is None:
            self._bq = bigquery.Client(project=self.project_id)
        return self._bq

    # --- Profile & User Management ---
    def get_user_profile(self, user_id: str) -> dict[str, Any]:
        doc_ref = self.db.collection("user_profiles").document(user_id)
        doc = doc_ref.get()
        if getattr(doc, "exists", False):
            return dict(getattr(doc, "to_dict", dict)() or {})
        return {}

    def update_user_profile(self, user_id: str, data: dict[str, Any]) -> None:
        self._users_cache = None
        doc_ref = self.db.collection("user_profiles").document(user_id)
        doc = doc_ref.get()
        if getattr(doc, "exists", False):
            doc_ref.update(data)
        else:
            doc_ref.set(data, merge=True)
        log.info(f"✅ GCPStorageEngine: Updated Firestore profile for {user_id}")

    # --- Goals ---
    def get_user_goals(self, user_id: str) -> list[dict[str, Any]]:
        docs = (
            self.db.collection("user_goals")
            .where(filter=FieldFilter("user_id", "==", user_id))
            .where(filter=FieldFilter("status", "==", "active"))
            .stream()
        )
        goals = [{"goal_id": d.id, **dict(d.to_dict() or {})} for d in docs]
        if goals:
            return goals

        # Fallback: Check active_goals or goals list inside user_profiles/{user_id}
        profile = self.get_user_profile(user_id)
        raw_goals = profile.get("active_goals") or profile.get("goals") or []
        fallback_goals = []
        for g in raw_goals:
            if isinstance(g, dict):
                st = str(g.get("status") or "active").lower()
                if st == "active":
                    goal_entry = {
                        "goal_id": str(g.get("goal_id") or g.get("id") or uuid.uuid4()),
                        "user_id": user_id,
                        **g,
                    }
                    fallback_goals.append(goal_entry)
                    try:
                        self.save_user_goal(user_id, goal_entry)
                    except Exception as err:
                        log.debug(f"Could not mirror profile goal to user_goals: {err}")

        return fallback_goals

    def save_user_goal(self, user_id: str, goal: dict[str, Any]) -> str:
        goal_id = str(goal.get("goal_id") or uuid.uuid4())
        now = datetime.now(UTC)
        goal_data = {
            **goal,
            "goal_id": goal_id,
            "user_id": user_id,
            "updated_at": now,
        }
        if "created_at" not in goal_data:
            goal_data["created_at"] = now
        self.db.collection("user_goals").document(goal_id).set(goal_data, merge=True)
        return goal_id

    # --- Semantic Memories ---
    def get_semantic_memories(self, user_id: str) -> list[dict[str, Any]]:
        docs = (
            self.db.collection("user_memories")
            .where(filter=FieldFilter("user_id", "==", user_id))
            .where(filter=FieldFilter("is_active", "==", True))
            .stream()
        )
        return [{"memory_id": d.id, **dict(d.to_dict() or {})} for d in docs]

    def save_semantic_memory(
        self,
        user_id: str,
        memory_text: str,
        memory_type: str = "fact",
        source_session_id: str | None = None,
        confidence_score: float = 1.0,
    ) -> str:
        doc_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        memory_data = {
            "user_id": user_id,
            "memory_type": memory_type,
            "memory_text": memory_text,
            "source_session_id": source_session_id,
            "confidence_score": confidence_score,
            "is_active": True,
            "created_at": now,
            "updated_at": now,
        }
        self.db.collection("user_memories").document(doc_id).set(memory_data)
        return doc_id

    def update_semantic_memory(self, memory_id: str, new_text: str) -> str:
        doc_ref = self.db.collection("user_memories").document(memory_id)
        doc = doc_ref.get()
        if not getattr(doc, "exists", False):
            return f"Error: Memory {memory_id} not found."
        now = datetime.now(UTC)
        doc_ref.update({"memory_text": new_text, "updated_at": now, "is_active": True})
        return f"Successfully updated memory {memory_id}."

    def retire_semantic_memory(self, memory_id: str) -> str:
        doc_ref = self.db.collection("user_memories").document(memory_id)
        doc = doc_ref.get()
        if not getattr(doc, "exists", False):
            return f"Error: Memory {memory_id} not found."
        now = datetime.now(UTC)
        doc_ref.update({"is_active": False, "updated_at": now})
        return f"Successfully retired memory {memory_id}."

    # --- Calibration Profile Markers ---
    def get_calibration_markers(self, user_id: str) -> list[dict[str, Any]]:
        docs = (
            self.db.collection("calibration_markers")
            .where(filter=FieldFilter("user_id", "==", user_id))
            .stream()
        )
        return [{"marker_id": d.id, **dict(d.to_dict() or {})} for d in docs]

    def save_calibration_marker(
        self, user_id: str, marker_type: str, marker_value: float, context: str | None = None
    ) -> str:
        marker_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        data = {
            "marker_id": marker_id,
            "user_id": user_id,
            "marker_type": marker_type,
            "marker_value": marker_value,
            "context": context,
            "created_at": now,
            "updated_at": now,
        }
        self.db.collection("calibration_markers").document(marker_id).set(data)
        return marker_id

    # --- Health Status ---
    def get_health_status(self, user_id: str) -> dict[str, Any] | None:
        profile = self.get_user_profile(user_id)
        return profile.get("latest_health_status")

    def log_health_status(self, user_id: str, health_data: dict[str, Any]) -> str:
        target_date = str(health_data.get("date") or date.today().isoformat())
        # 1. Update Firestore state
        self.update_user_profile(user_id, {"latest_health_status": health_data})

        # 2. Update BigQuery historical table
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "user_health_status")
        feeling = str(health_data.get("feeling", ""))
        notes = str(health_data["notes"]) if health_data.get("notes") else None
        injury = str(health_data["injury_notes"]) if health_data.get("injury_notes") else None
        fatigue = (
            int(health_data["fatigue_level"])
            if health_data.get("fatigue_level") is not None
            else None
        )

        query = Template("""
            MERGE `$table_id` T
            USING (SELECT @target_date AS date) S
            ON T.date = S.date AND T.user_id = @user_id
            WHEN MATCHED THEN
                UPDATE SET
                    feeling = @feeling,
                    notes = @notes,
                    fatigue_level = @fatigue_level,
                    injury_notes = @injury_notes,
                    updated_at = CURRENT_TIMESTAMP()
            WHEN NOT MATCHED THEN
                INSERT (date, feeling, notes, fatigue_level, injury_notes, updated_at, user_id)
                VALUES (@target_date, @feeling, @notes, @fatigue_level, @injury_notes, CURRENT_TIMESTAMP(), @user_id)
        """).substitute(table_id=table_id)
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("target_date", "DATE", target_date),
                bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                bigquery.ScalarQueryParameter("feeling", "STRING", feeling),
                bigquery.ScalarQueryParameter("notes", "STRING", notes),
                bigquery.ScalarQueryParameter("fatigue_level", "INT64", fatigue),
                bigquery.ScalarQueryParameter("injury_notes", "STRING", injury),
            ]
        )
        try:
            self.bq.query(query, job_config=job_config).result()
        except Exception as e:
            log.warning(f"⚠️ BigQuery health log failed (non-critical): {e}")

        return target_date

    # --- Analytical Series & Telemetry ---
    def insert_activities(self, user_id: str, activities: list[dict[str, Any]]) -> None:
        table_id = f"{self.project_id}.{self.dataset_id}.activities"
        rows = []
        for act in activities:
            rows.append(
                {
                    "activity_id": str(act.get("activity_id") or uuid.uuid4()),
                    "user_id": user_id,
                    "activity_name": act.get("activity_name"),
                    "activity_type": act.get("activity_type", "running"),
                    "start_time": act.get("start_time"),
                    "duration_seconds": act.get("duration_seconds"),
                    "distance_meters": act.get("distance_meters"),
                    "avg_heart_rate": act.get("avg_heart_rate"),
                    "max_heart_rate": act.get("max_heart_rate"),
                    "aerobic_training_effect": act.get("aerobic_training_effect"),
                    "anaerobic_training_effect": act.get("anaerobic_training_effect"),
                    "trimp": act.get("trimp"),
                    "summary": json.dumps(act.get("summary", {})),
                }
            )
        errors = self.bq.insert_rows_json(table_id, rows)
        if errors:
            log.error(f"❌ BigQuery insert_rows errors: {errors}")

    def insert_daily_physiology(self, user_id: str, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        table_id = f"{self.project_id}.{self.dataset_id}.daily_physiology"
        rows = [{**r, "user_id": user_id} for r in records]
        try:
            errors = self.bq.insert_rows_json(table_id, rows)
            if errors:
                log.error(f"❌ Error inserting daily physiology to BigQuery: {errors}")
        except Exception as e:
            log.warning(f"⚠️ BigQuery daily physiology insert failed: {e}")

    def insert_hrv_readings(self, user_id: str, readings: list[dict[str, Any]]) -> None:
        if not readings:
            return
        table_id = f"{self.project_id}.{self.dataset_id}.hrv_readings_history"
        rows = [{**r, "user_id": user_id} for r in readings]
        try:
            errors = self.bq.insert_rows_json(table_id, rows)
            if errors:
                log.error(f"❌ Error inserting hrv readings to BigQuery: {errors}")
        except Exception as e:
            log.warning(f"⚠️ BigQuery hrv readings insert failed: {e}")

    def get_recent_activities(
        self,
        user_id: str,
        limit: int = 10,
        offset: int = 0,
        activity_type: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict[str, Any]]:
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "recent_activities")
        where_clauses = ["user_id = @user_id"]
        query_params: list[bigquery.ScalarQueryParameter] = [
            bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
            bigquery.ScalarQueryParameter("limit", "INT64", int(limit)),
            bigquery.ScalarQueryParameter("offset", "INT64", int(offset)),
        ]

        if activity_type:
            where_clauses.append("LOWER(type) = @activity_type")
            query_params.append(
                bigquery.ScalarQueryParameter("activity_type", "STRING", activity_type.lower())
            )
        if start_date:
            where_clauses.append("date >= UNIX_SECONDS(TIMESTAMP(@start_date))")
            query_params.append(bigquery.ScalarQueryParameter("start_date", "STRING", start_date))
        if end_date:
            where_clauses.append("date <= UNIX_SECONDS(TIMESTAMP(@end_date))")
            query_params.append(bigquery.ScalarQueryParameter("end_date", "STRING", end_date))

        query = Template("""
            SELECT
                CAST(id AS STRING) AS activity_id,
                user_id,
                name AS activity_name,
                type AS activity_type,
                TIMESTAMP_SECONDS(date) AS start_time,
                duration_sec AS duration_seconds,
                distance_m AS distance_meters,
                avg_hr AS avg_heart_rate,
                max_hr AS max_heart_rate,
                avg_pace,
                calories,
                elevation_gain,
                vo2max,
                avg_power,
                avg_cadence,
                total_strokes,
                avg_swolf,
                pool_length_m,
                active_lengths,
                avg_strokes_per_length
            FROM `$table_id`
            WHERE $where_clause
            ORDER BY date DESC
            LIMIT @limit OFFSET @offset
        """).substitute(table_id=table_id, where_clause=" AND ".join(where_clauses))
        job_config = bigquery.QueryJobConfig(query_parameters=query_params)
        df = self.bq.query(query, job_config=job_config).to_dataframe()
        records = df.to_dict(orient="records")
        for r in records:
            if "start_time" in r and r["start_time"] is not None:
                r["start_time"] = r["start_time"].isoformat()
        return records

    def get_activity_telemetry(
        self, activity_id: str, _user_id: str | None = None
    ) -> list[dict[str, Any]]:
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "latest_activity_telemetry")
        query = Template("""
            SELECT * FROM `$table_id`
            WHERE activity_id = @activity_id
            ORDER BY timestamp_ms ASC
        """).substitute(table_id=table_id)
        job_config = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("activity_id", "STRING", activity_id)]
        )
        df = self.bq.query(query, job_config=job_config).to_dataframe()
        return df.to_dict(orient="records")

    def get_daily_physiology(self, user_id: str, days: int = 14) -> list[dict[str, Any]]:
        physio_table = _safe_bq_table_id(self.project_id, self.dataset_id, "daily_physiology")
        hrv_table = _safe_bq_table_id(self.project_id, self.dataset_id, "hrv_history")
        sleep_table = _safe_bq_table_id(self.project_id, self.dataset_id, "sleep_history")
        query = Template("""
            WITH hrv_dedup AS (
                SELECT
                    user_id,
                    CAST(date AS STRING) AS date_str,
                    AVG(avg_hrv) AS hrv_rmssd,
                    ANY_VALUE(status) AS hrv_status,
                    AVG(baseline_low) AS hrv_baseline_low,
                    AVG(baseline_high) AS hrv_baseline_high
                FROM `$hrv_table`
                WHERE user_id = @user_id
                GROUP BY user_id, CAST(date AS STRING)
            ),
            sleep_dedup AS (
                SELECT
                    user_id,
                    CAST(date AS STRING) AS date_str,
                    MAX(quality) AS sleep_score,
                    MAX(duration_sec) AS sleep_duration_seconds,
                    MAX(deep_sec) AS deep_sleep_seconds,
                    MAX(rem_sec) AS rem_sleep_seconds,
                    MAX(restless_moments) AS restless_moments
                FROM `$sleep_table`
                WHERE user_id = @user_id
                GROUP BY user_id, CAST(date AS STRING)
            )
            SELECT
                p.user_id,
                CAST(p.date AS STRING) AS date,
                p.resting_heart_rate,
                p.max_heart_rate,
                p.all_day_stress_avg,
                p.body_battery_end_of_day,
                COALESCE(p.body_battery_end_of_day, 0) AS body_battery_max,
                p.total_steps,
                h.hrv_rmssd,
                h.hrv_status,
                h.hrv_baseline_low,
                h.hrv_baseline_high,
                s.sleep_score,
                s.sleep_duration_seconds,
                s.deep_sleep_seconds,
                s.rem_sleep_seconds,
                s.restless_moments
            FROM `$physio_table` p
            LEFT JOIN hrv_dedup h
                ON p.user_id = h.user_id AND CAST(p.date AS STRING) = h.date_str
            LEFT JOIN sleep_dedup s
                ON p.user_id = s.user_id AND CAST(p.date AS STRING) = s.date_str
            WHERE p.user_id = @user_id
            ORDER BY p.date DESC
            LIMIT @days
        """).substitute(physio_table=physio_table, hrv_table=hrv_table, sleep_table=sleep_table)
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                bigquery.ScalarQueryParameter("days", "INT64", int(days)),
            ]
        )
        try:
            df = self.bq.query(query, job_config=job_config).to_dataframe()
            records = df.to_dict(orient="records")
            for r in records:
                if "date" in r and r["date"] is not None:
                    r["date"] = str(r["date"])
            return records
        except Exception as e:
            log.warning(f"⚠️ Error querying daily physiology with HRV/sleep joins: {e}")
            fallback_q = Template(
                "SELECT * FROM `$physio_table` WHERE user_id = @user_id ORDER BY date DESC LIMIT @days"
            ).substitute(physio_table=physio_table)
            df = self.bq.query(fallback_q, job_config=job_config).to_dataframe()
            records = df.to_dict(orient="records")
            for r in records:
                if "date" in r and r["date"] is not None:
                    r["date"] = str(r["date"])
            return records

    def query_macro_load_history(
        self, user_id: str, group_by: str = "weekly", limit_months: int = 6
    ) -> list[dict[str, Any]]:
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "recent_activities")
        time_trunc = (
            "DATE_TRUNC(DATE(TIMESTAMP_SECONDS(date)), WEEK)"
            if group_by == "weekly"
            else "DATE_TRUNC(DATE(TIMESTAMP_SECONDS(date)), MONTH)"
        )
        query = Template("""
            SELECT
                $time_trunc AS period,
                COUNT(id) AS total_sessions,
                COALESCE(SUM(distance_m), 0) / 1000.0 AS total_distance_km,
                COALESCE(SUM(duration_sec), 0) / 3600.0 AS total_hours,
                0 AS total_trimp,
                COALESCE(AVG(avg_hr), 0) AS avg_hr
            FROM `$table_id`
            WHERE user_id = @user_id AND DATE(TIMESTAMP_SECONDS(date)) >= DATE_SUB(CURRENT_DATE(), INTERVAL @limit_months MONTH)
            GROUP BY period
            ORDER BY period ASC
        """).substitute(time_trunc=time_trunc, table_id=table_id)
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
                bigquery.ScalarQueryParameter("limit_months", "INT64", int(limit_months)),
            ]
        )
        df = self.bq.query(query, job_config=job_config).to_dataframe()
        return df.to_dict(orient="records")

    # --- Vector Search / RAG ---
    def search_knowledge_vectors(
        self, query_vector: list[float], top_k: int = 5
    ) -> list[dict[str, Any]]:
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, self.knowledge_table)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError(f"top_k must be a positive integer, got: {top_k!r}")
        sql = Template("""
        SELECT base.content, base.metadata, distance
        FROM VECTOR_SEARCH(
          TABLE `$table_id`,
          'embedding',
          (SELECT @embedding AS embedding),
          top_k => $top_k,
          distance_type => 'COSINE'
        )
        """).substitute(table_id=table_id, top_k=str(top_k))
        job_config = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ArrayQueryParameter("embedding", "FLOAT64", query_vector)]
        )
        results = self.bq.query(sql, job_config=job_config).result()
        output = []
        for row in results:
            output.append({"content": row.content, "score": 1.0 - getattr(row, "distance", 0.0)})
        return output

    # --- API Keys & Multi-Tenant Auth ---
    def _hash_key(self, api_key: str) -> str:
        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()

    def create_api_key(self, user_id: str, name: str = "default") -> str:
        raw_key = f"bio_{secrets.token_urlsafe(32)}"
        key_hash = self._hash_key(raw_key)
        key_id = str(uuid.uuid4())
        now = datetime.now(UTC)

        self.db.collection("api_keys").document(key_id).set(
            {
                "key_id": key_id,
                "user_id": user_id,
                "key_hash": key_hash,
                "name": name,
                "is_active": True,
                "created_at": now,
            }
        )
        return raw_key

    def validate_api_key(self, api_key: str, user_id: str) -> bool:
        key_hash = self._hash_key(api_key)
        docs = (
            self.db.collection("api_keys")
            .where(filter=FieldFilter("user_id", "==", user_id))
            .where(filter=FieldFilter("key_hash", "==", key_hash))
            .where(filter=FieldFilter("is_active", "==", True))
            .limit(1)
            .stream()
        )
        return len(list(docs)) > 0

    def list_users(self, force_refresh: bool = False) -> list[str]:
        """Retrieves list of active athlete/user IDs from Firestore, caching results for 5 mins."""
        now = time.time()
        if not force_refresh and self._users_cache:
            cache_time, cached_users = self._users_cache
            if now - cache_time < 300:
                return cached_users

        users = set()
        try:
            for doc in self.db.collection("user_profiles").stream():
                if doc.id:
                    users.add(doc.id)
        except Exception as e:
            log.warning(f"Could not list users from Firestore: {e}")

        # Only query BigQuery as a fallback if Firestore returned nothing
        if not users:
            try:
                table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "recent_activities")
                query = Template("SELECT DISTINCT user_id FROM `$table_id`").substitute(
                    table_id=table_id
                )
                df = self.bq.query(query).to_dataframe()
                for u in df["user_id"].dropna():
                    users.add(str(u))
            except Exception as e:
                log.warning(f"Could not list users from recent_activities: {e}")

            try:
                table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "daily_physiology")
                query = Template("SELECT DISTINCT user_id FROM `$table_id`").substitute(
                    table_id=table_id
                )
                df = self.bq.query(query).to_dataframe()
                for u in df["user_id"].dropna():
                    users.add(str(u))
            except Exception as e:
                log.warning(f"Could not list users from daily_physiology: {e}")

        if not users:
            users.add(os.getenv("DEFAULT_USER_ID", "default_user"))
        result = sorted(users)
        self._users_cache = (now, result)
        return result

    def delete_user_data(self, user_id: str) -> dict[str, Any]:
        """Stubs delete_user_data for GCPStorageEngine."""
        log.warning(f"delete_user_data called on GCP engine for {user_id}")
        return {"status": "gcp_deletion_not_implemented", "user_id": user_id}

    # --- Proactive Alert Dispatch Log ---
    def is_alert_dispatched(self, alert_key: str, data_date: Any = None) -> bool:
        """Checks if an alert has already been dispatched with this idempotency key.
        Always filters by data_date to leverage BigQuery partition pruning (Free-tier restriction).
        """
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "alert_dispatch_log")
        if data_date is not None:
            date_str = str(data_date)[:10]
            query = Template("""
                SELECT 1
                FROM `$table_id`
                WHERE data_date = @data_date AND alert_key = @alert_key
                LIMIT 1
            """).substitute(table_id=table_id)
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("data_date", "DATE", date_str),
                    bigquery.ScalarQueryParameter("alert_key", "STRING", alert_key),
                ]
            )
        else:
            query = Template("""
                SELECT 1
                FROM `$table_id`
                WHERE data_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY) AND alert_key = @alert_key
                LIMIT 1
            """).substitute(table_id=table_id)
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("alert_key", "STRING", alert_key),
                ]
            )
        try:
            results = list(self.bq.query(query, job_config=job_config).result())
            return len(results) > 0
        except Exception as e:
            log.warning(f"Failed to check alert dispatch in BigQuery: {e}")
            return False

    def record_alert_dispatch(
        self,
        alert_key: str,
        alert_type: str,
        data_date: Any,
        payload_hash: str,
        channel: str,
        user_id: str,
        sent_at: Any = None,
    ) -> None:
        """Records a dispatched alert into alert_dispatch_log using DML INSERT (free tier compliant)."""
        table_id = _safe_bq_table_id(self.project_id, self.dataset_id, "alert_dispatch_log")
        date_str = str(data_date)[:10]
        if sent_at is None:
            ts_str: str = datetime.now(UTC).isoformat()
        elif hasattr(sent_at, "isoformat"):
            ts_str = str(sent_at.isoformat())
        else:
            ts_str = str(sent_at)

        query = Template("""
            INSERT INTO `$table_id` (alert_key, alert_type, data_date, payload_hash, sent_at, channel, user_id)
            VALUES (@alert_key, @alert_type, @data_date, @payload_hash, @sent_at, @channel, @user_id)
        """).substitute(table_id=table_id)
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("alert_key", "STRING", alert_key),
                bigquery.ScalarQueryParameter("alert_type", "STRING", alert_type),
                bigquery.ScalarQueryParameter("data_date", "DATE", date_str),
                bigquery.ScalarQueryParameter("payload_hash", "STRING", payload_hash),
                bigquery.ScalarQueryParameter("sent_at", "TIMESTAMP", ts_str),
                bigquery.ScalarQueryParameter("channel", "STRING", channel),
                bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
            ]
        )
        try:
            self.bq.query(query, job_config=job_config).result()
            log.info(
                f"✅ Recorded alert dispatch: {alert_key} ({alert_type}) for user {user_id} on {date_str}"
            )
        except Exception as e:
            log.error(f"❌ Failed to record alert dispatch in BigQuery: {e}")
            raise

    # --- Gamification State ---
    def get_gamification_state(self, user_id: str) -> dict[str, Any]:
        doc = self.db.collection("gamification_state").document(user_id).get()
        if getattr(doc, "exists", False):
            data: Any = getattr(doc, "to_dict", dict)()
            return dict(data) if isinstance(data, dict) else {}
        return {}

    def save_gamification_state(self, user_id: str, state: dict[str, Any]) -> None:
        payload = {**state, "updated_at": datetime.now(UTC).isoformat()}
        self.db.collection("gamification_state").document(user_id).set(payload, merge=True)
