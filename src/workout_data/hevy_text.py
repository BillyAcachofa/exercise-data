from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any


SET_RE = re.compile(r"^Set (?P<number>[1-9]\d*): (?P<payload>.+)$")
WEIGHTED_RE = re.compile(
    r"^(?P<weight>\d+(?:\.\d+)?) kg x (?P<reps>\d+)$"
)
TIMED_RE = re.compile(
    r"^(?:(?P<minutes>\d+)min )?(?P<seconds>\d+)s$"
)
DISTANCE_TIMED_RE = re.compile(
    r"^(?P<distance>\d+(?:\.\d+)?) km - (?:(?P<minutes>\d+)min )?(?P<seconds>\d+)s$"
)
URL_RE = re.compile(r"^https://hevy\.com/workout/\S+$")


class HevyParseError(ValueError):
    """Raised when a Hevy text export cannot be parsed."""


@dataclass(frozen=True)
class ParsedSet:
    set_number: int
    distance_km: float | None
    weight_kg: float | None
    reps: int | None
    duration_seconds: int | None


@dataclass(frozen=True)
class ParsedExercise:
    order_index: int
    display_name: str
    base_name: str
    modifier: str | None
    sets: list[ParsedSet]


@dataclass(frozen=True)
class ParsedWorkout:
    source: str
    source_url: str | None
    title: str
    started_at: str
    exercises: list[ParsedExercise]


def normalize_text(raw_text: str) -> str:
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def compute_content_hash(raw_text: str) -> str:
    normalized = normalize_text(raw_text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_workout(raw_text: str) -> ParsedWorkout:
    normalized = normalize_text(raw_text)
    if not normalized:
        raise HevyParseError("Input is empty after normalization")

    lines = normalized.split("\n")
    non_blank_lines = [line for line in lines if line.strip()]
    if len(non_blank_lines) < 3:
        raise HevyParseError("Expected workout title, timestamp, and exercise data")

    title = non_blank_lines[0]
    started_at = _parse_datetime(non_blank_lines[1])
    body_lines = non_blank_lines[2:]
    source_url, body_lines = _strip_trailing_metadata(body_lines)
    exercises = _parse_exercises(body_lines)
    return ParsedWorkout(
        source="hevy_text",
        source_url=source_url,
        title=title,
        started_at=started_at,
        exercises=exercises,
    )


def _strip_trailing_metadata(lines: list[str]) -> tuple[str | None, list[str]]:
    working = list(lines)
    source_url: str | None = None
    if working and URL_RE.match(working[-1]):
        source_url = working.pop()
    if working and working[-1] == "@hevyapp":
        working.pop()
    if not working:
        raise HevyParseError("Workout has no exercises")
    return source_url, working


def _parse_exercises(lines: list[str]) -> list[ParsedExercise]:
    exercises: list[ParsedExercise] = []
    current_name: str | None = None
    current_sets: list[ParsedSet] = []

    def flush_current() -> None:
        nonlocal current_name, current_sets
        if current_name is None:
            return
        if not current_sets:
            raise HevyParseError(f"Exercise '{current_name}' has no sets")
        display_name, base_name, modifier = _split_exercise_name(current_name)
        exercises.append(
            ParsedExercise(
                order_index=len(exercises) + 1,
                display_name=display_name,
                base_name=base_name,
                modifier=modifier,
                sets=current_sets,
            )
        )
        current_name = None
        current_sets = []

    for line in lines:
        if line.startswith("Set "):
            if current_name is None:
                raise HevyParseError(f"Found set before exercise header: {line}")
            parsed_set = _parse_set(line)
            if any(item.set_number == parsed_set.set_number for item in current_sets):
                raise HevyParseError(
                    f"Duplicate set number {parsed_set.set_number} in '{current_name}'"
                )
            current_sets.append(parsed_set)
            continue
        flush_current()
        current_name = line

    flush_current()
    if not exercises:
        raise HevyParseError("Workout has no exercises")
    return exercises


def _split_exercise_name(name: str) -> tuple[str, str, str | None]:
    if name.endswith(")") and "(" in name:
        open_idx = name.rfind("(")
        if open_idx > 0:
            base_name = name[:open_idx].rstrip()
            modifier = name[open_idx + 1 : -1].strip()
            if base_name and modifier:
                return name, base_name, modifier
    return name, name, None


def _parse_set(line: str) -> ParsedSet:
    match = SET_RE.match(line)
    if not match:
        raise HevyParseError(f"Unsupported set line: {line}")
    set_number = int(match.group("number"))
    payload = match.group("payload")

    weighted_match = WEIGHTED_RE.match(payload)
    if weighted_match:
        return ParsedSet(
            set_number=set_number,
            distance_km=None,
            weight_kg=float(weighted_match.group("weight")),
            reps=int(weighted_match.group("reps")),
            duration_seconds=None,
        )

    distance_timed_match = DISTANCE_TIMED_RE.match(payload)
    if distance_timed_match:
        minutes = int(distance_timed_match.group("minutes") or "0")
        seconds = int(distance_timed_match.group("seconds"))
        return ParsedSet(
            set_number=set_number,
            distance_km=float(distance_timed_match.group("distance")),
            weight_kg=None,
            reps=None,
            duration_seconds=(minutes * 60) + seconds,
        )

    timed_match = TIMED_RE.match(payload)
    if timed_match:
        minutes = int(timed_match.group("minutes") or "0")
        seconds = int(timed_match.group("seconds"))
        return ParsedSet(
            set_number=set_number,
            distance_km=None,
            weight_kg=None,
            reps=None,
            duration_seconds=(minutes * 60) + seconds,
        )

    raise HevyParseError(f"Unknown set payload format: {payload}")


def _parse_datetime(value: str) -> str:
    candidates = (
        "%A, %b %d, %Y at %I:%M%p",
        "%a, %d %b %Y %H:%M:%S %z",
    )
    for pattern in candidates:
        try:
            parsed = datetime.strptime(value, pattern)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat()
        except ValueError:
            continue

    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError) as exc:
        raise HevyParseError(f"Unsupported workout datetime: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def to_dict(parsed: ParsedWorkout) -> dict[str, Any]:
    return {
        "source": parsed.source,
        "source_url": parsed.source_url,
        "title": parsed.title,
        "started_at": parsed.started_at,
        "exercises": [
            {
                "order_index": exercise.order_index,
                "display_name": exercise.display_name,
                "base_name": exercise.base_name,
                "modifier": exercise.modifier,
                "sets": [
                    {
                        "set_number": item.set_number,
                        "distance_km": item.distance_km,
                        "weight_kg": item.weight_kg,
                        "reps": item.reps,
                        "duration_seconds": item.duration_seconds,
                    }
                    for item in exercise.sets
                ],
            }
            for exercise in parsed.exercises
        ],
    }
