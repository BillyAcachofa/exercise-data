from __future__ import annotations

import json
import urllib.error
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class ExerciseTrackerApiError(RuntimeError):
    """Raised when the exercise-tracker API request fails."""


class ExerciseTrackerNotFoundError(ExerciseTrackerApiError):
    """Raised when the exercise-tracker resource does not exist."""


class ExerciseTrackerClient:
    def __init__(self, *, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def healthz(self) -> dict[str, object]:
        return self._request("GET", "/healthz")

    def list_workouts(self, *, limit: int = 20) -> dict[str, object]:
        return self._request("GET", "/v1/workouts", {"limit": limit})

    def get_workout(self, workout_id: int) -> dict[str, object]:
        return self._request("GET", f"/v1/workouts/{workout_id}")

    def create_workout(self, payload: dict[str, object]) -> dict[str, object]:
        return self._request("POST", "/v1/workouts", payload=payload)

    def update_workout(
        self,
        workout_id: int,
        payload: dict[str, object],
    ) -> dict[str, object]:
        return self._request("PUT", f"/v1/workouts/{workout_id}", payload=payload)

    def delete_workout(self, workout_id: int) -> None:
        self._request("DELETE", f"/v1/workouts/{workout_id}")

    def list_runs(self, *, limit: int = 20) -> dict[str, object]:
        return self._request("GET", "/v1/runs", {"limit": limit})

    def get_run(self, run_id: int) -> dict[str, object]:
        return self._request("GET", f"/v1/runs/{run_id}")

    def create_run(self, payload: dict[str, object]) -> dict[str, object]:
        return self._request("POST", "/v1/runs", payload=payload)

    def update_run(self, run_id: int, payload: dict[str, object]) -> dict[str, object]:
        return self._request("PUT", f"/v1/runs/{run_id}", payload=payload)

    def delete_run(self, run_id: int) -> None:
        self._request("DELETE", f"/v1/runs/{run_id}")

    def _request(
        self,
        method: str,
        path: str,
        query: dict[str, object] | None = None,
        payload: dict[str, object] | None = None,
    ) -> dict[str, object]:
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"

        body: bytes | None = None
        headers = {
            "Accept": "application/json",
        }
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = Request(url, data=body, method=method, headers=headers)
        try:
            with urlopen(request) as response:
                raw_body = response.read()
        except urllib.error.HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 404:
                raise ExerciseTrackerNotFoundError(
                    f"exercise-tracker resource not found for {path}"
                ) from exc
            message = (
                f"exercise-tracker request failed ({exc.code} {exc.reason}) for {path}"
            )
            if response_body:
                message = f"{message}: {response_body}"
            raise ExerciseTrackerApiError(message) from exc
        except urllib.error.URLError as exc:
            raise ExerciseTrackerApiError(
                f"exercise-tracker request failed for {path}: {exc.reason}"
            ) from exc

        if not raw_body:
            return {}

        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ExerciseTrackerApiError(
                f"exercise-tracker returned invalid JSON for {path}: {exc.msg}"
            ) from exc
        if not isinstance(parsed, dict):
            raise ExerciseTrackerApiError(
                f"Unexpected exercise-tracker response for {path}: expected object"
            )
        return parsed
