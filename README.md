# Workout Data

Tooling for importing and querying Hevy workout exports and FIT run files,
with a local SQLite cache plus direct write paths into `exercise-tracker`.

The tracked repo holds schema, importer code, and docs. The live database file
is kept outside the repo at `/workspace/data/workout-data/workouts.sqlite3` by
default so the code can be committed cleanly while the data can later be copied
or bind-mounted elsewhere.

## Current shape

- SQLite schema: `sql/schema.sql`
- Hevy text parser contract: `docs/hevy_parser_contract.md`
- CLI entrypoint: `python3 scripts/workout_data.py ...`
- Default database path: `/workspace/data/workout-data/workouts.sqlite3`
- Default tracker URL: `https://exercise-tracker.int.alcachofa.faith`
- Python dependencies: `python3 -m pip install -r requirements.txt`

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

Import a Hevy text export straight into `exercise-tracker`:

```sh
pbpaste | python3 scripts/workout_data.py exercise-tracker import-hevy-text --stdin
```

Import a FIT run from a local file:

```sh
python3 scripts/workout_data.py import-fit --input path/to/run.fit
```

Import a FIT run directly from a URL:

```sh
python3 scripts/workout_data.py import-fit --url https://example.com/run.fit
```

Import a FIT run straight into `exercise-tracker`:

```sh
python3 scripts/workout_data.py exercise-tracker import-fit --url https://example.com/run.fit
```

Runs shorter than `250m` are skipped as likely accidental Runmeter noise and are not written to the database.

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

Check that your Hevy API key works:

```sh
export WORKOUT_DATA_HEVY_API_KEY="replace-me"
python3 scripts/workout_data.py hevy-api user-info
```

Show the total number of workouts on the Hevy account:

```sh
python3 scripts/workout_data.py hevy-api workout-count
```

List the first page of workouts from Hevy:

```sh
python3 scripts/workout_data.py hevy-api list-workouts
```

Fetch one workout by Hevy workout id:

```sh
python3 scripts/workout_data.py hevy-api get-workout b459cba5-cd6d-463c-abd6-54f8eafcadcb
```

List workout events since a timestamp:

```sh
python3 scripts/workout_data.py hevy-api list-workout-events --since 2026-01-01T00:00:00Z
```

Run a full Hevy workout-history sync. This refreshes the local `hevy_api_*`
cache tables and reconciles the resulting Hevy workouts into `exercise-tracker`:

```sh
python3 scripts/workout_data.py hevy-api sync-workouts --full --page-size 10
```

Run an incremental sync. If a prior sync exists, it uses the stored cursor;
otherwise it falls back to a full sync. The cursor only advances after the
tracker write succeeds:

```sh
python3 scripts/workout_data.py hevy-api sync-workouts --page-size 10
```

Force an incremental sync from a specific timestamp:

```sh
python3 scripts/workout_data.py hevy-api sync-workouts --since 2026-01-01T00:00:00Z --page-size 10
```

If you need a local-cache-only run while debugging, skip the tracker write:

```sh
python3 scripts/workout_data.py hevy-api sync-workouts --page-size 10 --skip-tracker-sync
```

Run the one-time bulk migration from the local cache into an empty
`exercise-tracker` instance and verify the created rows:

```sh
python3 scripts/workout_data.py exercise-tracker migrate-local-data --verify --json
```

Verify the current local cache still matches the live tracker:

```sh
python3 scripts/workout_data.py exercise-tracker verify-local-data --json
```

List the first page of Hevy exercise templates:

```sh
python3 scripts/workout_data.py hevy-api list-exercise-templates
```

Fetch the full exercise-template catalogue from Hevy:

```sh
python3 scripts/workout_data.py hevy-api list-exercise-templates --all --json
```

Inspect one Hevy exercise template by id:

```sh
python3 scripts/workout_data.py hevy-api get-exercise-template 05293BCA
```

List Hevy routines and routine folders:

```sh
python3 scripts/workout_data.py hevy-api list-routines
python3 scripts/workout_data.py hevy-api list-routine-folders
```

Create a routine folder:

```sh
python3 scripts/workout_data.py hevy-api create-routine-folder "Push Pull Legs"
```

Create a routine from JSON. The input can either be the full API body with a
top-level `routine` key, or just the routine object shown here:

```json
{
  "title": "Upper",
  "folder_id": null,
  "notes": "Focus on clean reps.",
  "exercises": [
    {
      "exercise_template_id": "05293BCA",
      "rest_seconds": 90,
      "notes": "Stay controlled.",
      "sets": [
        {
          "type": "normal",
          "weight_kg": 100,
          "reps": 8
        }
      ]
    }
  ]
}
```

```sh
python3 scripts/workout_data.py hevy-api create-routine --input upper.json
```

Override the DB path with `WORKOUT_DATA_DB_PATH=/some/other/path.sqlite3` if
you want to move storage later without changing the code.

## Notes

- Imports are content-hash deduped at the raw text layer.
- FIT imports are content-hash deduped at the raw file layer.
- Hevy API commands read the key from `WORKOUT_DATA_HEVY_API_KEY` or
  `HEVY_API_KEY` unless `--api-key` is passed.
- The live Hevy API docs currently describe `api-key` header auth and endpoints
  including `/v1/user/info`, `/v1/workouts`, `/v1/workouts/count`,
  `/v1/workouts/events`, `/v1/workouts/{workoutId}`,
  `/v1/exercise_templates`, `/v1/exercise_templates/{exerciseTemplateId}`,
  `/v1/routines`, `/v1/routines/{routineId}`, `/v1/routine_folders`, and
  `/v1/routine_folders/{folderId}`.
- The importer currently implements the v1 text contract in
  `docs/hevy_parser_contract.md`.
- Hevy API workout sync writes into parallel `hevy_api_*` tables so the older
  text-import tables can be kept for verification and dropped later.
- The local SQLite database is now best treated as cache and verification state;
  `exercise-tracker` is the intended long-term system of record.
- The default Hevy API sync path now writes to `exercise-tracker` as part of the
  same CLI command; if the tracker write fails, the local incremental cursor is
  intentionally left unadvanced so the next run can replay safely.
- FIT v1 stores one run plus ordered GPS points, prioritising route, distance,
  and timestamps rather than laps or sensor metrics.
- JSON import is not implemented yet because there is no locked sample format in
  the repo; once you send a real file, we can add a second importer cleanly.
