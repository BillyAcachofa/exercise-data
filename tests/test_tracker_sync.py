from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workout_data.db import initialize_schema
from workout_data.tracker_api import ExerciseTrackerNotFoundError
from workout_data.tracker_sync import (
    load_hevy_tracker_workouts,
    load_tracker_runs,
    migrate_local_data,
    sync_hevy_tracker_for_sync_run,
    verify_local_data,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_SQL = (REPO_ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")


class FakeTrackerClient:
    def __init__(self) -> None:
        self.workouts: dict[int, dict[str, object]] = {}
        self.runs: dict[int, dict[str, object]] = {}
        self.next_workout_id = 1
        self.next_run_id = 1

    def healthz(self) -> dict[str, object]:
        return {"status": "ok"}

    def list_workouts(self, *, limit: int = 20) -> dict[str, object]:
        items = sorted(self.workouts.values(), key=lambda item: int(item["id"]), reverse=True)[
            :limit
        ]
        return {"items": items}

    def list_runs(self, *, limit: int = 20) -> dict[str, object]:
        items = sorted(self.runs.values(), key=lambda item: int(item["id"]), reverse=True)[
            :limit
        ]
        return {"items": items}

    def create_workout(self, payload: dict[str, object]) -> dict[str, object]:
        workout_id = self.next_workout_id
        self.next_workout_id += 1
        detail = {
            "id": workout_id,
            "exercise_count": len(payload["exercises"]),
            "set_count": sum(len(exercise["sets"]) for exercise in payload["exercises"]),
            "total_volume_kg": 0.0,
            **payload,
        }
        self.workouts[workout_id] = detail
        return detail

    def get_workout(self, workout_id: int) -> dict[str, object]:
        if workout_id not in self.workouts:
            raise ExerciseTrackerNotFoundError(f"missing workout {workout_id}")
        return self.workouts[workout_id]

    def update_workout(self, workout_id: int, payload: dict[str, object]) -> dict[str, object]:
        if workout_id not in self.workouts:
            raise KeyError(workout_id)
        detail = {
            "id": workout_id,
            "exercise_count": len(payload["exercises"]),
            "set_count": sum(len(exercise["sets"]) for exercise in payload["exercises"]),
            "total_volume_kg": 0.0,
            **payload,
        }
        self.workouts[workout_id] = detail
        return detail

    def delete_workout(self, workout_id: int) -> None:
        self.workouts.pop(workout_id, None)

    def create_run(self, payload: dict[str, object]) -> dict[str, object]:
        run_id = self.next_run_id
        self.next_run_id += 1
        detail = {
            "id": run_id,
            **payload,
        }
        self.runs[run_id] = detail
        return detail

    def get_run(self, run_id: int) -> dict[str, object]:
        return self.runs[run_id]


class TrackerSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        initialize_schema(self.conn, SCHEMA_SQL)
        self._insert_sample_hevy_workout()
        self._insert_sample_run()

    def tearDown(self) -> None:
        self.conn.close()

    def test_load_hevy_tracker_workouts_builds_canonical_payload(self) -> None:
        workouts = load_hevy_tracker_workouts(self.conn)

        self.assertEqual(len(workouts), 1)
        workout = workouts[0]
        self.assertEqual(workout["source_type"], "hevy_api")
        self.assertEqual(workout["external_id"], "hevy-1")
        self.assertEqual(workout["source_ref"], "https://hevy.com/workout/hevy-1")
        self.assertEqual(workout["notes"], "Top set felt good")
        self.assertEqual(workout["exercises"][0]["base_name"], "Lat Pulldown")
        self.assertEqual(workout["exercises"][0]["modifier"], "Cable")
        self.assertEqual(workout["exercises"][0]["sets"][1]["set_number"], 2)

    def test_load_tracker_runs_builds_canonical_payload(self) -> None:
        runs = load_tracker_runs(self.conn)

        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run["source_type"], "fit_url")
        self.assertEqual(run["external_id"], "fit-hash-1")
        self.assertEqual(run["source_ref"], "https://example.com/run.fit")
        self.assertEqual(len(run["points"]), 2)
        self.assertEqual(run["points"][0]["point_index"], 1)

    def test_migrate_local_data_posts_and_verifies(self) -> None:
        client = FakeTrackerClient()

        result = migrate_local_data(self.conn, client, verify=True)

        self.assertEqual(result["status"], "migrated")
        self.assertEqual(result["workout_count"], 1)
        self.assertEqual(result["run_count"], 1)
        self.assertEqual(result["created_workout_ids"], [1])
        self.assertEqual(result["created_run_ids"], [1])
        self.assertEqual(result["verification"]["status"], "verified")

    def test_sync_hevy_tracker_for_sync_run_creates_updates_and_deletes(self) -> None:
        client = FakeTrackerClient()
        existing = client.create_workout(
            {
                "title": "Old title",
                "started_at": "2026-06-16T06:14:01+00:00",
                "ended_at": "2026-06-16T07:01:12+00:00",
                "notes": "Old notes",
                "source_type": "hevy_api",
                "source_ref": "https://hevy.com/workout/hevy-1",
                "external_id": "hevy-1",
                "raw_payload": {"id": "hevy-1"},
                "exercises": [
                    {
                        "order_index": 1,
                        "display_name": "Old",
                        "base_name": "Old",
                        "modifier": None,
                        "notes": None,
                        "external_id": None,
                        "raw_payload": {},
                        "sets": [{"set_number": 1, "reps": 1.0}],
                    }
                ],
            }
        )
        deleted = client.create_workout(
            {
                "title": "Deleted remote",
                "started_at": "2026-06-10T06:14:01+00:00",
                "ended_at": "2026-06-10T07:01:12+00:00",
                "notes": None,
                "source_type": "hevy_api",
                "source_ref": "https://hevy.com/workout/hevy-deleted",
                "external_id": "hevy-deleted",
                "raw_payload": {"id": "hevy-deleted"},
                "exercises": [
                    {
                        "order_index": 1,
                        "display_name": "Old",
                        "base_name": "Old",
                        "modifier": None,
                        "notes": None,
                        "external_id": None,
                        "raw_payload": {},
                        "sets": [{"set_number": 1, "reps": 1.0}],
                    }
                ],
            }
        )

        self._insert_second_sync_run_and_delete()

        result = sync_hevy_tracker_for_sync_run(
            self.conn,
            client,
            sync_run_id=2,
            mode="events",
            verify=True,
        )

        self.assertEqual(result["created_count"], 1)
        self.assertEqual(result["updated_count"], 1)
        self.assertEqual(result["tracker_deleted_count"], 1)
        self.assertNotIn(int(deleted["id"]), client.workouts)
        updated = client.get_workout(int(existing["id"]))
        self.assertEqual(updated["title"], "Upper updated")
        self.assertIn("hevy-2", {item["external_id"] for item in client.workouts.values()})

    def test_verify_local_data_matches_remote_tracker(self) -> None:
        client = FakeTrackerClient()
        migrate_local_data(self.conn, client, verify=False)

        result = verify_local_data(self.conn, client)

        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["workout_count"], 1)
        self.assertEqual(result["run_count"], 1)

    def _insert_sample_hevy_workout(self) -> None:
        self.conn.execute(
            """
            INSERT INTO hevy_api_sync_runs (
                id, mode, since, started_at, completed_at, workout_count, deleted_count
            ) VALUES (1, 'full', NULL, '2026-06-22T08:00:00Z', '2026-06-22T08:01:00Z', 1, 0)
            """
        )
        self.conn.execute(
            """
            INSERT INTO hevy_api_workouts (
                id,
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
                raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                1,
                "hevy-1",
                1,
                "Upper",
                "Top set felt good",
                "routine-1",
                "2026-06-16T06:14:01+00:00",
                "2026-06-16T07:01:12+00:00",
                "2026-06-16T07:01:19Z",
                "2026-06-16T07:01:19Z",
                '{"id":"hevy-1","title":"Upper"}',
            ),
        )
        self.conn.execute(
            """
            INSERT INTO hevy_api_workout_exercises (
                id,
                workout_id,
                order_index,
                title,
                notes,
                exercise_template_id,
                superset_id,
                raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                1,
                1,
                0,
                "Lat Pulldown (Cable)",
                "",
                "tpl-1",
                None,
                '{"title":"Lat Pulldown (Cable)"}',
            ),
        )
        self.conn.execute(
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
            (1, 0, "normal", 40.0, 10.0, None, None, None, None, '{"index":0}'),
        )
        self.conn.execute(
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
            (1, 1, "normal", 45.0, 8.0, None, None, None, None, '{"index":1}'),
        )
        self.conn.commit()

    def _insert_sample_run(self) -> None:
        self.conn.execute(
            """
            INSERT INTO raw_fit_imports (
                id,
                source,
                source_url,
                filename,
                content,
                content_hash
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                1,
                "fit_url",
                "https://example.com/run.fit",
                "run.fit",
                b"fit-bytes",
                "fit-hash-1",
            ),
        )
        self.conn.execute(
            """
            INSERT INTO runs (
                id,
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
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                1,
                1,
                "Run",
                "running",
                "street",
                "2026-06-22T06:01:57+00:00",
                "2026-06-22T06:15:38+00:00",
                820.581,
                2464.21,
                210,
                21.0,
                20.0,
                53.83,
                -1.53,
                53.84,
                -1.52,
            ),
        )
        self.conn.execute(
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
            (1, 0, "2026-06-22T06:01:57+00:00", 53.83, -1.53, 100.0, 0.0, 2.0),
        )
        self.conn.execute(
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
            (1, 1, "2026-06-22T06:15:38+00:00", 53.84, -1.52, 101.0, 2464.21, 3.0),
        )
        self.conn.commit()

    def _insert_second_sync_run_and_delete(self) -> None:
        self.conn.execute(
            """
            INSERT INTO hevy_api_sync_runs (
                id, mode, since, started_at, completed_at, workout_count, deleted_count
            ) VALUES (2, 'events', '2026-06-23T08:00:00Z', '2026-06-23T08:00:00Z', '2026-06-23T08:01:00Z', 2, 1)
            """
        )
        self.conn.execute(
            """
            UPDATE hevy_api_workouts
            SET source_sync_run_id = 2,
                title = 'Upper updated',
                description = 'Felt even better',
                raw_json = '{"id":"hevy-1","title":"Upper updated"}'
            WHERE id = 1
            """
        )
        self.conn.execute(
            """
            INSERT INTO hevy_api_workouts (
                id,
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
                raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                2,
                "hevy-2",
                2,
                "Lower",
                "New workout",
                "routine-2",
                "2026-06-18T06:14:01+00:00",
                "2026-06-18T07:01:12+00:00",
                "2026-06-18T07:01:19Z",
                "2026-06-18T07:01:19Z",
                '{"id":"hevy-2","title":"Lower"}',
            ),
        )
        self.conn.execute(
            """
            INSERT INTO hevy_api_workout_exercises (
                id,
                workout_id,
                order_index,
                title,
                notes,
                exercise_template_id,
                superset_id,
                raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                2,
                2,
                0,
                "Leg Press",
                "",
                "tpl-2",
                None,
                '{"title":"Leg Press"}',
            ),
        )
        self.conn.execute(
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
            (2, 0, "normal", 120.0, 12.0, None, None, None, None, '{"index":0}'),
        )
        self.conn.execute(
            """
            INSERT INTO hevy_api_deleted_workouts (
                hevy_workout_id,
                source_sync_run_id,
                deleted_at,
                raw_json
            ) VALUES (?, ?, ?, ?)
            """,
            (
                "hevy-deleted",
                2,
                "2026-06-23T08:00:30Z",
                '{"type":"deleted","id":"hevy-deleted"}',
            ),
        )
        self.conn.commit()


if __name__ == "__main__":
    unittest.main()
