from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from workout_data.config import SCHEMA_PATH, get_db_path
from workout_data.db import connect, initialize_schema
from workout_data.hevy_text import HevyParseError, parse_workout, to_dict
from workout_data.queries import exercise_history, list_workouts, workout_summary
from workout_data.repository import import_hevy_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Workout data CLI")
    parser.add_argument("--db", help="SQLite database path override")

    subparsers = parser.add_subparsers(dest="command", required=True)

    init_db = subparsers.add_parser("init-db", help="Create tables in the database")
    init_db.set_defaults(func=cmd_init_db)

    import_text = subparsers.add_parser(
        "import-hevy-text",
        help="Import a Hevy text export from a file or stdin",
    )
    source_group = import_text.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--input", help="Path to a text file to import")
    source_group.add_argument(
        "--stdin",
        action="store_true",
        help="Read the Hevy export text from stdin",
    )
    import_text.set_defaults(func=cmd_import_hevy_text)

    preview = subparsers.add_parser(
        "parse-hevy-text",
        help="Parse a Hevy text export and print the structured output",
    )
    preview_group = preview.add_mutually_exclusive_group(required=True)
    preview_group.add_argument("--input", help="Path to a text file to parse")
    preview_group.add_argument("--stdin", action="store_true", help="Read from stdin")
    preview.set_defaults(func=cmd_parse_hevy_text)

    workouts = subparsers.add_parser("list-workouts", help="List recent workouts")
    workouts.add_argument("--limit", type=int, default=10)
    workouts.set_defaults(func=cmd_list_workouts)

    summary = subparsers.add_parser(
        "workout-summary",
        help="Show counts and total lifted volume for a workout",
    )
    summary.add_argument(
        "--workout-id",
        type=int,
        help="Workout id to inspect; defaults to the most recent workout",
    )
    summary.set_defaults(func=cmd_workout_summary)

    history = subparsers.add_parser(
        "exercise-history",
        help="Show all sets recorded for an exercise base name",
    )
    history.add_argument("exercise_name")
    history.set_defaults(func=cmd_exercise_history)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


def cmd_init_db(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
    print(f"Initialized database at {db_path}")
    return 0


def cmd_import_hevy_text(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    raw_text = _read_input(args.input, args.stdin)
    try:
        parsed = parse_workout(raw_text)
    except HevyParseError as exc:
        print(f"Parse error: {exc}", file=sys.stderr)
        return 1

    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
        result = import_hevy_text(conn, raw_text, parsed)

    status = "deduped" if result.deduped else "imported"
    print(
        json.dumps(
            {
                "status": status,
                "db_path": str(db_path),
                "workout_id": result.workout_id,
                "raw_import_id": result.raw_import_id,
                "title": parsed.title,
                "started_at": parsed.started_at,
                "exercise_count": len(parsed.exercises),
            },
            indent=2,
        )
    )
    return 0


def cmd_parse_hevy_text(args: argparse.Namespace) -> int:
    raw_text = _read_input(args.input, args.stdin)
    try:
        parsed = parse_workout(raw_text)
    except HevyParseError as exc:
        print(f"Parse error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(to_dict(parsed), indent=2))
    return 0


def cmd_list_workouts(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
        rows = list_workouts(conn, args.limit)
    if not rows:
        print("No workouts found.")
        return 0
    for row in rows:
        print(
            f"{row['started_at']} | #{row['id']} | {row['title']} | "
            f"{row['exercise_count']} exercises | {row['set_count']} sets | "
            f"{row['total_volume_kg']:.1f} kg volume"
        )
    return 0


def cmd_workout_summary(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
        row = workout_summary(conn, args.workout_id)
    if row is None:
        target = f"workout #{args.workout_id}" if args.workout_id is not None else "any workouts"
        print(f"No summary found for {target}.")
        return 0
    print(
        json.dumps(
            {
                "workout_id": row["id"],
                "title": row["title"],
                "started_at": row["started_at"],
                "exercise_count": row["exercise_count"],
                "set_count": row["set_count"],
                "total_volume_kg": row["total_volume_kg"],
            },
            indent=2,
        )
    )
    return 0


def cmd_exercise_history(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
        rows = exercise_history(conn, args.exercise_name)
    if not rows:
        print(f"No sets found for {args.exercise_name!r}.")
        return 0
    for row in rows:
        payload = (
            f"{row['weight_kg']} kg x {row['reps']}"
            if row["reps"] is not None
            else f"{row['duration_seconds']}s"
        )
        print(
            f"{row['started_at']} | {row['display_name']} | "
            f"set {row['set_number']} | {payload} | {row['title']}"
        )
    return 0


def _read_input(input_path: str | None, read_stdin: bool) -> str:
    if input_path:
        return Path(input_path).read_text(encoding="utf-8")
    if read_stdin:
        return sys.stdin.read()
    raise ValueError("Either an input path or stdin is required")
