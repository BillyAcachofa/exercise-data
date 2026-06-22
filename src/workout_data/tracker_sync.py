from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from workout_data.fit import ParsedRun, compute_binary_content_hash
from workout_data.hevy_text import _split_exercise_name
from workout_data.hevy_text import ParsedWorkout, compute_content_hash, to_dict
from workout_data.tracker_api import (
    ExerciseTrackerClient,
    ExerciseTrackerNotFoundError,
)


def migrate_local_data(
    conn: sqlite3.Connection,
    client: ExerciseTrackerClient,
    *,
    verify: bool,
) -> dict[str, object]:
    health = client.healthz()
    if health.get("status") != "ok":
        raise ValueError(f"exercise-tracker health check failed: {health}")

    existing_workouts = client.list_workouts(limit=1).get("items") or []
    existing_runs = client.list_runs(limit=1).get("items") or []
    if existing_workouts or existing_runs:
        raise ValueError(
            "exercise-tracker is not empty; migration command is intentionally empty-target only"
        )

    workouts = load_hevy_tracker_workouts(conn)
    runs = load_tracker_runs(conn)
    created_workout_ids: list[int] = []
    created_run_ids: list[int] = []

    for payload in workouts:
        created = client.create_workout(payload)
        created_workout_ids.append(int(created["id"]))

    for payload in runs:
        created = client.create_run(payload)
        created_run_ids.append(int(created["id"]))

    result: dict[str, object] = {
        "status": "migrated",
        "workout_count": len(workouts),
        "run_count": len(runs),
        "created_workout_ids": created_workout_ids,
        "created_run_ids": created_run_ids,
    }
    if verify:
        result["verification"] = verify_migration(
            conn,
            client,
            workout_ids=created_workout_ids,
            run_ids=created_run_ids,
        )
    return result


def sync_hevy_tracker_for_sync_run(
    conn: sqlite3.Connection,
    client: ExerciseTrackerClient,
    *,
    sync_run_id: int,
    mode: str,
    verify: bool,
) -> dict[str, object]:
    changed_workouts = load_hevy_tracker_workouts(
        conn,
        source_sync_run_id=sync_run_id,
    )
    deleted_external_ids = load_deleted_hevy_tracker_workout_ids(
        conn,
        source_sync_run_id=sync_run_id,
    )
    target_external_ids = {
        str(workout["external_id"])
        for workout in changed_workouts
        if workout.get("external_id")
    }
    target_external_ids.update(deleted_external_ids)
    remote_index = index_remote_hevy_workouts(
        client,
        target_external_ids=target_external_ids,
    )

    created_ids: list[int] = []
    updated_ids: list[int] = []
    deleted_ids: list[int] = []
    verified_ids: list[int] = []

    for payload in changed_workouts:
        external_id = _optional_text(payload.get("external_id"))
        if external_id is None:
            raise ValueError("Hevy tracker payload missing external_id.")
        tracker_id = remote_index.get(external_id)
        if tracker_id is None:
            created = client.create_workout(payload)
            tracker_id = int(created["id"])
            created_ids.append(tracker_id)
        else:
            client.update_workout(tracker_id, payload)
            updated_ids.append(tracker_id)
        remote_index[external_id] = tracker_id
        if verify:
            remote = client.get_workout(tracker_id)
            expected = normalize_workout_payload(payload)
            actual = normalize_workout_detail(remote)
            if expected != actual:
                raise ValueError(
                    "Hevy tracker verification failed for "
                    f"external_id={external_id!r} tracker_id={tracker_id}"
                )
            verified_ids.append(tracker_id)

    for external_id in deleted_external_ids:
        tracker_id = remote_index.get(external_id)
        if tracker_id is None:
            continue
        client.delete_workout(tracker_id)
        deleted_ids.append(tracker_id)
        if verify:
            try:
                client.get_workout(tracker_id)
            except ExerciseTrackerNotFoundError:
                verified_ids.append(tracker_id)
            else:
                raise ValueError(
                    "Hevy tracker deletion verification failed for "
                    f"external_id={external_id!r} tracker_id={tracker_id}"
                )

    return {
        "status": "synced",
        "mode": mode,
        "workout_count": len(changed_workouts),
        "deleted_count": len(deleted_external_ids),
        "created_count": len(created_ids),
        "updated_count": len(updated_ids),
        "tracker_deleted_count": len(deleted_ids),
        "verified_count": len(verified_ids),
        "created_ids": created_ids,
        "updated_ids": updated_ids,
        "deleted_ids": deleted_ids,
    }


