PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS raw_text_imports (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    source_url TEXT,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY,
    raw_import_id INTEGER NOT NULL UNIQUE,
    title TEXT NOT NULL,
    started_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (raw_import_id) REFERENCES raw_text_imports(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS raw_fit_imports (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    source_url TEXT,
    filename TEXT,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    content BLOB NOT NULL,
    content_hash TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    raw_import_id INTEGER NOT NULL UNIQUE,
    title TEXT NOT NULL,
    sport TEXT NOT NULL,
    sub_sport TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_seconds REAL NOT NULL,
    distance_m REAL NOT NULL,
    total_calories INTEGER,
    total_ascent_m REAL,
    total_descent_m REAL,
    start_lat REAL,
    start_lon REAL,
    end_lat REAL,
    end_lon REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (raw_import_id) REFERENCES raw_fit_imports(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_points (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    point_index INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    altitude_m REAL,
    distance_m_from_start REAL,
    speed_m_s REAL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    UNIQUE (run_id, point_index)
);

CREATE TABLE IF NOT EXISTS workout_exercises (
    id INTEGER PRIMARY KEY,
    workout_id INTEGER NOT NULL,
    order_index INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    base_name TEXT NOT NULL,
    modifier TEXT,
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE CASCADE,
    UNIQUE (workout_id, order_index)
);

CREATE TABLE IF NOT EXISTS exercise_sets (
    id INTEGER PRIMARY KEY,
    workout_exercise_id INTEGER NOT NULL,
    set_number INTEGER NOT NULL,
    distance_km REAL,
    weight_kg REAL,
    reps INTEGER,
    duration_seconds INTEGER,
    FOREIGN KEY (workout_exercise_id) REFERENCES workout_exercises(id) ON DELETE CASCADE,
    UNIQUE (workout_exercise_id, set_number),
    CHECK (distance_km IS NULL OR distance_km >= 0),
    CHECK (weight_kg IS NULL OR weight_kg >= 0),
    CHECK (reps IS NULL OR reps >= 0),
    CHECK (duration_seconds IS NULL OR duration_seconds >= 0),
    CHECK (reps IS NOT NULL OR duration_seconds IS NOT NULL)
);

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

CREATE INDEX IF NOT EXISTS idx_workouts_started_at
    ON workouts (started_at);

CREATE INDEX IF NOT EXISTS idx_workout_exercises_workout_id_order
    ON workout_exercises (workout_id, order_index);

CREATE INDEX IF NOT EXISTS idx_exercise_sets_workout_exercise_id_set_number
    ON exercise_sets (workout_exercise_id, set_number);

CREATE INDEX IF NOT EXISTS idx_exercise_lookup
    ON workout_exercises (base_name, modifier);

CREATE INDEX IF NOT EXISTS idx_runs_started_at
    ON runs (started_at);

CREATE INDEX IF NOT EXISTS idx_run_points_run_id_point_index
    ON run_points (run_id, point_index);

CREATE INDEX IF NOT EXISTS idx_hevy_api_workouts_updated_at
    ON hevy_api_workouts (updated_at);

CREATE INDEX IF NOT EXISTS idx_hevy_api_workouts_start_time
    ON hevy_api_workouts (start_time);

CREATE INDEX IF NOT EXISTS idx_hevy_api_workout_exercises_workout_id_order
    ON hevy_api_workout_exercises (workout_id, order_index);

CREATE INDEX IF NOT EXISTS idx_hevy_api_exercise_sets_exercise_id_order
    ON hevy_api_exercise_sets (workout_exercise_id, set_index);
