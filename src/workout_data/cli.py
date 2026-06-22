from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import urlparse
from urllib.request import urlopen
from pathlib import Path

from workout_data.config import (
    SCHEMA_PATH,
    get_db_path,
    get_exercise_tracker_url,
)
from workout_data.db import connect, initialize_schema
from workout_data.fit import FitParseError, parse_fit_run, read_fit_file
from workout_data.hevy_api import (
    HevyApiError,
    HevyClient,
    _extract_workout_events,
    resolve_api_key,
)
from workout_data.hevy_text import HevyParseError, parse_workout, to_dict
from workout_data.queries import exercise_history, list_workouts, workout_summary
from workout_data.repository import (
    get_hevy_last_sync_timestamp,
    import_fit_run,
    import_hevy_text,
    sync_hevy_workout_events,
    sync_hevy_workouts,
    update_hevy_sync_state,
)
from workout_data.tracker_api import ExerciseTrackerApiError, ExerciseTrackerClient
from workout_data.tracker_sync import migrate_local_data
from workout_data.tracker_sync import (
    build_tracker_run_from_parsed_fit,
    build_tracker_workout_from_hevy_text,
    sync_hevy_tracker_for_sync_run,
    verify_local_data,
)

MIN_FIT_RUN_DISTANCE_M = 250.0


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

    import_fit = subparsers.add_parser(
        "import-fit",
        help="Import a FIT run from a local file or URL",
    )
    fit_source_group = import_fit.add_mutually_exclusive_group(required=True)
    fit_source_group.add_argument("--input", help="Path to a FIT file to import")
    fit_source_group.add_argument("--url", help="URL of a FIT file to import")
    import_fit.set_defaults(func=cmd_import_fit)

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

    hevy_api = subparsers.add_parser(
        "hevy-api",
        help="Query the live Hevy API using an API key",
    )
    hevy_api.add_argument(
        "--api-key",
        help="Hevy API key override; otherwise read WORKOUT_DATA_HEVY_API_KEY or HEVY_API_KEY",
    )
    hevy_api.add_argument(
        "--base-url",
        default="https://api.hevyapp.com",
        help="Hevy API base URL override",
    )
    hevy_api_subparsers = hevy_api.add_subparsers(dest="hevy_command", required=True)

    user_info = hevy_api_subparsers.add_parser(
        "user-info",
        help="Show the authenticated Hevy user info",
    )
    user_info.add_argument("--json", action="store_true", help="Print raw JSON")
    user_info.set_defaults(func=cmd_hevy_api_user_info)

    workout_count = hevy_api_subparsers.add_parser(
        "workout-count",
        help="Show the total number of workouts in Hevy",
    )
    workout_count.add_argument("--json", action="store_true", help="Print raw JSON")
    workout_count.set_defaults(func=cmd_hevy_api_workout_count)

    workouts_api = hevy_api_subparsers.add_parser(
        "list-workouts",
        help="List workouts from the live Hevy API",
    )
    workouts_api.add_argument("--page", type=int, default=1, help="Starting page number")
    workouts_api.add_argument(
        "--page-size",
        type=int,
        default=5,
        help="Page size to request from Hevy (max 10 in the docs)",
    )
    workouts_api.add_argument(
        "--all",
        action="store_true",
        help="Fetch all pages starting from --page",
    )
    workouts_api.add_argument("--json", action="store_true", help="Print raw JSON")
    workouts_api.set_defaults(func=cmd_hevy_api_list_workouts)

    workout = hevy_api_subparsers.add_parser(
        "get-workout",
        help="Show one workout by its Hevy workout id",
    )
    workout.add_argument("workout_id")
    workout.add_argument("--json", action="store_true", help="Print raw JSON")
    workout.set_defaults(func=cmd_hevy_api_get_workout)

    workout_events = hevy_api_subparsers.add_parser(
        "list-workout-events",
        help="List workout update/delete events since an ISO 8601 timestamp",
    )
    workout_events.add_argument("--since", required=True, help="ISO 8601 timestamp")
    workout_events.add_argument("--page", type=int, default=1, help="Starting page number")
    workout_events.add_argument(
        "--page-size",
        type=int,
        default=5,
        help="Page size to request from Hevy (max 10 in the docs)",
    )
    workout_events.add_argument(
        "--all",
        action="store_true",
        help="Fetch all pages starting from --page",
    )
    workout_events.add_argument("--json", action="store_true", help="Print raw JSON")
    workout_events.set_defaults(func=cmd_hevy_api_list_workout_events)

    sync_workouts = hevy_api_subparsers.add_parser(
        "sync-workouts",
        help="Sync Hevy workouts into the local API-backed tables",
    )
    sync_mode = sync_workouts.add_mutually_exclusive_group()
    sync_mode.add_argument(
        "--full",
        action="store_true",
        help="Fetch the full workout history and upsert all API-backed workout tables",
    )
    sync_mode.add_argument(
        "--since",
        help="Fetch workout events since the provided ISO 8601 timestamp",
    )
    sync_workouts.add_argument(
        "--page-size",
        type=int,
        default=5,
        help="Page size to request from Hevy (max 10 in the docs)",
    )
    sync_workouts.add_argument(
        "--skip-tracker-sync",
        action="store_true",
        help="Only update the local Hevy cache tables and do not write to exercise-tracker",
    )
    sync_workouts.add_argument(
        "--skip-tracker-verify",
        action="store_true",
        help="Skip read-back verification for changed tracker workouts and deletions",
    )
    sync_workouts.add_argument(
        "--tracker-url",
        help=(
            "exercise-tracker base URL override for Hevy sync; otherwise read "
            "WORKOUT_DATA_EXERCISE_TRACKER_URL or use the default URL"
        ),
    )
    sync_workouts.add_argument("--json", action="store_true", help="Print raw JSON")
    sync_workouts.set_defaults(func=cmd_hevy_api_sync_workouts)

    templates = hevy_api_subparsers.add_parser(
        "list-exercise-templates",
        help="List exercise templates from the Hevy API",
    )
    templates.add_argument("--page", type=int, default=1, help="Starting page number")
    templates.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Page size to request from Hevy (max 100 in the docs)",
    )
    templates.add_argument(
        "--all",
        action="store_true",
        help="Fetch all pages starting from --page",
    )
    templates.add_argument("--json", action="store_true", help="Print raw JSON")
    templates.set_defaults(func=cmd_hevy_api_list_exercise_templates)

    template = hevy_api_subparsers.add_parser(
        "get-exercise-template",
        help="Show one exercise template by its Hevy template id",
    )
    template.add_argument("exercise_template_id")
    template.add_argument("--json", action="store_true", help="Print raw JSON")
    template.set_defaults(func=cmd_hevy_api_get_exercise_template)

    routines = hevy_api_subparsers.add_parser(
        "list-routines",
        help="List routines from the Hevy API",
    )
    routines.add_argument("--page", type=int, default=1, help="Starting page number")
    routines.add_argument(
        "--page-size",
        type=int,
        default=5,
        help="Page size to request from Hevy (max 10 in the docs)",
    )
    routines.add_argument(
        "--all",
        action="store_true",
        help="Fetch all pages starting from --page",
    )
    routines.add_argument("--json", action="store_true", help="Print raw JSON")
    routines.set_defaults(func=cmd_hevy_api_list_routines)

    routine = hevy_api_subparsers.add_parser(
        "get-routine",
        help="Show one routine by its Hevy routine id",
    )
    routine.add_argument("routine_id")
    routine.add_argument("--json", action="store_true", help="Print raw JSON")
    routine.set_defaults(func=cmd_hevy_api_get_routine)

    create_routine = hevy_api_subparsers.add_parser(
        "create-routine",
        help="Create a Hevy routine from a JSON file or stdin",
    )
    create_routine_source = create_routine.add_mutually_exclusive_group(required=True)
    create_routine_source.add_argument("--input", help="Path to a JSON payload")
    create_routine_source.add_argument(
        "--stdin",
        action="store_true",
        help="Read the JSON payload from stdin",
    )
    create_routine.add_argument("--json", action="store_true", help="Print raw JSON")
    create_routine.set_defaults(func=cmd_hevy_api_create_routine)

    routine_folders = hevy_api_subparsers.add_parser(
        "list-routine-folders",
        help="List routine folders from the Hevy API",
    )
    routine_folders.add_argument("--page", type=int, default=1, help="Starting page number")
    routine_folders.add_argument(
        "--page-size",
        type=int,
        default=5,
        help="Page size to request from Hevy (max 10 in the docs)",
    )
    routine_folders.add_argument(
        "--all",
        action="store_true",
        help="Fetch all pages starting from --page",
    )
    routine_folders.add_argument("--json", action="store_true", help="Print raw JSON")
    routine_folders.set_defaults(func=cmd_hevy_api_list_routine_folders)

    routine_folder = hevy_api_subparsers.add_parser(
        "get-routine-folder",
        help="Show one routine folder by id",
    )
    routine_folder.add_argument("folder_id")
    routine_folder.add_argument("--json", action="store_true", help="Print raw JSON")
    routine_folder.set_defaults(func=cmd_hevy_api_get_routine_folder)

    create_routine_folder = hevy_api_subparsers.add_parser(
        "create-routine-folder",
        help="Create a Hevy routine folder",
    )
    create_routine_folder.add_argument("title", help="Folder title")
    create_routine_folder.add_argument("--json", action="store_true", help="Print raw JSON")
    create_routine_folder.set_defaults(func=cmd_hevy_api_create_routine_folder)

    exercise_tracker = subparsers.add_parser(
        "exercise-tracker",
        help="Migrate local exercise data into the exercise-tracker service",
    )
    exercise_tracker.add_argument(
        "--base-url",
        help=(
            "exercise-tracker base URL override; otherwise read "
            "WORKOUT_DATA_EXERCISE_TRACKER_URL or use the default live URL"
        ),
    )
    exercise_tracker_subparsers = exercise_tracker.add_subparsers(
        dest="exercise_tracker_command",
        required=True,
    )

    migrate_tracker = exercise_tracker_subparsers.add_parser(
        "migrate-local-data",
        help=(
            "Post local Hevy API workouts and FIT runs into an empty "
            "exercise-tracker instance and optionally verify them"
        ),
    )
    migrate_tracker.add_argument(
        "--verify",
        action="store_true",
        help="Read back the created tracker rows and compare them to local data",
    )
    migrate_tracker.add_argument("--json", action="store_true", help="Print raw JSON")
    migrate_tracker.set_defaults(func=cmd_exercise_tracker_migrate_local_data)

    verify_tracker = exercise_tracker_subparsers.add_parser(
        "verify-local-data",
        help="Compare local Hevy API workouts and FIT runs against exercise-tracker",
    )
    verify_tracker.add_argument("--json", action="store_true", help="Print raw JSON")
    verify_tracker.set_defaults(func=cmd_exercise_tracker_verify_local_data)

    tracker_import_text = exercise_tracker_subparsers.add_parser(
        "import-hevy-text",
        help="Parse a Hevy text export and write it directly to exercise-tracker",
    )
    tracker_text_source = tracker_import_text.add_mutually_exclusive_group(required=True)
    tracker_text_source.add_argument("--input", help="Path to a text file to import")
    tracker_text_source.add_argument(
        "--stdin",
        action="store_true",
        help="Read the Hevy export text from stdin",
    )
    tracker_import_text.add_argument(
        "--json", action="store_true", help="Print raw JSON"
    )
    tracker_import_text.set_defaults(func=cmd_exercise_tracker_import_hevy_text)

    tracker_import_fit = exercise_tracker_subparsers.add_parser(
        "import-fit",
        help="Parse a FIT run and write it directly to exercise-tracker",
    )
    tracker_fit_source = tracker_import_fit.add_mutually_exclusive_group(required=True)
    tracker_fit_source.add_argument("--input", help="Path to a FIT file to import")
    tracker_fit_source.add_argument("--url", help="URL of a FIT file to import")
    tracker_import_fit.add_argument(
        "--json", action="store_true", help="Print raw JSON"
    )
    tracker_import_fit.set_defaults(func=cmd_exercise_tracker_import_fit)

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