def verify_local_data(
    conn: sqlite3.Connection,
    client: ExerciseTrackerClient,
) -> dict[str, object]:
    hevy_workouts = load_hevy_tracker_workouts(conn)
    hevy_remote_index = index_remote_hevy_workouts(client)
    hevy_remote_by_external_id = {
        external_id: normalize_workout_detail(client.get_workout(tracker_id))
        for external_id, tracker_id in hevy_remote_index.items()
    }
    for payload in hevy_workouts:
        external_id = _optional_text(payload.get("external_id"))
        if external_id is None:
            raise ValueError("Local Hevy workout payload missing external_id.")
        actual = hevy_remote_by_external_id.get(external_id)
        if actual is None:
            raise ValueError(f"Tracker missing Hevy workout external_id={external_id!r}")
        expected = normalize_workout_payload(payload)
        if expected != actual:
            raise ValueError(
                f"Tracker mismatch for Hevy workout external_id={external_id!r}"
            )

    runs = load_tracker_runs(conn)
    run_remote_index = index_remote_runs(client)
    run_remote_by_external_id = {
        external_id: normalize_run_detail(client.get_run(tracker_id))
        for external_id, tracker_id in run_remote_index.items()
    }
    for payload in runs:
        external_id = _optional_text(payload.get("external_id"))
        if external_id is None:
            raise ValueError("Local run payload missing external_id.")
        actual = run_remote_by_external_id.get(external_id)
        if actual is None:
            raise ValueError(f"Tracker missing run external_id={external_id!r}")
        expected = normalize_run_payload(payload)
        if expected != actual:
            raise ValueError(f"Tracker mismatch for run external_id={external_id!r}")

    if len(hevy_remote_by_external_id) != len(hevy_workouts):
        raise ValueError(
            "Tracker Hevy workout count did not match local hevy_api workout count."
        )
    if len(run_remote_by_external_id) != len(runs):
        raise ValueError("Tracker run count did not match local run count.")

    return {
        "status": "verified",
        "workout_count": len(hevy_workouts),
        "run_count": len(runs),
    }


def build_tracker_workout_from_hevy_text(
    raw_text: str,
    parsed: ParsedWorkout,
) -> dict[str, object]:
    return {
        "title": parsed.title,
        "started_at": _normalize_time(parsed.started_at),
        "ended_at": None,
        "notes": None,
        "source_type": parsed.source,
        "source_ref": parsed.source_url,
        "external_id": compute_content_hash(raw_text),
        "raw_payload": to_dict(parsed),
        "exercises": [
            {
                "order_index": exercise.order_index,
                "display_name": exercise.display_name,
                "base_name": exercise.base_name,
                "modifier": exercise.modifier,
                "notes": None,
                "external_id": None,
                "raw_payload": {
                    "display_name": exercise.display_name,
                    "base_name": exercise.base_name,
                    "modifier": exercise.modifier,
                },
                "sets": [
                    {
                        "set_number": item.set_number,
                        "set_type": None,
                        "distance_km": item.distance_km,
                        "weight_kg": _optional_float(item.weight_kg),
                        "reps": _optional_float(item.reps),
                        "duration_seconds": _optional_float(item.duration_seconds),
                        "rpe": None,
                        "custom_metric": None,
                        "raw_payload": {
                            "set_number": item.set_number,
                            "distance_km": item.distance_km,
                            "weight_kg": item.weight_kg,
                            "reps": item.reps,
                            "duration_seconds": item.duration_seconds,
                        },
                    }
                    for item in exercise.sets
                ],
            }
            for exercise in parsed.exercises
        ],
    }


def build_tracker_run_from_parsed_fit(
    raw_bytes: bytes,
    parsed: ParsedRun,
) -> dict[str, object]:
    return {
        "title": parsed.title,
        "sport": parsed.sport,
        "sub_sport": parsed.sub_sport,
        "started_at": _normalize_time(parsed.started_at),
        "ended_at": _normalize_time(parsed.ended_at),
        "duration_seconds": parsed.duration_seconds,
        "distance_m": parsed.distance_m,
        "total_calories": parsed.total_calories,
        "total_ascent_m": parsed.total_ascent_m,
        "total_descent_m": parsed.total_descent_m,
        "start_lat": parsed.start_lat,
        "start_lon": parsed.start_lon,
        "end_lat": parsed.end_lat,
        "end_lon": parsed.end_lon,
        "source_type": parsed.source,
        "source_ref": parsed.source_url or parsed.filename,
        "external_id": compute_binary_content_hash(raw_bytes),
        "raw_payload": {
            "source": parsed.source,
            "source_url": parsed.source_url,
            "filename": parsed.filename,
            "content_hash": compute_binary_content_hash(raw_bytes),
        },
        "points": [
            {
                "point_index": point.point_index + 1,
                "recorded_at": _normalize_time(point.recorded_at),
                "lat": point.lat,
                "lon": point.lon,
                "altitude_m": point.altitude_m,
                "distance_m_from_start": point.distance_m_from_start,
                "speed_m_s": point.speed_m_s,
            }
            for point in parsed.points
        ],
    }


