from __future__ import annotations

import argparse
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workout_data.cli import MIN_FIT_RUN_DISTANCE_M, cmd_import_fit
from workout_data.fit import ParsedRun
from workout_data.repository import RunImportResult


def _parsed_run(*, distance_m: float) -> ParsedRun:
    return ParsedRun(
        source="fit_url",
        source_url="https://example.com/run.fit",
        filename="run.fit",
        title="Run",
        sport="running",
        sub_sport="street",
        started_at="2026-04-15T06:03:22+00:00",
        ended_at="2026-04-15T06:11:42+00:00",
        duration_seconds=499.731,
        distance_m=distance_m,
        total_calories=None,
        total_ascent_m=None,
        total_descent_m=None,
        start_lat=None,
        start_lon=None,
        end_lat=None,
        end_lon=None,
        points=[],
    )


class FitCliTest(unittest.TestCase):
    def test_cmd_import_fit_skips_short_run(self) -> None:
        args = argparse.Namespace(db=None, input=None, url="https://example.com/run.fit")

        with (
            patch(
                "workout_data.cli._read_fit_input",
                return_value=(b"fit-bytes", "fit_url", args.url, "run.fit"),
            ),
            patch("workout_data.cli.parse_fit_run", return_value=_parsed_run(distance_m=129.05)),
            patch("workout_data.cli.connect") as connect_mock,
            patch("workout_data.cli.initialize_schema") as initialize_schema_mock,
            patch("workout_data.cli.import_fit_run") as import_fit_run_mock,
            redirect_stdout(io.StringIO()) as stdout,
        ):
            rc = cmd_import_fit(args)

        self.assertEqual(rc, 0)
        connect_mock.assert_not_called()
        initialize_schema_mock.assert_not_called()
        import_fit_run_mock.assert_not_called()

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "skipped_short_run")
        self.assertEqual(payload["distance_m"], 129.05)
        self.assertEqual(payload["min_distance_m"], MIN_FIT_RUN_DISTANCE_M)

    def test_cmd_import_fit_imports_run_at_threshold(self) -> None:
        args = argparse.Namespace(db=None, input=None, url="https://example.com/run.fit")
        parsed = _parsed_run(distance_m=MIN_FIT_RUN_DISTANCE_M)
        fake_conn = MagicMock()
        fake_context = MagicMock()
        fake_context.__enter__.return_value = fake_conn
        fake_context.__exit__.return_value = None

        with (
            patch(
                "workout_data.cli._read_fit_input",
                return_value=(b"fit-bytes", "fit_url", args.url, "run.fit"),
            ),
            patch("workout_data.cli.parse_fit_run", return_value=parsed),
            patch("workout_data.cli.connect", return_value=fake_context) as connect_mock,
            patch("workout_data.cli.initialize_schema") as initialize_schema_mock,
            patch(
                "workout_data.cli.import_fit_run",
                return_value=RunImportResult(run_id=7, raw_import_id=11, deduped=False),
            ) as import_fit_run_mock,
            redirect_stdout(io.StringIO()) as stdout,
        ):
            rc = cmd_import_fit(args)

        self.assertEqual(rc, 0)
        connect_mock.assert_called_once()
        initialize_schema_mock.assert_called_once()
        import_fit_run_mock.assert_called_once_with(fake_conn, b"fit-bytes", parsed)

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "imported")
        self.assertEqual(payload["run_id"], 7)
        self.assertEqual(payload["distance_m"], MIN_FIT_RUN_DISTANCE_M)


if __name__ == "__main__":
    unittest.main()
