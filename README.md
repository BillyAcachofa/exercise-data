# Workout Data

Local SQLite tooling for importing and querying Hevy workout exports.

The tracked repo holds schema, importer code, and docs. The live database file
is kept outside the repo at `/workspace/data/workout-data/workouts.sqlite3` by
default so the code can be committed cleanly while the data can later be copied
or bind-mounted elsewhere.

## Current shape

- SQLite schema: `sql/schema.sql`
- Hevy text parser contract: `docs/hevy_parser_contract.md`
- CLI entrypoint: `python3 scripts/workout_data.py ...`
- Default database path: `/workspace/data/workout-data/workouts.sqlite3`

## Quick start

Initialize the database:

```sh
python3 scripts/workout_data.py init-db
```

Import a Hevy text export from a file:

```sh
python3 scripts/workout_data.py import-hevy-text --input path/to/export.txt
```

Read from stdin instead of a file:

```sh
pbpaste | python3 scripts/workout_data.py import-hevy-text --stdin
```

List the most recent workouts:

```sh
python3 scripts/workout_data.py list-workouts
```

Show the latest workout summary, including total lifted volume:

```sh
python3 scripts/workout_data.py workout-summary
```

Inspect a specific workout id:

```sh
python3 scripts/workout_data.py workout-summary --workout-id 1
```

Show all sets for a given exercise name:

```sh
python3 scripts/workout_data.py exercise-history "Lat Pulldown"
```

Override the DB path with `WORKOUT_DATA_DB_PATH=/some/other/path.sqlite3` if
you want to move storage later without changing the code.

## Notes

- Imports are content-hash deduped at the raw text layer.
- The importer currently implements the v1 text contract in
  `docs/hevy_parser_contract.md`.
- JSON import is not implemented yet because there is no locked sample format in
  the repo; once you send a real file, we can add a second importer cleanly.
