from __future__ import annotations

import os
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = Path("/workspace/data/workout-data/workouts.sqlite3")
DEFAULT_EXERCISE_TRACKER_URL = "https://exercise-tracker.int.alcachofa.faith"
SCHEMA_PATH = REPO_ROOT / "sql" / "schema.sql"


def get_db_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_path = os.environ.get("WORKOUT_DATA_DB_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return DEFAULT_DB_PATH


def get_exercise_tracker_url(explicit: str | None = None) -> str:
    if explicit:
        return explicit.strip().rstrip("/")
    env_url = os.environ.get("WORKOUT_DATA_EXERCISE_TRACKER_URL")
    if env_url:
        return env_url.strip().rstrip("/")
    return DEFAULT_EXERCISE_TRACKER_URL