def cmd_import_fit(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    raw_bytes, source, source_url, filename = _read_fit_input(args.input, args.url)
    try:
        parsed = parse_fit_run(
            raw_bytes,
            source=source,
            source_url=source_url,
            filename=filename,
        )
    except FitParseError as exc:
        print(f"Parse error: {exc}", file=sys.stderr)
        return 1

    if parsed.distance_m < MIN_FIT_RUN_DISTANCE_M:
        print(
            json.dumps(
                {
                    "status": "skipped_short_run",
                    "db_path": str(db_path),
                    "title": parsed.title,
                    "sport": parsed.sport,
                    "sub_sport": parsed.sub_sport,
                    "started_at": parsed.started_at,
                    "ended_at": parsed.ended_at,
                    "duration_seconds": parsed.duration_seconds,
                    "distance_m": parsed.distance_m,
                    "point_count": len(parsed.points),
                    "min_distance_m": MIN_FIT_RUN_DISTANCE_M,
                },
                indent=2,
            )
        )
        return 0

    with connect(db_path) as conn:
        initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
        result = import_fit_run(conn, raw_bytes, parsed)

    status = "deduped" if result.deduped else "imported"
    print(
        json.dumps(
            {
                "status": status,
                "db_path": str(db_path),
                "run_id": result.run_id,
                "raw_import_id": result.raw_import_id,
                "title": parsed.title,
                "sport": parsed.sport,
                "sub_sport": parsed.sub_sport,
                "started_at": parsed.started_at,
                "ended_at": parsed.ended_at,
                "duration_seconds": parsed.duration_seconds,
                "distance_m": parsed.distance_m,
                "point_count": len(parsed.points),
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
        if row["weight_kg"] is not None and row["reps"] is not None:
            payload = f"{row['weight_kg']} kg x {row['reps']}"
        elif row["distance_km"] is not None and row["duration_seconds"] is not None:
            payload = f"{row['distance_km']} km in {row['duration_seconds']}s"
        else:
            payload = f"{row['duration_seconds']}s"
        print(
            f"{row['started_at']} | {row['display_name']} | "
            f"set {row['set_number']} | {payload} | {row['title']}"
        )
    return 0


def cmd_hevy_api_user_info(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_user_info()
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    user = payload.get("data", {})
    print(
        f"{user.get('id', '<unknown>')} | {user.get('name', '<unknown>')} | "
        f"{user.get('url', '<unknown>')}"
    )
    return 0


def cmd_hevy_api_workout_count(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_workout_count()
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(payload.get("workout_count", "<unknown>"))
    return 0


def cmd_hevy_api_list_workouts(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        if args.all:
            workouts = client.iter_workouts(
                start_page=args.page,
                page_size=args.page_size,
            )
            payload: dict[str, object] = {
                "page": args.page,
                "page_count": None,
                "workouts": workouts,
            }
        else:
            payload = client.list_workouts(page=args.page, page_size=args.page_size)
            workouts = payload.get("workouts", [])
            if not isinstance(workouts, list):
                raise HevyApiError(
                    "Unexpected Hevy API response: workouts was not a list."
                )
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    page = payload.get("page", args.page)
    page_count = payload.get("page_count")
    print(f"page={page} page_count={page_count} workouts={len(workouts)}")
    for workout in workouts:
        if not isinstance(workout, dict):
            continue
        exercises = workout.get("exercises")
        exercise_count = len(exercises) if isinstance(exercises, list) else 0
        print(
            f"{workout.get('id', '<unknown>')} | "
            f"{workout.get('start_time', '<unknown>')} | "
            f"{workout.get('title', '<untitled>')} | "
            f"exercises={exercise_count}"
        )
    return 0


def cmd_hevy_api_get_workout(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_workout(args.workout_id)
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    exercises = payload.get("exercises")
    exercise_count = len(exercises) if isinstance(exercises, list) else 0
    print(
        f"{payload.get('id', '<unknown>')} | "
        f"{payload.get('start_time', '<unknown>')} | "
        f"{payload.get('title', '<untitled>')} | exercises={exercise_count}"
    )
    return 0


def cmd_hevy_api_list_workout_events(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        if args.all:
            events = client.iter_workout_events(
                since=args.since,
                start_page=args.page,
                page_size=args.page_size,
            )
            payload: dict[str, object] = {
                "page": args.page,
                "page_count": None,
                "events": events,
            }
        else:
            payload = client.list_workout_events(
                since=args.since,
                page=args.page,
                page_size=args.page_size,
            )
            events = _extract_workout_events(payload)
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    page = payload.get("page", args.page)
    page_count = payload.get("page_count")
    print(f"page={page} page_count={page_count} events={len(events)}")
    for event in events:
        if not isinstance(event, dict):
            continue
        event_type = event.get("type", "<unknown>")
        if event_type == "deleted":
            print(
                f"deleted | {event.get('id', '<unknown>')} | "
                f"{event.get('deleted_at', '<unknown>')}"
            )
            continue
        workout = event.get("workout")
        if not isinstance(workout, dict):
            print(f"{event_type} | <missing workout payload>")
            continue
        print(
            f"{event_type} | {workout.get('id', '<unknown>')} | "
            f"{workout.get('updated_at', '<unknown>')} | "
            f"{workout.get('title', '<untitled>')}"
        )
    return 0


def cmd_hevy_api_sync_workouts(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    try:
        client = _build_hevy_client(args)
        with connect(db_path) as conn:
            initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
            since = args.since
            update_state = args.skip_tracker_sync
            if args.full:
                workouts = client.iter_workouts(page_size=args.page_size)
                result = sync_hevy_workouts(
                    conn,
                    workouts=workouts,
                    mode="full",
                    update_state=update_state,
                )
            else:
                effective_since = since or get_hevy_last_sync_timestamp(conn)
                if effective_since:
                    events = client.iter_workout_events(
                        since=effective_since,
                        page_size=args.page_size,
                    )
                    result = sync_hevy_workout_events(
                        conn,
                        events=events,
                        since=effective_since,
                        update_state=update_state,
                    )
                else:
                    workouts = client.iter_workouts(page_size=args.page_size)
                    result = sync_hevy_workouts(
                        conn,
                        workouts=workouts,
                        mode="full",
                        update_state=update_state,
                    )
            tracker_result = None
            if not args.skip_tracker_sync:
                tracker_client = ExerciseTrackerClient(
                    base_url=get_exercise_tracker_url(args.tracker_url)
                )
                tracker_result = sync_hevy_tracker_for_sync_run(
                    conn,
                    tracker_client,
                    sync_run_id=result.sync_run_id,
                    mode=result.mode,
                    verify=not args.skip_tracker_verify,
                )
                update_hevy_sync_state(
                    conn,
                    mode=result.mode,
                    completed_at=result.completed_at,
                    since=result.since,
                )
    except (HevyApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ExerciseTrackerApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload = {
        "status": "synced",
        "mode": result.mode,
        "db_path": str(db_path),
        "sync_run_id": result.sync_run_id,
        "workout_count": result.workout_count,
        "deleted_count": result.deleted_count,
        "since": result.since,
        "completed_at": result.completed_at,
    }
    if tracker_result is not None:
        payload["tracker_sync"] = tracker_result
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(json.dumps(payload, indent=2))
    return 0


def cmd_hevy_api_list_exercise_templates(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        if args.all:
            templates = client.iter_exercise_templates(
                start_page=args.page,
                page_size=args.page_size,
            )
            payload: dict[str, object] = {
                "page": args.page,
                "page_count": None,
                "exercise_templates": templates,
            }
        else:
            payload = client.list_exercise_templates(
                page=args.page,
                page_size=args.page_size,
            )
            templates = payload.get("exercise_templates", [])
            if not isinstance(templates, list):
                raise HevyApiError(
                    "Unexpected Hevy API response: exercise_templates was not a list."
                )
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    page = payload.get("page", args.page)
    page_count = payload.get("page_count")
    print(
        f"page={page} page_count={page_count} exercise_templates={len(templates)}"
    )
    for template in templates:
        if not isinstance(template, dict):
            continue
        secondary = template.get("secondary_muscle_groups") or []
        if isinstance(secondary, list):
            secondary_text = ",".join(str(item) for item in secondary) or "-"
        else:
            secondary_text = str(secondary)
        print(
            f"{template.get('id', '<unknown>')} | "
            f"{template.get('title', '<untitled>')} | "
            f"type={template.get('type', '-')}"
            f" | primary={template.get('primary_muscle_group', '-')}"
            f" | secondary={secondary_text}"
            f" | custom={template.get('is_custom', '-')}"
        )
    return 0


def cmd_hevy_api_get_exercise_template(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_exercise_template(args.exercise_template_id)
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    secondary = payload.get("secondary_muscle_groups") or []
    if isinstance(secondary, list):
        secondary_text = ", ".join(str(item) for item in secondary) or "-"
    else:
        secondary_text = str(secondary)
    print(
        f"{payload.get('id', '<unknown>')} | {payload.get('title', '<untitled>')} | "
        f"type={payload.get('type', '-')} | "
        f"primary={payload.get('primary_muscle_group', '-')} | "
        f"secondary={secondary_text} | custom={payload.get('is_custom', '-')}"
    )
    return 0


def cmd_hevy_api_list_routines(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        if args.all:
            routines = client.iter_routines(
                start_page=args.page,
                page_size=args.page_size,
            )
            payload: dict[str, object] = {
                "page": args.page,
                "page_count": None,
                "routines": routines,
            }
        else:
            payload = client.list_routines(page=args.page, page_size=args.page_size)
            routines = payload.get("routines", [])
            if not isinstance(routines, list):
                raise HevyApiError(
                    "Unexpected Hevy API response: routines was not a list."
                )
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    page = payload.get("page", args.page)
    page_count = payload.get("page_count")
    print(f"page={page} page_count={page_count} routines={len(routines)}")
    for routine in routines:
        if not isinstance(routine, dict):
            continue
        exercises = routine.get("exercises")
        exercise_count = len(exercises) if isinstance(exercises, list) else 0
        print(
            f"{routine.get('id', '<unknown>')} | "
            f"{routine.get('title', '<untitled>')} | "
            f"folder_id={routine.get('folder_id', '-')}"
            f" | exercises={exercise_count}"
        )
    return 0


def cmd_hevy_api_get_routine(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_routine(args.routine_id)
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    routine = payload.get("routine", payload)
    if not isinstance(routine, dict):
        routine = payload
    exercises = routine.get("exercises")
    exercise_count = len(exercises) if isinstance(exercises, list) else 0
    print(
        f"{routine.get('id', '<unknown>')} | "
        f"{routine.get('title', '<untitled>')} | "
        f"folder_id={routine.get('folder_id', '-')} | exercises={exercise_count}"
    )
    return 0


def cmd_hevy_api_create_routine(args: argparse.Namespace) -> int:
    try:
        raw_payload = _read_json_input(args.input, args.stdin)
        request_payload = _normalize_create_routine_payload(raw_payload)
        client = _build_hevy_client(args)
        payload = client.create_routine(request_payload)
    except (HevyApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    routine = payload.get("routine", payload)
    if not isinstance(routine, dict):
        routine = payload
    exercises = routine.get("exercises")
    exercise_count = len(exercises) if isinstance(exercises, list) else 0
    print(
        f"created | {routine.get('id', '<unknown>')} | "
        f"{routine.get('title', '<untitled>')} | "
        f"folder_id={routine.get('folder_id', '-')} | exercises={exercise_count}"
    )
    return 0


def cmd_hevy_api_list_routine_folders(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        if args.all:
            folders = client.iter_routine_folders(
                start_page=args.page,
                page_size=args.page_size,
            )
            payload: dict[str, object] = {
                "page": args.page,
                "page_count": None,
                "routine_folders": folders,
            }
        else:
            payload = client.list_routine_folders(page=args.page, page_size=args.page_size)
            folders = payload.get("routine_folders", [])
            if not isinstance(folders, list):
                raise HevyApiError(
                    "Unexpected Hevy API response: routine_folders was not a list."
                )
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    page = payload.get("page", args.page)
    page_count = payload.get("page_count")
    print(f"page={page} page_count={page_count} routine_folders={len(folders)}")
    for folder in folders:
        if not isinstance(folder, dict):
            continue
        print(
            f"{folder.get('id', '<unknown>')} | "
            f"index={folder.get('index', '-')} | "
            f"{folder.get('title', '<untitled>')}"
        )
    return 0


def cmd_hevy_api_get_routine_folder(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.get_routine_folder(args.folder_id)
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(
        f"{payload.get('id', '<unknown>')} | "
        f"index={payload.get('index', '-')} | {payload.get('title', '<untitled>')}"
    )
    return 0


def cmd_hevy_api_create_routine_folder(args: argparse.Namespace) -> int:
    try:
        client = _build_hevy_client(args)
        payload = client.create_routine_folder(
            {"routine_folder": {"title": args.title}}
        )
    except HevyApiError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(
        f"created | {payload.get('id', '<unknown>')} | "
        f"index={payload.get('index', '-')} | {payload.get('title', '<untitled>')}"
    )
    return 0


def cmd_exercise_tracker_migrate_local_data(args: argparse.Namespace) -> int:
    db_path = get_db_path(args.db)
    client = ExerciseTrackerClient(
        base_url=get_exercise_tracker_url(args.base_url)
    )
    try:
        with connect(db_path) as conn:
            initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
            payload = migrate_local_data(
                conn,
                client,
                verify=args.verify,
            )
    except (ExerciseTrackerApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload["db_path"] = str(db_path)
    payload["base_url"] = client.base_url
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(json.dumps(payload, indent=2))
    return 0


def cmd_exercise_tracker_verify_local_data(args: argparse.Namespace) -> int:
    try:
        client = ExerciseTrackerClient(
            base_url=get_exercise_tracker_url(args.base_url)
        )
        db_path = get_db_path(args.db)
        with connect(db_path) as conn:
            initialize_schema(conn, SCHEMA_PATH.read_text(encoding="utf-8"))
            payload = verify_local_data(conn, client)
    except (ExerciseTrackerApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    payload["db_path"] = str(db_path)
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(json.dumps(payload, indent=2))
    return 0


def cmd_exercise_tracker_import_hevy_text(args: argparse.Namespace) -> int:
    raw_text = _read_input(args.input, args.stdin)
    try:
        parsed = parse_workout(raw_text)
        payload = build_tracker_workout_from_hevy_text(raw_text, parsed)
        client = ExerciseTrackerClient(
            base_url=get_exercise_tracker_url(args.base_url)
        )
        created = client.create_workout(payload)
    except (ExerciseTrackerApiError, HevyParseError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    response_payload = {
        "status": "imported",
        "base_url": client.base_url,
        "workout_id": created["id"],
        "title": parsed.title,
        "started_at": parsed.started_at,
        "exercise_count": len(parsed.exercises),
    }
    if args.json:
        print(json.dumps(response_payload, indent=2))
        return 0

    print(json.dumps(response_payload, indent=2))
    return 0


def cmd_exercise_tracker_import_fit(args: argparse.Namespace) -> int:
    raw_bytes, source, source_url, filename = _read_fit_input(args.input, args.url)
    try:
        parsed = parse_fit_run(
            raw_bytes,
            source=source,
            source_url=source_url,
            filename=filename,
        )
    except FitParseError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if parsed.distance_m < MIN_FIT_RUN_DISTANCE_M:
        payload = {
            "status": "skipped_short_run",
            "title": parsed.title,
            "started_at": parsed.started_at,
            "distance_m": parsed.distance_m,
            "min_distance_m": MIN_FIT_RUN_DISTANCE_M,
        }
        print(json.dumps(payload, indent=2))
        return 0

    try:
        payload = build_tracker_run_from_parsed_fit(raw_bytes, parsed)
        client = ExerciseTrackerClient(
            base_url=get_exercise_tracker_url(args.base_url)
        )
        created = client.create_run(payload)
    except (ExerciseTrackerApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    response_payload = {
        "status": "imported",
        "base_url": client.base_url,
        "run_id": created["id"],
        "title": parsed.title,
        "sport": parsed.sport,
        "sub_sport": parsed.sub_sport,
        "started_at": parsed.started_at,
        "ended_at": parsed.ended_at,
        "duration_seconds": parsed.duration_seconds,
        "distance_m": parsed.distance_m,
        "point_count": len(parsed.points),
    }
    if args.json:
        print(json.dumps(response_payload, indent=2))
        return 0

    print(json.dumps(response_payload, indent=2))
    return 0


def _read_input(input_path: str | None, read_stdin: bool) -> str:
    if input_path:
        return Path(input_path).read_text(encoding="utf-8")
    if read_stdin:
        return sys.stdin.read()
    raise ValueError("Either an input path or stdin is required")


def _read_fit_input(
    input_path: str | None,
    url: str | None,
) -> tuple[bytes, str, str | None, str | None]:
    if input_path:
        path = Path(input_path).expanduser().resolve()
        return read_fit_file(path), "fit_file", None, path.name
    if url:
        with urlopen(url) as response:
            payload = response.read()
        filename = Path(urlparse(url).path).name or None
        return payload, "fit_url", url, filename
    raise ValueError("Either an input path or URL is required")


def _read_json_input(input_path: str | None, read_stdin: bool) -> dict[str, object]:
    raw_text = _read_input(input_path, read_stdin)
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON payload: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError("JSON payload must be an object.")
    return payload


def _normalize_create_routine_payload(
    payload: dict[str, object],
) -> dict[str, object]:
    routine_payload = payload.get("routine", payload)
    if not isinstance(routine_payload, dict):
        raise ValueError("Routine payload must be an object.")
    title = routine_payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Routine payload requires a non-empty title.")
    exercises = routine_payload.get("exercises")
    if not isinstance(exercises, list) or not exercises:
        raise ValueError("Routine payload requires a non-empty exercises list.")
    for exercise_index, exercise in enumerate(exercises):
        if not isinstance(exercise, dict):
            raise ValueError(f"Exercise {exercise_index} must be an object.")
        template_id = exercise.get("exercise_template_id")
        if not isinstance(template_id, str) or not template_id.strip():
            raise ValueError(
                f"Exercise {exercise_index} requires exercise_template_id."
            )
        sets = exercise.get("sets")
        if not isinstance(sets, list) or not sets:
            raise ValueError(f"Exercise {exercise_index} requires a non-empty sets list.")
        for set_index, set_payload in enumerate(sets):
            if not isinstance(set_payload, dict):
                raise ValueError(
                    f"Exercise {exercise_index} set {set_index} must be an object."
                )
            set_type = set_payload.get("type")
            if not isinstance(set_type, str) or not set_type.strip():
                raise ValueError(
                    f"Exercise {exercise_index} set {set_index} requires type."
                )
    return {"routine": routine_payload}


def _build_hevy_client(args: argparse.Namespace) -> HevyClient:
    return HevyClient(
        api_key=resolve_api_key(args.api_key),
        base_url=args.base_url,
    )
