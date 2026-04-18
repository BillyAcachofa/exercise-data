from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
from pathlib import Path

import fitdecode


SEMICIRCLES_TO_DEGREES = 180 / 2**31


class FitParseError(ValueError):
    """Raised when a FIT file cannot be parsed into the expected run shape."""


@dataclass(frozen=True)
class ParsedRunPoint:
    point_index: int
    recorded_at: str
    lat: float
    lon: float
    altitude_m: float | None
    distance_m_from_start: float | None
    speed_m_s: float | None


@dataclass(frozen=True)
class ParsedRun:
    source: str
    source_url: str | None
    filename: str | None
    title: str
    sport: str
    sub_sport: str | None
    started_at: str
    ended_at: str
    duration_seconds: float
    distance_m: float
    total_calories: int | None
    total_ascent_m: float | None
    total_descent_m: float | None
    start_lat: float | None
    start_lon: float | None
    end_lat: float | None
    end_lon: float | None
    points: list[ParsedRunPoint]


def parse_fit_run(
    payload: bytes,
    *,
    source: str,
    filename: str | None = None,
    source_url: str | None = None,
) -> ParsedRun:
    session_fields: dict[str, object] | None = None
    points: list[ParsedRunPoint] = []

    try:
        with fitdecode.FitReader(payload) as fit:
            for frame in fit:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "session":
                    session_fields = {field.name: field.value for field in frame.fields}
                elif frame.name == "record":
                    point = _parse_record(frame, len(points))
                    if point is not None:
                        points.append(point)
    except fitdecode.FitError as exc:
        raise FitParseError(f"Invalid FIT data: {exc}") from exc

    if session_fields is None:
        raise FitParseError("FIT file did not contain a session message")

    started_at = _require_iso_datetime(session_fields.get("start_time"), "session.start_time")
    ended_at = _require_iso_datetime(session_fields.get("timestamp"), "session.timestamp")
    duration_seconds = _require_float(
        session_fields.get("total_elapsed_time"),
        "session.total_elapsed_time",
    )
    distance_m = _require_float(session_fields.get("total_distance"), "session.total_distance")
    sport = _require_text(session_fields.get("sport"), "session.sport")
    sub_sport = _optional_text(session_fields.get("sub_sport"))

    start_lat, start_lon = _lat_lon_pair(
        session_fields.get("start_position_lat"),
        session_fields.get("start_position_long"),
    )
    if points:
        if start_lat is None or start_lon is None:
            start_lat = points[0].lat
            start_lon = points[0].lon
        end_lat = points[-1].lat
        end_lon = points[-1].lon
    else:
        end_lat = None
        end_lon = None

    return ParsedRun(
        source=source,
        source_url=source_url,
        filename=filename,
        title=_default_title(sport, sub_sport),
        sport=sport,
        sub_sport=sub_sport,
        started_at=started_at,
        ended_at=ended_at,
        duration_seconds=duration_seconds,
        distance_m=distance_m,
        total_calories=_optional_int(session_fields.get("total_calories")),
        total_ascent_m=_optional_float(session_fields.get("total_ascent")),
        total_descent_m=_optional_float(session_fields.get("total_descent")),
        start_lat=start_lat,
        start_lon=start_lon,
        end_lat=end_lat,
        end_lon=end_lon,
        points=points,
    )


def read_fit_file(path: Path) -> bytes:
    return path.read_bytes()


def compute_binary_content_hash(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _parse_record(frame: fitdecode.FitDataMessage, point_index: int) -> ParsedRunPoint | None:
    fields = {field.name: field.value for field in frame.fields}
    lat, lon = _lat_lon_pair(fields.get("position_lat"), fields.get("position_long"))
    if lat is None or lon is None:
        return None
    altitude_m = _first_float(fields.get("enhanced_altitude"), fields.get("altitude"))
    speed_m_s = _first_float(fields.get("enhanced_speed"), fields.get("speed"))
    return ParsedRunPoint(
        point_index=point_index,
        recorded_at=_require_iso_datetime(fields.get("timestamp"), "record.timestamp"),
        lat=lat,
        lon=lon,
        altitude_m=altitude_m,
        distance_m_from_start=_optional_float(fields.get("distance")),
        speed_m_s=speed_m_s,
    )


def _default_title(sport: str, sub_sport: str | None) -> str:
    if sport == "running" and sub_sport == "street":
        return "Run"
    if sport == "running":
        return "Run"
    return sport.replace("_", " ").title()


def _lat_lon_pair(raw_lat: object, raw_lon: object) -> tuple[float | None, float | None]:
    if raw_lat is None or raw_lon is None:
        return None, None
    return _semicircles_to_degrees(raw_lat), _semicircles_to_degrees(raw_lon)


def _semicircles_to_degrees(value: object) -> float:
    return float(value) * SEMICIRCLES_TO_DEGREES


def _require_iso_datetime(value: object, field_name: str) -> str:
    if not isinstance(value, datetime):
        raise FitParseError(f"Missing or invalid {field_name}")
    return value.isoformat()


def _require_float(value: object, field_name: str) -> float:
    parsed = _optional_float(value)
    if parsed is None:
        raise FitParseError(f"Missing or invalid {field_name}")
    return parsed


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    return int(value)


def _first_float(*values: object) -> float | None:
    for value in values:
        parsed = _optional_float(value)
        if parsed is not None:
            return parsed
    return None


def _require_text(value: object, field_name: str) -> str:
    parsed = _optional_text(value)
    if parsed is None:
        raise FitParseError(f"Missing or invalid {field_name}")
    return parsed


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return str(value)
