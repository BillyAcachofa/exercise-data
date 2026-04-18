from __future__ import annotations

import sqlite3


def list_workouts(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            w.id,
            w.title,
            w.started_at,
            COUNT(DISTINCT we.id) AS exercise_count,
            COUNT(es.id) AS set_count,
            COALESCE(
                SUM(
                    CASE
                        WHEN es.weight_kg IS NOT NULL AND es.reps IS NOT NULL
                            THEN es.weight_kg * es.reps
                        ELSE 0
                    END
                ),
                0
            ) AS total_volume_kg
        FROM workouts w
        LEFT JOIN workout_exercises we ON we.workout_id = w.id
        LEFT JOIN exercise_sets es ON es.workout_exercise_id = we.id
        GROUP BY w.id
        ORDER BY w.started_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def workout_summary(
    conn: sqlite3.Connection,
    workout_id: int | None = None,
) -> sqlite3.Row | None:
    where_clause = "WHERE w.id = ?" if workout_id is not None else ""
    params: tuple[int, ...] = (workout_id,) if workout_id is not None else ()
    return conn.execute(
        f"""
        SELECT
            w.id,
            w.title,
            w.started_at,
            COUNT(DISTINCT we.id) AS exercise_count,
            COUNT(es.id) AS set_count,
            COALESCE(
                SUM(
                    CASE
                        WHEN es.weight_kg IS NOT NULL AND es.reps IS NOT NULL
                            THEN es.weight_kg * es.reps
                        ELSE 0
                    END
                ),
                0
            ) AS total_volume_kg
        FROM workouts w
        LEFT JOIN workout_exercises we ON we.workout_id = w.id
        LEFT JOIN exercise_sets es ON es.workout_exercise_id = we.id
        {where_clause}
        GROUP BY w.id
        ORDER BY w.started_at DESC
        LIMIT 1
        """,
        params,
    ).fetchone()


def exercise_history(conn: sqlite3.Connection, exercise_name: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            w.started_at,
            w.title,
            we.display_name,
            es.set_number,
            es.distance_km,
            es.weight_kg,
            es.reps,
            es.duration_seconds
        FROM workouts w
        JOIN workout_exercises we ON we.workout_id = w.id
        JOIN exercise_sets es ON es.workout_exercise_id = we.id
        WHERE we.base_name = ?
        ORDER BY w.started_at DESC, es.set_number ASC
        """,
        (exercise_name,),
    ).fetchall()