def verify_migration(
    conn: sqlite3.Connection,
    client: ExerciseTrackerClient,
    *,
    workout_ids: list[int],
    run_ids: list[int],
) -> dict[str, object]:
    workouts = load_hevy_tracker_workouts(conn)
    runs = load_tracker_runs(conn)
    if len(workouts) != len(workout_ids):
        raise ValueError("Workout verification id count did not match local payload count.")
    if len(runs) != len(run_ids):
        raise ValueError("Run verification id count did not match local payload count.")

    for payload, tracker_id in zip(workouts, workout_ids, strict=True):
        remote = client.get_workout(tracker_id)
        expected = normalize_workout_payload(payload)
        actual = normalize_workout_detail(remote)
        if expected != actual:
            raise ValueError(
                f"Workout verification failed for tracker id {tracker_id} "
                f"external_id={payload.get('external_id')!r}"
            )

    for payload, tracker_id in zip(runs, run_ids, strict=True):
        remote = client.get_run(tracker_id)
        expected = normalize_run_payload(payload)
        actual = normalize_run_detail(remote)
        if expected != actual:
            raise ValueError(
                f"Run verification failed for tracker id {tracker_id} "
                f"external_id={payload.get('external_id')!r}"
            )

    return {
        "status": "verified",
        "workout_count": len(workouts),
        "run_count": len(runs),
    }


def load_hevy_tracker_workouts(
    conn: sqlite3.Connection,
    *,
    source_sync_run_id: int | None = None,
) -> list[dict[str, object]]:
    workouts: list[dict[str, object]] = []
    query = """
        SELECT id, hevy_workout_id, title, description, start_time, end_time, raw_json
        FROM hevy_api_workouts
        WHERE deleted_at IS NULL
    """
    params: tuple[object, ...] = ()
    if source_sync_run_id is not None:
        query = f"{query} AND source_sync_run_id = ?"
        params = (source_sync_run_id,)
    query = f"{query} ORDER BY start_time, id"
    workout_rows = conn.execute(
        query,
        params,
    ).fetchall()

    for workout_row in workout_rows:
        workout_id = int(workout_row["id"])
        exercises: list[dict[str, object]] = []
        exercise_rows = conn.execute(
            """
            SELECT id, order_index, title, notes, exercise_template_id, raw_json
            FROM hevy_api_workout_exercises
            WHERE workout_id = ?
            ORDER BY order_index, id
            """,
            (workout_id,),
        ).fetchall()

        for exercise_row in exercise_rows:
            display_name = str(exercise_row["title"])
            _, base_name, modifier = _split_exercise_name(display_name)
            sets: list[dict[str, object]] = []
            set_rows = conn.execute(
                """
                SELECT
                    set_index,
                    set_type,
                    weight_kg,
                    reps,
                    distance_meters,
                    duration_seconds,
                    rpe,
                    custom_metric,
                    raw_json
                FROM hevy_api_exercise_sets
                WHERE workout_exercise_id = ?
                ORDER BY set_index, id
                """,
                (int(exercise_row["id"]),),
            ).fetchall()
            for set_row in set_rows:
                distance_meters = set_row["distance_meters"]
                sets.append(
                    {
                        "set_number": int(set_row["set_index"]) + 1,
                        "set_type": _optional_text(set_row["set_type"]),
                        "distance_km": (
                            float(distance_meters) / 1000.0
                            if distance_meters is not None
                            else None
                        ),
                        "weight_kg": _optional_float(set_row["weight_kg"]),
                        "reps": _optional_float(set_row["reps"]),
                        "duration_seconds": _optional_float(set_row["duration_seconds"]),
                        "rpe": _optional_float(set_row["rpe"]),
                        "custom_metric": _optional_float(set_row["custom_metric"]),
                        "raw_payload": json.loads(str(set_row["raw_json"])),
                    }
                )

            exercises.append(
                {
                    "order_index": int(exercise_row["order_index"]) + 1,
                    "display_name": display_name,
                    "base_name": base_name,
                    "modifier": modifier,
                    "notes": _optional_text(exercise_row["notes"]),
                    "external_id": _optional_text(exercise_row["exercise_template_id"]),
                    "raw_payload": json.loads(str(exercise_row["raw_json"])),
                    "sets": sets,
                }
            )

        workouts.append(
            {
                "title": str(workout_row["title"]),
                "started_at": _normalize_time(str(workout_row["start_time"])),
                "ended_at": _normalize_time(str(workout_row["end_time"])),
                "notes": _optional_text(workout_row["description"]),
                "source_type": "hevy_api",
                "source_ref": f"https://hevy.com/workout/{workout_row['hevy_workout_id']}",
                "external_id": str(workout_row["hevy_workout_id"]),
                "raw_payload": json.loads(str(workout_row["raw_json"])),
                "exercises": exercises,
            }
        )

    return workouts


