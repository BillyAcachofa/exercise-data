from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workout_data.db import initialize_schema
from workout_data.cli import _normalize_create_routine_payload
from workout_data.hevy_api import HevyApiError, HevyClient, resolve_api_key
from workout_data.repository import (
    get_hevy_last_sync_timestamp,
    sync_hevy_workout_events,
    sync_hevy_workouts,
)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS hevy_api_sync_runs (
    id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL,
    since TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    workout_count INTEGER NOT NULL DEFAULT 0,
    deleted_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS hevy_api_sync_state (
    name TEXT PRIMARY KEY,
    last_full_sync_completed_at TEXT,
    last_event_sync_since TEXT,
    last_event_sync_completed_at TEXT
);

CREATE TABLE IF NOT EXISTS hevy_api_workouts (
    id INTEGER PRIMARY KEY,
    hevy_workout_id TEXT NOT NULL UNIQUE,
    source_sync_run_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    routine_id TEXT,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    raw_json TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_synced_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (source_sync_run_id) REFERENCES hevy_api_sync_runs(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS hevy_api_deleted_workouts (
    hevy_workout_id TEXT PRIMARY KEY,
    source_sync_run_id INTEGER NOT NULL,
    deleted_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (source_sync_run_id) REFERENCES hevy_api_sync_runs(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS hevy_api_workout_exercises (
    id INTEGER PRIMARY KEY,
    workout_id INTEGER NOT NULL,
    order_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    notes TEXT,
    exercise_template_id TEXT,
    superset_id INTEGER,
    raw_json TEXT NOT NULL,
    FOREIGN KEY (workout_id) REFERENCES hevy_api_workouts(id) ON DELETE CASCADE,
    UNIQUE (workout_id, order_index)
);

CREATE TABLE IF NOT EXISTS hevy_api_exercise_sets (
    id INTEGER PRIMARY KEY,
    workout_exercise_id INTEGER NOT NULL,
    set_index INTEGER NOT NULL,
    set_type TEXT NOT NULL,
    weight_kg REAL,
    reps REAL,
    distance_meters REAL,
    duration_seconds REAL,
    rpe REAL,
    custom_metric REAL,
    raw_json TEXT NOT NULL,
    FOREIGN KEY (workout_exercise_id) REFERENCES hevy_api_workout_exercises(id) ON DELETE CASCADE,
    UNIQUE (workout_exercise_id, set_index)
);
"""


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class ResolveApiKeyTest(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_resolve_api_key_requires_input(self) -> None:
        with self.assertRaises(HevyApiError):
            resolve_api_key()

    @patch.dict("os.environ", {"WORKOUT_DATA_HEVY_API_KEY": "abc"}, clear=True)
    def test_resolve_api_key_reads_preferred_env_var(self) -> None:
        self.assertEqual(resolve_api_key(), "abc")


class HevyClientTest(unittest.TestCase):
    def test_iter_workouts_walks_pages(self) -> None:
        responses = [
            FakeResponse(
                {
                    "page": 1,
                    "page_count": 2,
                    "workouts": [{"id": "A", "title": "First"}],
                }
            ),
            FakeResponse(
                {
                    "page": 2,
                    "page_count": 2,
                    "workouts": [{"id": "B", "title": "Second"}],
                }
            ),
        ]

        with patch("workout_data.hevy_api.urlopen", side_effect=responses):
            client = HevyClient(api_key="secret")
            payload = client.iter_workouts(page_size=10)

        self.assertEqual(
            payload,
            [
                {"id": "A", "title": "First"},
                {"id": "B", "title": "Second"},
            ],
        )

    def test_iter_exercise_templates_walks_pages(self) -> None:
        responses = [
            FakeResponse(
                {
                    "page": 1,
                    "page_count": 2,
                    "exercise_templates": [{"id": "A", "title": "First"}],
                }
            ),
            FakeResponse(
                {
                    "page": 2,
                    "page_count": 2,
                    "exercise_templates": [{"id": "B", "title": "Second"}],
                }
            ),
        ]

        with patch("workout_data.hevy_api.urlopen", side_effect=responses):
            client = HevyClient(api_key="secret")
            payload = client.iter_exercise_templates(page_size=100)

        self.assertEqual(
            payload,
            [
                {"id": "A", "title": "First"},
                {"id": "B", "title": "Second"},
            ],
        )

    def test_iter_workout_events_walks_pages(self) -> None:
        responses = [
            FakeResponse(
                {
                    "page": 1,
                    "page_count": 2,
                    "events": [{"type": "deleted", "id": "A"}],
                }
            ),
            FakeResponse(
                {
                    "page": 2,
                    "page_count": 2,
                    "events": [{"type": "deleted", "id": "B"}],
                }
            ),
        ]

        with patch("workout_data.hevy_api.urlopen", side_effect=responses):
            client = HevyClient(api_key="secret")
            payload = client.iter_workout_events(
                since="2026-01-01T00:00:00Z",
                page_size=10,
            )

        self.assertEqual(
            payload,
            [
                {"type": "deleted", "id": "A"},
                {"type": "deleted", "id": "B"},
            ],
        )

    def test_iter_workout_events_accepts_empty_workouts_shape(self) -> None:
        responses = [
            FakeResponse(
                {
                    "page": 1,
                    "page_count": 1,
                    "workouts": [],
                }
            ),
        ]

        with patch("workout_data.hevy_api.urlopen", side_effect=responses):
            client = HevyClient(api_key="secret")
            payload = client.iter_workout_events(
                since="2026-01-01T00:00:00Z",
                page_size=10,
            )

        self.assertEqual(payload, [])

    def test_iter_workout_events_normalizes_workouts_shape(self) -> None:
        responses = [
            FakeResponse(
                {
                    "page": 1,
                    "page_count": 1,
                    "workouts": [{"id": "A", "title": "First"}],
                }
            ),
        ]

        with patch("workout_data.hevy_api.urlopen", side_effect=responses):
            client = HevyClient(api_key="secret")
            payload = client.iter_workout_events(
                since="2026-01-01T00:00:00Z",
                page_size=10,
            )

        self.assertEqual(
            payload,
            [{"type": "updated", "workout": {"id": "A", "title": "First"}}],
        )

    def test_create_routine_posts_json_body(self) -> None:
        requests = []

        def fake_urlopen(request, timeout):
            requests.append((request, timeout))
            return FakeResponse(
                {
                    "id": "routine-1",
                    "title": "Upper",
                    "folder_id": None,
                    "exercises": [],
                }
            )

        request_payload = {
            "routine": {
                "title": "Upper",
                "folder_id": None,
                "notes": "Keep it tidy",
                "exercises": [
                    {
                        "exercise_template_id": "05293BCA",
                        "rest_seconds": 90,
                        "sets": [{"type": "normal", "reps": 8, "weight_kg": 100}],
                    }
                ],
            }
        }

        with patch("workout_data.hevy_api.urlopen", side_effect=fake_urlopen):
            client = HevyClient(api_key="secret", base_url="https://example.com")
            payload = client.create_routine(request_payload)

        self.assertEqual(payload["id"], "routine-1")
        request, timeout = requests[0]
        self.assertEqual(timeout, 30)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://example.com/v1/routines")
        self.assertEqual(request.get_header("Api-key"), "secret")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data.decode("utf-8")), request_payload)


class HevyRoutinePayloadTest(unittest.TestCase):
    def test_normalize_wraps_bare_routine_payload(self) -> None:
        payload = {
            "title": "Upper",
            "folder_id": None,
            "exercises": [
                {
                    "exercise_template_id": "05293BCA",
                    "sets": [{"type": "normal", "reps": 8}],
                }
            ],
        }

        self.assertEqual(
            _normalize_create_routine_payload(payload),
            {"routine": payload},
        )

    def test_normalize_rejects_missing_template_id(self) -> None:
        with self.assertRaises(ValueError):
            _normalize_create_routine_payload(
                {
                    "routine": {
                        "title": "Upper",
                        "exercises": [{"sets": [{"type": "normal"}]}],
                    }
                }
            )


class HevySyncRepositoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        initialize_schema(self.conn, SCHEMA_SQL)

    def tearDown(self) -> None:
        self.conn.close()

    def test_full_sync_inserts_workout_tree(self) -> None:
        result = sync_hevy_workouts(
            self.conn,
            workouts=[_sample_workout()],
            mode="full",
        )

        self.assertEqual(result.mode, "full")
        self.assertEqual(result.workout_count, 1)
        workout = self.conn.execute(
            "SELECT * FROM hevy_api_workouts WHERE hevy_workout_id = ?",
            ("workout-1",),
        ).fetchone()
        self.assertIsNotNone(workout)
        exercise_count = self.conn.execute(
            "SELECT COUNT(*) FROM hevy_api_workout_exercises WHERE workout_id = ?",
            (workout["id"],),
        ).fetchone()[0]
        set_count = self.conn.execute(
            """
            SELECT COUNT(*)
            FROM hevy_api_exercise_sets s
            JOIN hevy_api_workout_exercises e ON e.id = s.workout_exercise_id
            WHERE e.workout_id = ?
            """,
            (workout["id"],),
        ).fetchone()[0]
        self.assertEqual(exercise_count, 1)
        self.assertEqual(set_count, 2)
        self.assertIsNotNone(get_hevy_last_sync_timestamp(self.conn))

    def test_event_sync_updates_and_deletes(self) -> None:
        sync_hevy_workouts(
            self.conn,
            workouts=[_sample_workout()],
            mode="full",
        )

        updated_workout = _sample_workout(
            title="Updated title",
            updated_at="2026-04-14T08:00:00Z",
        )
        result = sync_hevy_workout_events(
            self.conn,
            events=[
                {"type": "updated", "workout": updated_workout},
                {
                    "type": "deleted",
                    "id": "workout-1",
                    "deleted_at": "2026-04-14T09:00:00Z",
                },
            ],
            since="2026-04-14T07:00:00Z",
        )

        self.assertEqual(result.mode, "events")
        self.assertEqual(result.workout_count, 1)
        self.assertEqual(result.deleted_count, 1)
        workout = self.conn.execute(
            "SELECT title, deleted_at FROM hevy_api_workouts WHERE hevy_workout_id = ?",
            ("workout-1",),
        ).fetchone()
        self.assertEqual(workout["title"], "Updated title")
        self.assertEqual(workout["deleted_at"], "2026-04-14T09:00:00Z")
        tombstone = self.conn.execute(
            "SELECT deleted_at FROM hevy_api_deleted_workouts WHERE hevy_workout_id = ?",
            ("workout-1",),
        ).fetchone()
        self.assertEqual(tombstone["deleted_at"], "2026-04-14T09:00:00Z")

    def test_event_sync_can_skip_state_update(self) -> None:
        result = sync_hevy_workout_events(
            self.conn,
            events=[],
            since="2026-04-14T07:00:00Z",
            update_state=False,
        )

        self.assertEqual(result.mode, "events")
        self.assertIsNone(get_hevy_last_sync_timestamp(self.conn))


def _sample_workout(
    *,
    title: str = "Morning Workout",
    updated_at: str = "2026-04-14T07:30:00Z",
) -> dict[str, object]:
    return {
        "id": "workout-1",
        "title": title,
        "description": "Test workout",
        "routine_id": "routine-1",
        "start_time": "2026-04-14T07:00:00Z",
        "end_time": "2026-04-14T07:30:00Z",
        "updated_at": updated_at,
        "created_at": "2026-04-14T07:30:00Z",
        "exercises": [
            {
                "index": 0,
                "title": "Bench Press (Barbell)",
                "notes": "Felt good",
                "exercise_template_id": "05293BCA",
                "supersets_id": None,
                "sets": [
                    {
                        "index": 0,
                        "type": "normal",
                        "weight_kg": 100,
                        "reps": 10,
                        "distance_meters": None,
                        "duration_seconds": None,
                        "rpe": 8.5,
                        "custom_metric": None,
                    },
                    {
                        "index": 1,
                        "type": "normal",
                        "weight_kg": 105,
                        "reps": 8,
                        "distance_meters": None,
                        "duration_seconds": None,
                        "rpe": 9,
                        "custom_metric": None,
                    },
                ],
            }
        ],
    }


if __name__ == "__main__":
    unittest.main()
