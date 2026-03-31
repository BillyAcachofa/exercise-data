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
            COUNT(es.id) AS set_count
        FROM workouts w
        LEFT JOIN workout_exercises we ON we.workout_id = w.id
        LEFT JOIN exercise_sets es ON es.workout_exercise_id = we.id
        GROUP BY w.id
        ORDER BY w.started_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def exercise_history(conn: sqlite3.Connection, exercise_name: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            w.started_at,
            w.title,
            we.display_name,
            es.set_number,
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