def load_deleted_hevy_tracker_workout_ids(
    conn: sqlite3.Connection,
    *,
    source_sync_run_id: int,
) -> list[str]:
    rows = conn.execute(
        """
        SELECT hevy_workout_id
        FROM hevy_api_deleted_workouts
        WHERE source_sync_run_id = ?
        ORDER BY hevy_workout_id
        """,
        (source_sync_run_id,),
    ).fetchall()
    return [str(row["hevy_workout_id"]) for row in rows]


def load_tracker_runs(conn: sqlite3.Connection) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    run_rows = conn.execute(
        """
        SELECT
            r.id,
            r.title,
            r.sport,
            r.sub_sport,
            r.started_at,
            r.ended_at,
            r.duration_seconds,
            r.distance_m,
            r.total_calories,
            r.total_ascent_m,
            r.total_descent_m,
            r.start_lat,
            r.start_lon,
            r.end_lat,
            r.end_lon,
            rf.source,
            rf.source_url,
            rf.filename,
            rf.content_hash
        FROM runs r
        JOIN raw_fit_imports rf ON rf.id = r.raw_import_id
        ORDER BY r.started_at, r.id
        """
    ).fetchall()

    for run_row in run_rows:
        points = [
            {
                "point_index": int(point_row["point_index"]) + 1,
                "recorded_at": _normalize_time(str(point_row["recorded_at"])),
                "lat": float(point_row["lat"]),
                "lon": float(point_row["lon"]),
                "altitude_m": _optional_float(point_row["altitude_m"]),
                "distance_m_from_start": _optional_float(point_row["distance_m_from_start"]),
                "speed_m_s": _optional_float(point_row["speed_m_s"]),
            }
            for point_row in conn.execute(
                """
                SELECT
                    point_index,
                    recorded_at,
                    lat,
                    lon,
                    altitude_m,
                    distance_m_from_start,
                    speed_m_s
                FROM run_points
                WHERE run_id = ?
                ORDER BY point_index, id
                """,
                (int(run_row["id"]),),
            ).fetchall()
        ]

        source_url = _optional_text(run_row["source_url"])
        filename = _optional_text(run_row["filename"])
        runs.append(
            {
                "title": str(run_row["title"]),
                "sport": str(run_row["sport"]),
                "sub_sport": _optional_text(run_row["sub_sport"]),
                "started_at": _normalize_time(str(run_row["started_at"])),
                "ended_at": _normalize_time(str(run_row["ended_at"])),
                "duration_seconds": float(run_row["duration_seconds"]),
                "distance_m": float(run_row["distance_m"]),
                "total_calories": _optional_int(run_row["total_calories"]),
                "total_ascent_m": _optional_float(run_row["total_ascent_m"]),
                "total_descent_m": _optional_float(run_row["total_descent_m"]),
                "start_lat": _optional_float(run_row["start_lat"]),
                "start_lon": _optional_float(run_row["start_lon"]),
                "end_lat": _optional_float(run_row["end_lat"]),
                "end_lon": _optional_float(run_row["end_lon"]),
                "source_type": str(run_row["source"]),
                "source_ref": source_url or filename,
                "external_id": str(run_row["content_hash"]),
                "raw_payload": {
                    "source": str(run_row["source"]),
                    "source_url": source_url,
                    "filename": filename,
                    "content_hash": str(run_row["content_hash"]),
                },
                "points": points,
            }
        )

    return runs


