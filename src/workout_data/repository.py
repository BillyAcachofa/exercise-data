from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from workout_data.fit import ParsedRun, compute_binary_content_hash
from workout_data.hevy_text import ParsedWorkout, compute_content_hash


@dataclass(frozen=True)
class ImportResult:
    workout_id: int
    raw_import_id: int
    deduped: bool


@dataclass(frozen=True)
class RunImportResult:
    run_id: int
    raw_import_id: int
    deduped: bool


@dataclass(frozen=True)
class HevyWorkoutSyncResult:
    sync_run_id: int
    mode: str
    workout_count: int
    deleted_count: int
    since: str | None
    completed_at: str


def import_hevy_text(
    conn: sqlite3.Connection,
    raw_text: str,
    parsed: ParsedWorkout,
) -> ImportResult:
    content_hash = compute_content_hash(raw_text)
    existing = conn.execute(
        """
        SELECT w.id AS workout_id, r.id AS raw_import_id
        FROM raw_text_imports r
        JOIN workouts w ON w.raw_import_id = r.id
        WHERE r.content_hash = ?
        """,
        (content_hash,),
    ).fetchone()
    if existing is not None:
        return ImportResult(
            workout_id=int(existing["workout_id"]),
            raw_import_id=int(existing["raw_import_id"]),
            deduped=True,
        )

    with conn:
        cursor = conn.execute(
            """
            INSERT INTO raw_text_imports (source, source_url, content, content_hash)
            VALUES (?, ?, ?, ?)
            """,
            (parsed.source, parsed.source_url, raw_text, content_hash),
        )
        raw_import_id = int(cursor.lastrowid)

        cursor = conn.execute(
            """
            INSERT INTO workouts (raw_import_id, title, started_at)
            VALUES (?, ?, ?)
            """,
            (raw_import_id, parsed.title, parsed.started_at),
        )
        workout_id = int(cursor.lastrowid)

        for exercise in parsed.exercises:
            cursor = conn.execute(
                """
                INSERT INTO workout_exercises (
                    workout_id, order_index, display_name, base_name, modifier
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    workout_id,
                    exercise.order_index,
                    exercise.display_name,
                    exercise.base_name,
                    exercise.modifier,
                ),
            )
            workout_exercise_id = int(cursor.lastrowid)
            for item in exercise.sets:
                conn.execute(
                    """
                    INSERT INTO exercise_sets (
                        workout_exercise_id,
                        set_number,
                        distance_km,
                        weight_kg,
                        reps,
                        duration_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        workout_exercise_id,
                        item.set_number,
                        item.distance_km,
                        item.weight_kg,
                        item.reps,
                        item.duration_seconds,
                    ),
                )

    return ImportResult(
        workout_id=workout_id,
        raw_import_id=raw_import_id,
        deduped=False,
    )


