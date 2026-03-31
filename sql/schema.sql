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
    weight_kg REAL,
    reps INTEGER,
    duration_seconds INTEGER,
    FOREIGN KEY (workout_exercise_id) REFERENCES workout_exercises(id) ON DELETE CASCADE,
    UNIQUE (workout_exercise_id, set_number),
    CHECK (weight_kg IS NULL OR weight_kg >= 0),
    CHECK (reps IS NULL OR reps >= 0),
    CHECK (duration_seconds IS NULL OR duration_seconds >= 0),
    CHECK (reps IS NOT NULL OR duration_seconds IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_workouts_started_at
    ON workouts (started_at);

CREATE INDEX IF NOT EXISTS idx_workout_exercises_workout_id_order
    ON workout_exercises (workout_id, order_index);

CREATE INDEX IF NOT EXISTS idx_exercise_sets_workout_exercise_id_set_number
    ON exercise_sets (workout_exercise_id, set_number);

CREATE INDEX IF NOT EXISTS idx_exercise_lookup
    ON workout_exercises (base_name, modifier);