def normalize_workout_payload(payload: dict[str, object]) -> dict[str, object]:
    return {
        "title": str(payload["title"]),
        "started_at": _normalize_time(str(payload["started_at"])),
        "ended_at": _normalize_optional_time(payload.get("ended_at")),
        "notes": _optional_text(payload.get("notes")),
        "source_type": str(payload["source_type"]),
        "source_ref": _optional_text(payload.get("source_ref")),
        "external_id": _optional_text(payload.get("external_id")),
        "exercises": [
            {
                "order_index": int(exercise["order_index"]),
                "display_name": str(exercise["display_name"]),
                "base_name": str(exercise["base_name"]),
                "modifier": _optional_text(exercise.get("modifier")),
                "notes": _optional_text(exercise.get("notes")),
                "sets": [
                    {
                        "set_number": int(set_payload["set_number"]),
                        "set_type": _optional_text(set_payload.get("set_type")),
                        "distance_km": _optional_float(set_payload.get("distance_km")),
                        "weight_kg": _optional_float(set_payload.get("weight_kg")),
                        "reps": _optional_float(set_payload.get("reps")),
                        "duration_seconds": _optional_float(
                            set_payload.get("duration_seconds")
                        ),
                        "rpe": _optional_float(set_payload.get("rpe")),
                        "custom_metric": _optional_float(set_payload.get("custom_metric")),
                    }
                    for set_payload in exercise["sets"]
                ],
            }
            for exercise in payload["exercises"]
        ],
    }


def normalize_workout_detail(detail: dict[str, object]) -> dict[str, object]:
    return {
        "title": str(detail["title"]),
        "started_at": _normalize_time(str(detail["started_at"])),
        "ended_at": _normalize_optional_time(detail.get("ended_at")),
        "notes": _optional_text(detail.get("notes")),
        "source_type": str(detail["source_type"]),
        "source_ref": _optional_text(detail.get("source_ref")),
        "external_id": _optional_text(detail.get("external_id")),
        "exercises": [
            {
                "order_index": int(exercise["order_index"]),
                "display_name": str(exercise["display_name"]),
                "base_name": str(exercise["base_name"]),
                "modifier": _optional_text(exercise.get("modifier")),
                "notes": _optional_text(exercise.get("notes")),
                "sets": [
                    {
                        "set_number": int(set_payload["set_number"]),
                        "set_type": _optional_text(set_payload.get("set_type")),
                        "distance_km": _optional_float(set_payload.get("distance_km")),
                        "weight_kg": _optional_float(set_payload.get("weight_kg")),
                        "reps": _optional_float(set_payload.get("reps")),
                        "duration_seconds": _optional_float(
                            set_payload.get("duration_seconds")
                        ),
                        "rpe": _optional_float(set_payload.get("rpe")),
                        "custom_metric": _optional_float(set_payload.get("custom_metric")),
                    }
                    for set_payload in exercise.get("sets", [])
                ],
            }
            for exercise in detail.get("exercises", [])
        ],
    }


def normalize_run_payload(payload: dict[str, object]) -> dict[str, object]:
    return {
        "title": str(payload["title"]),
        "sport": str(payload["sport"]),
        "sub_sport": _optional_text(payload.get("sub_sport")),
        "started_at": _normalize_time(str(payload["started_at"])),
        "ended_at": _normalize_time(str(payload["ended_at"])),
        "duration_seconds": _optional_float(payload.get("duration_seconds")),
        "distance_m": _optional_float(payload.get("distance_m")),
        "total_calories": _optional_int(payload.get("total_calories")),
        "total_ascent_m": _optional_float(payload.get("total_ascent_m")),
        "total_descent_m": _optional_float(payload.get("total_descent_m")),
        "start_lat": _optional_float(payload.get("start_lat")),
        "start_lon": _optional_float(payload.get("start_lon")),
        "end_lat": _optional_float(payload.get("end_lat")),
        "end_lon": _optional_float(payload.get("end_lon")),
        "source_type": str(payload["source_type"]),
        "source_ref": _optional_text(payload.get("source_ref")),
        "external_id": _optional_text(payload.get("external_id")),
        "points": [
            {
                "point_index": int(point["point_index"]),
                "recorded_at": _normalize_time(str(point["recorded_at"])),
                "lat": _optional_float(point.get("lat")),
                "lon": _optional_float(point.get("lon")),
                "altitude_m": _optional_float(point.get("altitude_m")),
                "distance_m_from_start": _optional_float(
                    point.get("distance_m_from_start")
                ),
                "speed_m_s": _optional_float(point.get("speed_m_s")),
            }
            for point in payload.get("points", [])
        ],
    }