def import_fit_run(
    conn: sqlite3.Connection,
    raw_bytes: bytes,
    parsed: ParsedRun,
) -> RunImportResult:
    content_hash = compute_binary_content_hash(raw_bytes)
    existing = conn.execute(
        """
        SELECT r.id AS run_id, rf.id AS raw_import_id
        FROM raw_fit_imports rf
        JOIN runs r ON r.raw_import_id = rf.id
        WHERE rf.content_hash = ?
        """,
        (content_hash,),
    ).fetchone()
    if existing is not None:
        return RunImportResult(
            run_id=int(existing["run_id"]),
            raw_import_id=int(existing["raw_import_id"]),
            deduped=True,
        )

    with conn:
        cursor = conn.execute(
            """
            INSERT INTO raw_fit_imports (
                source,
                source_url,
                filename,
                content,
                content_hash
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                parsed.source,
                parsed.source_url,
                parsed.filename,
                raw_bytes,
                content_hash,
            ),
        )
        raw_import_id = int(cursor.lastrowid)

        cursor = conn.execute(
            """
            INSERT INTO runs (
                raw_import_id,
                title,
                sport,
                sub_sport,
                started_at,
                ended_at,
                duration_seconds,
                distance_m,
                total_calories,
                total_ascent_m,
                total_descent_m,
                start_lat,
                start_lon,
                end_lat,
                end_lon
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw_import_id,
                parsed.title,
                parsed.sport,
                parsed.sub_sport,
                parsed.started_at,
                parsed.ended_at,
                parsed.duration_seconds,
                parsed.distance_m,
                parsed.total_calories,
                parsed.total_ascent_m,
                parsed.total_descent_m,
                parsed.start_lat,
                parsed.start_lon,
                parsed.end_lat,
                parsed.end_lon,
            ),
        )
        run_id = int(cursor.lastrowid)

        for point in parsed.points:
            conn.execute(
                """
                INSERT INTO run_points (
                    run_id,
                    point_index,
                    recorded_at,
                    lat,
                    lon,
                    altitude_m,
                    distance_m_from_start,
                    speed_m_s
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    point.point_index,
                    point.recorded_at,
                    point.lat,
                    point.lon,
                    point.altitude_m,
                    point.distance_m_from_start,
                    point.speed_m_s,
                ),
            )

    return RunImportResult(
        run_id=run_id,
        raw_import_id=raw_import_id,
        deduped=False,
    )


def sync_hevy_workouts(
    conn: sqlite3.Connection,
    *,
    workouts: list[dict[str, object]],
    mode: str,
    since: str | None = None,
    update_state: bool = True,
) -> HevyWorkoutSyncResult:
    started_at = _utc_now_iso()
    with conn:
        cursor = conn.execute(
            """
            INSERT INTO hevy_api_sync_runs (
                mode,
                since,
                started_at,
                completed_at,
                workout_count,
                deleted_count
            ) VALUES (?, ?, ?, NULL, 0, 0)
            """,
            (mode, since, started_at),
        )
        sync_run_id = int(cursor.lastrowid)
        imported = 0
        for workout in workouts:
            _upsert_hevy_workout(conn, sync_run_id=sync_run_id, workout=workout)
            imported += 1
        completed_at = _utc_now_iso()
        conn.execute(
            """
            UPDATE hevy_api_sync_runs
            SET completed_at = ?, workout_count = ?, deleted_count = 0
            WHERE id = ?
            """,
            (completed_at, imported, sync_run_id),
        )
        if update_state:
            update_hevy_sync_state(
                conn,
                mode=mode,
                completed_at=completed_at,
                since=since,
            )

    return HevyWorkoutSyncResult(
        sync_run_id=sync_run_id,
        mode=mode,
        workout_count=imported,
        deleted_count=0,
        since=since,
        completed_at=completed_at,
    )


def sync_hevy_workout_events(
    conn: sqlite3.Connection,
    *,
    events: list[dict[str, object]],
    since: str,
    update_state: bool = True,
) -> HevyWorkoutSyncResult:
    started_at = _utc_now_iso()
    with conn:
        cursor = conn.execute(
            """
            INSERT INTO hevy_api_sync_runs (
                mode,
                since,
                started_at,
                completed_at,
                workout_count,
                deleted_count
            ) VALUES (?, ?, ?, NULL, 0, 0)
            """,
            ("events", since, started_at),
        )
        sync_run_id = int(cursor.lastrowid)
        imported = 0
        deleted = 0
        for event in events:
            event_type = str(event.get("type") or "").strip().lower()
            if event_type == "updated":
                workout = event.get("workout")
                if not isinstance(workout, dict):
                    raise ValueError("Hevy workout event missing workout payload.")
                _upsert_hevy_workout(conn, sync_run_id=sync_run_id, workout=workout)
                imported += 1
                continue
            if event_type == "deleted":
                workout_id = str(event.get("id") or "").strip()
                if not workout_id:
                    raise ValueError("Hevy deleted workout event missing id.")
                deleted_at = str(event.get("deleted_at") or _utc_now_iso())
                _record_deleted_hevy_workout(
                    conn,
                    sync_run_id=sync_run_id,
                    workout_id=workout_id,
                    deleted_at=deleted_at,
                    raw_event=event,
                )
                deleted += 1
                continue
            raise ValueError(f"Unsupported Hevy workout event type: {event_type!r}")

        completed_at = _utc_now_iso()
        conn.execute(
            """
            UPDATE hevy_api_sync_runs
            SET completed_at = ?, workout_count = ?, deleted_count = ?
            WHERE id = ?
            """,
            (completed_at, imported, deleted, sync_run_id),
        )
        if update_state:
            update_hevy_sync_state(
                conn,
                mode="events",
                completed_at=completed_at,
                since=since,
            )

    return HevyWorkoutSyncResult(
        sync_run_id=sync_run_id,
        mode="events",
        workout_count=imported,
        deleted_count=deleted,
        since=since,
        completed_at=completed_at,
    )


def get_hevy_last_sync_timestamp(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        """
        SELECT last_event_sync_completed_at
        FROM hevy_api_sync_state
        WHERE name = 'workouts'
        """
    ).fetchone()
    if row is None:
        return None
    return str(row["last_event_sync_completed_at"]) if row["last_event_sync_completed_at"] else None


def _upsert_hevy_workout(
    conn: sqlite3.Connection,
    *,
    sync_run_id: int,
    workout: dict[str, object],
) -> None:
    workout_id = str(workout.get("id") or "").strip()
    if not workout_id:
        raise ValueError("Hevy workout payload missing id.")

    title = str(workout.get("title") or "").strip() or "Untitled workout"
    start_time = str(workout.get("start_time") or "").strip()
    end_time = str(workout.get("end_time") or "").strip()
    updated_at = str(workout.get("updated_at") or "").strip()
    created_at = str(workout.get("created_at") or "").strip()
    if not start_time or not end_time or not updated_at or not created_at:
        raise ValueError(f"Hevy workout {workout_id} missing required timestamps.")

    payload_json = _to_json(workout)
    conn.execute(
        """
        INSERT INTO hevy_api_workouts (
            hevy_workout_id,
            source_sync_run_id,
            title,
            description,
            routine_id,
            start_time,
            end_time,
            created_at,
            updated_at,
            deleted_at,
            raw_json,
            imported_at,
            last_synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(hevy_workout_id) DO UPDATE SET
            source_sync_run_id = excluded.source_sync_run_id,
            title = excluded.title,
            description = excluded.description,
            routine_id = excluded.routine_id,
            start_time = excluded.start_time,
            end_time = excluded.end_time,
            created_at = excluded.created_at,
            updated_at = excluded.updated_at,
            deleted_at = NULL,
            raw_json = excluded.raw_json,
            last_synced_at = CURRENT_TIMESTAMP
        """,
        (
            workout_id,
            sync_run_id,
            title,
            _optional_text(workout.get("description")),
            _optional_text(workout.get("routine_id")),
            start_time,
            end_time,
            created_at,
            updated_at,
            payload_json,
        ),
    )
    row = conn.execute(
        "SELECT id FROM hevy_api_workouts WHERE hevy_workout_id = ?",
        (workout_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Failed to locate imported Hevy workout {workout_id}.")
    local_workout_id = int(row["id"])

    conn.execute(
        "DELETE FROM hevy_api_workout_exercises WHERE workout_id = ?",
        (local_workout_id,),
    )

    exercises = workout.get("exercises")
    if exercises is None:
        exercises = []
    if not isinstance(exercises, list):
        raise ValueError(f"Hevy workout {workout_id} exercises was not a list.")

    for exercise in exercises:
        if not isinstance(exercise, dict):
            raise ValueError(f"Hevy workout {workout_id} contained a non-object exercise.")
        cursor = conn.execute(
            """
            INSERT INTO hevy_api_workout_exercises (
                workout_id,
                order_index,
                title,
                notes,
                exercise_template_id,
                superset_id,
                raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                local_workout_id,
                _coerce_int(exercise.get("index"), field_name="exercise.index"),
                str(exercise.get("title") or "").strip() or "Untitled exercise",
                _optional_text(exercise.get("notes")),
                _optional_text(exercise.get("exercise_template_id")),
                _coerce_optional_int(exercise.get("supersets_id")),
                _to_json(exercise),
            ),
        )
        local_exercise_id = int(cursor.lastrowid)
        sets = exercise.get("sets")
        if sets is None:
            sets = []
        if not isinstance(sets, list):
            raise ValueError(
                f"Hevy workout {workout_id} exercise sets payload was not a list."
            )
        for set_payload in sets:
            if not isinstance(set_payload, dict):
                raise ValueError(
                    f"Hevy workout {workout_id} contained a non-object set payload."
                )
            conn.execute(
                """
                INSERT INTO hevy_api_exercise_sets (
                    workout_exercise_id,
                    set_index,
                    set_type,
                    weight_kg,
                    reps,
                    distance_meters,
                    duration_seconds,
                    rpe,
                    custom_metric,
                    raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    local_exercise_id,
                    _coerce_int(set_payload.get("index"), field_name="set.index"),
                    str(set_payload.get("type") or "").strip() or "normal",
                    _coerce_optional_float(set_payload.get("weight_kg")),
                    _coerce_optional_float(set_payload.get("reps")),
                    _coerce_optional_float(set_payload.get("distance_meters")),
                    _coerce_optional_float(set_payload.get("duration_seconds")),
                    _coerce_optional_float(set_payload.get("rpe")),
                    _coerce_optional_float(set_payload.get("custom_metric")),
                    _to_json(set_payload),
                ),
            )

    conn.execute(
        "DELETE FROM hevy_api_deleted_workouts WHERE hevy_workout_id = ?",
        (workout_id,),
    )


def _record_deleted_hevy_workout(
    conn: sqlite3.Connection,
    *,
    sync_run_id: int,
    workout_id: str,
    deleted_at: str,
    raw_event: dict[str, object],
) -> None:
    conn.execute(
        """
        INSERT INTO hevy_api_deleted_workouts (
            hevy_workout_id,
            source_sync_run_id,
            deleted_at,
            raw_json,
            recorded_at
        ) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(hevy_workout_id) DO UPDATE SET
            source_sync_run_id = excluded.source_sync_run_id,
            deleted_at = excluded.deleted_at,
            raw_json = excluded.raw_json,
            recorded_at = CURRENT_TIMESTAMP
        """,
        (workout_id, sync_run_id, deleted_at, _to_json(raw_event)),
    )
    conn.execute(
        """
        UPDATE hevy_api_workouts
        SET deleted_at = ?, last_synced_at = CURRENT_TIMESTAMP
        WHERE hevy_workout_id = ?
        """,
        (deleted_at, workout_id),
    )


def update_hevy_sync_state(
    conn: sqlite3.Connection,
    *,
    mode: str,
    completed_at: str,
    since: str | None,
) -> None:
    row = conn.execute(
        """
        SELECT name FROM hevy_api_sync_state WHERE name = 'workouts'
        """
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO hevy_api_sync_state (
                name,
                last_full_sync_completed_at,
                last_event_sync_since,
                last_event_sync_completed_at
            ) VALUES (?, NULL, NULL, NULL)
            """,
            ("workouts",),
        )
    if mode == "full":
        conn.execute(
            """
            UPDATE hevy_api_sync_state
            SET last_full_sync_completed_at = ?,
                last_event_sync_since = ?,
                last_event_sync_completed_at = ?
            WHERE name = 'workouts'
            """,
            (completed_at, completed_at, completed_at),
        )
        return
    conn.execute(
        """
        UPDATE hevy_api_sync_state
        SET last_event_sync_since = ?,
            last_event_sync_completed_at = ?
        WHERE name = 'workouts'
        """,
        (since, completed_at),
    )


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _to_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _coerce_int(value: object, *, field_name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for {field_name}: {value!r}") from exc


def _coerce_optional_int(value: object) -> int | None:
    if value is None:
        return None
    return int(value)


def _coerce_optional_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)
