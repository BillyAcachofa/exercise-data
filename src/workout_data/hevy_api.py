from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_BASE_URL = "https://api.hevyapp.com"
API_KEY_ENV_VARS = ("WORKOUT_DATA_HEVY_API_KEY", "HEVY_API_KEY")


class HevyApiError(RuntimeError):
    """Raised when a Hevy API request cannot be completed."""


def resolve_api_key(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for env_var in API_KEY_ENV_VARS:
        value = os.environ.get(env_var)
        if value:
            return value
    env_names = ", ".join(API_KEY_ENV_VARS)
    raise HevyApiError(
        "Missing Hevy API key. Pass --api-key or set one of "
        f"{env_names}. Generate the key at https://hevy.com/settings?developer ."
    )


@dataclass(frozen=True)
class HevyClient:
    api_key: str
    base_url: str = DEFAULT_BASE_URL

    def list_workouts(
        self,
        *,
        page: int = 1,
        page_size: int = 5,
    ) -> dict[str, Any]:
        payload = self.get_json(
            "/v1/workouts",
            query={"page": page, "pageSize": page_size},
        )
        return _expect_object(payload, path="/v1/workouts")

    def iter_workouts(
        self,
        *,
        start_page: int = 1,
        page_size: int = 5,
    ) -> list[dict[str, Any]]:
        page = start_page
        items: list[dict[str, Any]] = []
        while True:
            payload = self.list_workouts(page=page, page_size=page_size)
            page_items = payload.get("workouts")
            if not isinstance(page_items, list):
                raise HevyApiError(
                    "Unexpected Hevy API response for /v1/workouts: "
                    "workouts was not a list."
                )
            items.extend(_coerce_object_list(page_items, path="/v1/workouts"))
            page_count = payload.get("page_count")
            if not isinstance(page_count, int) or page >= page_count:
                break
            page += 1
        return items

    def get_workout_count(self) -> dict[str, Any]:
        payload = self.get_json("/v1/workouts/count")
        return _expect_object(payload, path="/v1/workouts/count")

    def list_workout_events(
        self,
        *,
        since: str,
        page: int = 1,
        page_size: int = 5,
    ) -> dict[str, Any]:
        payload = self.get_json(
            "/v1/workouts/events",
            query={"since": since, "page": page, "pageSize": page_size},
        )
        return _expect_object(payload, path="/v1/workouts/events")

    def iter_workout_events(
        self,
        *,
        since: str,
        start_page: int = 1,
        page_size: int = 5,
    ) -> list[dict[str, Any]]:
        page = start_page
        items: list[dict[str, Any]] = []
        while True:
            payload = self.list_workout_events(
                since=since,
                page=page,
                page_size=page_size,
            )
            items.extend(_extract_workout_events(payload))
            page_count = payload.get("page_count")
            if not isinstance(page_count, int) or page >= page_count:
                break
            page += 1
        return items

    def get_workout(self, workout_id: str) -> dict[str, Any]:
        payload = self.get_json(f"/v1/workouts/{workout_id}")
        return _expect_object(payload, path=f"/v1/workouts/{workout_id}")

    def get_user_info(self) -> dict[str, Any]:
        payload = self.get_json("/v1/user/info")
        return _expect_object(payload, path="/v1/user/info")

    def list_exercise_templates(
        self,
        *,
        page: int = 1,
        page_size: int = 100,
    ) -> dict[str, Any]:
        payload = self.get_json(
            "/v1/exercise_templates",
            query={"page": page, "pageSize": page_size},
        )
        return _expect_object(payload, path="/v1/exercise_templates")

    def iter_exercise_templates(
        self,
        *,
        start_page: int = 1,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        page = start_page
        items: list[dict[str, Any]] = []
        while True:
            payload = self.list_exercise_templates(page=page, page_size=page_size)
            page_items = payload.get("exercise_templates")
            if not isinstance(page_items, list):
                raise HevyApiError(
                    "Unexpected Hevy API response for /v1/exercise_templates: "
                    "exercise_templates was not a list."
                )
            items.extend(_coerce_object_list(page_items, path="/v1/exercise_templates"))
            page_count = payload.get("page_count")
            if not isinstance(page_count, int) or page >= page_count:
                break
            page += 1
        return items

    def get_exercise_template(self, exercise_template_id: str) -> dict[str, Any]:
        payload = self.get_json(f"/v1/exercise_templates/{exercise_template_id}")
        return _expect_object(
            payload,
            path=f"/v1/exercise_templates/{exercise_template_id}",
        )

    def list_routines(
        self,
        *,
        page: int = 1,
        page_size: int = 5,
    ) -> dict[str, Any]:
        payload = self.get_json(
            "/v1/routines",
            query={"page": page, "pageSize": page_size},
        )
        return _expect_object(payload, path="/v1/routines")

    def iter_routines(
        self,
        *,
        start_page: int = 1,
        page_size: int = 5,
    ) -> list[dict[str, Any]]:
        page = start_page
        items: list[dict[str, Any]] = []
        while True:
            payload = self.list_routines(page=page, page_size=page_size)
            page_items = payload.get("routines")
            if not isinstance(page_items, list):
                raise HevyApiError(
                    "Unexpected Hevy API response for /v1/routines: "
                    "routines was not a list."
                )
            items.extend(_coerce_object_list(page_items, path="/v1/routines"))
            page_count = payload.get("page_count")
            if not isinstance(page_count, int) or page >= page_count:
                break
            page += 1
        return items

    def get_routine(self, routine_id: str) -> dict[str, Any]:
        payload = self.get_json(f"/v1/routines/{routine_id}")
        return _expect_object(payload, path=f"/v1/routines/{routine_id}")

    def create_routine(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self.post_json("/v1/routines", payload)
        return _expect_object(response, path="/v1/routines")

    def list_routine_folders(
        self,
        *,
        page: int = 1,
        page_size: int = 5,
    ) -> dict[str, Any]:
        payload = self.get_json(
            "/v1/routine_folders",
            query={"page": page, "pageSize": page_size},
        )
        return _expect_object(payload, path="/v1/routine_folders")

    def iter_routine_folders(
        self,
        *,
        start_page: int = 1,
        page_size: int = 5,
    ) -> list[dict[str, Any]]:
        page = start_page
        items: list[dict[str, Any]] = []
        while True:
            payload = self.list_routine_folders(page=page, page_size=page_size)
            page_items = payload.get("routine_folders")
            if not isinstance(page_items, list):
                raise HevyApiError(
                    "Unexpected Hevy API response for /v1/routine_folders: "
                    "routine_folders was not a list."
                )
            items.extend(_coerce_object_list(page_items, path="/v1/routine_folders"))
            page_count = payload.get("page_count")
            if not isinstance(page_count, int) or page >= page_count:
                break
            page += 1
        return items

    def get_routine_folder(self, folder_id: str) -> dict[str, Any]:
        payload = self.get_json(f"/v1/routine_folders/{folder_id}")
        return _expect_object(payload, path=f"/v1/routine_folders/{folder_id}")

    def create_routine_folder(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self.post_json("/v1/routine_folders", payload)
        return _expect_object(response, path="/v1/routine_folders")

    def get_json(
        self,
        path: str,
        *,
        query: dict[str, Any] | None = None,
    ) -> Any:
        return self._request_json(path, query=query)

    def post_json(self, path: str, body: dict[str, Any]) -> Any:
        return self._request_json(path, method="POST", body=body)

    def _request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url.rstrip('/')}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        request = Request(
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "api-key": self.api_key,
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
        )
        try:
            with urlopen(request, timeout=30) as response:
                raw_body = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace").strip()
            message = f"Hevy API request failed ({exc.code} {exc.reason}) for {path}"
            if detail:
                message = f"{message}: {detail}"
            raise HevyApiError(message) from exc
        except URLError as exc:
            raise HevyApiError(f"Hevy API request failed for {path}: {exc.reason}") from exc

        try:
            return json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise HevyApiError(
                f"Hevy API returned invalid JSON for {path}: {exc.msg}"
            ) from exc


def _expect_object(payload: Any, *, path: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HevyApiError(
            f"Unexpected Hevy API response for {path}: expected a JSON object."
        )
    return payload


def _coerce_object_list(payload: list[Any], *, path: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise HevyApiError(
                f"Unexpected Hevy API response for {path}: "
                f"item {index} was not a JSON object."
            )
        items.append(item)
    return items


def _extract_workout_events(payload: dict[str, Any]) -> list[dict[str, Any]]:
    events = payload.get("events")
    if isinstance(events, list):
        return _coerce_object_list(events, path="/v1/workouts/events")

    workouts = payload.get("workouts")
    if isinstance(workouts, list):
        normalized: list[dict[str, Any]] = []
        for workout in _coerce_object_list(workouts, path="/v1/workouts/events.workouts"):
            normalized.append({"type": "updated", "workout": workout})
        return normalized

    raise HevyApiError(
        "Unexpected Hevy API response for /v1/workouts/events: "
        "expected events or workouts list."
    )