def normalize_run_detail(detail: dict[str, object]) -> dict[str, object]:
    return {
        "title": str(detail["title"]),
        "sport": str(detail["sport"]),
        "sub_sport": _optional_text(detail.get("sub_sport")),
        "started_at": _normalize_time(str(detail["started_at"])),
        "ended_at": _normalize_time(str(detail["ended_at"])),
        "duration_seconds": _optional_float(detail.get("duration_seconds")),
        "distance_m": _optional_float(detail.get("distance_m")),
        "total_calories": _optional_int(detail.get("total_calories")),
        "total_ascent_m": _optional_float(detail.get("total_ascent_m")),
        "total_descent_m": _optional_float(detail.get("total_descent_m")),
        "start_lat": _optional_float(detail.get("start_lat")),
        "start_lon": _optional_float(detail.get("start_lon")),
        "end_lat": _optional_float(detail.get("end_lat")),
        "end_lon": _optional_float(detail.get("end_lon")),
        "source_type": str(detail["source_type"]),
        "source_ref": _optional_text(detail.get("source_ref")),
        "external_id": _optional_text(detail.get("external_id")),
        "points": [
            {
                "point_index": int(point["point_index"]),
                "recorded_at": _normalize_time(str(point["recorded_at"])),
                "lat": _optional_float(point.get("lat")),
                "lon": _optional_float(point.get("lon")),
                "altitude_m": _optional_float(point.get("altitude_m")),
                "distance_m_from_start": _optional_float(
                    point.get("distance_m_from_start")
                ),
                "speed_m_s": _optional_float(point.get("speed_m_s")),
            }
            for point in detail.get("points", [])
        ],
    }


def index_remote_hevy_workouts(
    client: ExerciseTrackerClient,
    *,
    target_external_ids: set[str] | None = None,
) -> dict[str, int]:
    return _index_remote_resources(
        list_payload=client.list_workouts(limit=100),
        get_detail=client.get_workout,
        source_type="hevy_api",
        target_external_ids=target_external_ids,
    )


def index_remote_runs(client: ExerciseTrackerClient) -> dict[str, int]:
    return _index_remote_resources(
        list_payload=client.list_runs(limit=100),
        get_detail=client.get_run,
        source_type=None,
        target_external_ids=None,
    )


def _index_remote_resources(
    *,
    list_payload: dict[str, object],
    get_detail,
    source_type: str | None,
    target_external_ids: set[str] | None,
) -> dict[str, int]:
    items = list_payload.get("items")
    if not isinstance(items, list) or not items:
        return {}

    summaries: list[dict[str, object]] = []
    max_id = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        summaries.append(item)
        try:
            max_id = max(max_id, int(item["id"]))
        except (KeyError, TypeError, ValueError):
            continue

    found: dict[str, int] = {}
    fetched_ids: set[int] = set()
    unresolved = set(target_external_ids or ())

    def maybe_add(detail: dict[str, object]) -> None:
        detail_source_type = _optional_text(detail.get("source_type"))
        if source_type is not None and detail_source_type != source_type:
            return
        external_id = _optional_text(detail.get("external_id"))
        if external_id is None:
            return
        found[external_id] = int(detail["id"])
        unresolved.discard(external_id)

    for summary in summaries:
        try:
            tracker_id = int(summary["id"])
        except (KeyError, TypeError, ValueError):
            continue
        fetched_ids.add(tracker_id)
        try:
            maybe_add(get_detail(tracker_id))
        except ExerciseTrackerNotFoundError:
            continue

    if max_id <= 0 or not unresolved and target_external_ids is not None:
        return found

    for tracker_id in range(max_id, 0, -1):
        if tracker_id in fetched_ids:
            continue
        try:
            maybe_add(get_detail(tracker_id))
        except ExerciseTrackerNotFoundError:
            continue
        if target_external_ids is not None and not unresolved:
            break

    return found


def _normalize_time(value: str) -> str:
    candidate = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(candidate)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _normalize_optional_time(value: object) -> str | None:
    if value is None:
        return None
    text = _optional_text(value)
    if text is None:
        return None
    return _normalize_time(text)


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    return round(float(value), 6)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    return int(value)
