from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from workout_data.hevy_text import ParsedWorkout, compute_content_hash


@dataclass(frozen=True)
class ImportResult:
    workout_id: int
    raw_import_id: int
    deduped: bool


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
                        workout_exercise_id, set_number, weight_kg, reps, duration_seconds
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        workout_exercise_id,
                        item.set_number,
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
