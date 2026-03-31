# Hevy Text Parser Contract v1

This contract defines how a Telegram-pasted Hevy text export is turned into rows in SQLite.

## Repository layout

- Schema: `workout-data/sql/schema.sql`
- Parser contract: `workout-data/docs/hevy_parser_contract.md`

## Input shape

Expected input is the plain-text export body from Hevy, for example:

```text
Arms but different
Tuesday, Mar 24, 2026 at 7:22am

Lat Pulldown (Cable)
Set 1: 39 kg x 10
Set 2: 45 kg x 10
Set 3: 52 kg x 5
```

The parser should accept trailing blank lines, an optional `@hevyapp` line, and an optional Hevy workout URL.

## Persistence flow

1. Store the original pasted message exactly as received in `raw_text_imports.content`.
2. Compute `content_hash` from normalized text for dedupe.
3. Parse the workout title and workout start time.
4. Parse exercises in order.
5. Parse sets under each exercise in order.
6. Insert one linked row into `workouts`, `workout_exercises`, and `exercise_sets`.

If the same `content_hash` already exists, the importer should treat the message as already imported and return the existing workout id instead of creating duplicates.

## Normalization for hashing

Use a normalized copy of the text for hashing only. Keep the stored raw text unchanged.

Normalization rules:

- Convert `\r\n` to `\n`.
- Trim leading and trailing whitespace for the whole message.
- Drop trailing spaces on each line.
- Collapse runs of 3 or more blank lines to 2 blank lines.

Suggested hash input: SHA-256 of the normalized text bytes.

## Parsing rules

### Workout header

- First non-blank line: `title`
- Second non-blank line: `started_at`
- `started_at` should be converted to ISO 8601 UTC or a chosen local timezone-aware timestamp during import.
- Everything after the header is exercise content, ignoring a final `@hevyapp` line and a final `https://hevy.com/workout/...` line.

### Exercise header

Any non-blank line that does not start with `Set ` begins a new exercise.

Examples:

- `Lat Pulldown (Cable)`
- `Triceps Pushdown`
- `Russian Twist (Weighted)`

Exercise name split rules:

- If the line ends in `(<modifier>)`, store the full line in `display_name`.
- Store the text before the last `(` as `base_name`.
- Store the inner text as `modifier`.
- Otherwise, `display_name` and `base_name` are the same, and `modifier` is `NULL`.

### Set lines

Each set line must match `Set N: <payload>`, where `N` is a positive integer.

Supported payload types in v1:

1. Weighted reps

```text
Set 1: 39 kg x 10
```

Stored as:

- `weight_kg = 39`
- `reps = 10`
- `duration_seconds = NULL`

2. Timed sets

```text
Set 1: 1min 0s
Set 2: 50s
```

Stored as:

- `weight_kg = NULL`
- `reps = NULL`
- `duration_seconds = total seconds`

### Duration parsing

Accepted forms in v1:

- `50s`
- `1min 0s`
- `2min 15s`

Conversion:

- `50s` -> `50`
- `1min 0s` -> `60`
- `2min 15s` -> `135`

## Validation rules

- There must be exactly one workout title.
- There must be exactly one workout datetime.
- Every exercise must have at least one set.
- Set numbers must be unique within an exercise.
- At least one of `reps` or `duration_seconds` must be present for every set.
- Unknown set payload formats should fail the import loudly rather than being guessed.

## Expected structured output

Before writing to SQLite, the parser should be able to produce this logical structure:

```json
{
  "source": "hevy_text",
  "source_url": "https://hevy.com/workout/Wx3zSnN1nGr",
  "title": "Arms but different",
  "started_at": "2026-03-24T07:22:00+00:00",
  "exercises": [
    {
      "order_index": 1,
      "display_name": "Lat Pulldown (Cable)",
      "base_name": "Lat Pulldown",
      "modifier": "Cable",
      "sets": [
        { "set_number": 1, "weight_kg": 39, "reps": 10, "duration_seconds": null },
        { "set_number": 2, "weight_kg": 45, "reps": 10, "duration_seconds": null },
        { "set_number": 3, "weight_kg": 52, "reps": 5, "duration_seconds": null }
      ]
    },
    {
      "order_index": 9,
      "display_name": "Plank",
      "base_name": "Plank",
      "modifier": null,
      "sets": [
        { "set_number": 1, "weight_kg": null, "reps": null, "duration_seconds": 60 },
        { "set_number": 2, "weight_kg": null, "reps": null, "duration_seconds": 50 }
      ]
    }
  ]
}
```

## SQL mapping

- Insert raw text into `raw_text_imports`.
- Insert one row into `workouts` with `raw_import_id`.
- Insert one row per exercise into `workout_exercises`.
- Insert one row per set into `exercise_sets`.

Recommended transaction behavior:

- Wrap the full import in a single transaction.
- If parsing or insert validation fails, roll back the whole import.

## Query examples this schema supports

```sql
SELECT w.started_at, es.weight_kg, es.reps
FROM workouts w
JOIN workout_exercises we ON we.workout_id = w.id
JOIN exercise_sets es ON es.workout_exercise_id = we.id
WHERE we.base_name = 'Lat Pulldown'
ORDER BY w.started_at DESC, es.set_number ASC;
```

```sql
SELECT w.title, w.started_at
FROM workouts w
JOIN workout_exercises we ON we.workout_id = w.id
WHERE we.base_name = 'Face Pull'
ORDER BY w.started_at DESC;
```
