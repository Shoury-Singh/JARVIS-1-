"""Allowlisted Home Assistant REST controls using an owner-configured token."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
from collections.abc import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class HomeAssistantError(RuntimeError):
    """A safe Home Assistant connection or API failure."""


JsonTransport = Callable[[Request, int], object]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class HomeAssistantConnector:
    ALLOWED_DOMAINS = frozenset(
        {"light", "switch", "fan", "climate", "scene", "script", "automation"}
    )
    SIMPLE_SERVICES = frozenset({"turn_on", "turn_off", "toggle"})
    HVAC_MODES = frozenset({"off", "heat", "cool", "auto", "heat_cool", "dry", "fan_only"})
    MAX_ENTITIES = 100
    MAX_RESPONSE_BYTES = 2_000_000
    TIMEOUT_SECONDS = 10
    ENTITY_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_]+$")

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: JsonTransport | None = None,
    ) -> None:
        self._base_url = self._validate_base_url(base_url)
        self._token = token.strip()
        if not self._token or any(ord(char) <= 32 or ord(char) == 127 for char in self._token):
            raise ValueError("Home Assistant token must be non-empty and contain no whitespace.")
        self._transport = transport or self._http_json

    @classmethod
    def from_environment(cls) -> HomeAssistantConnector | None:
        base_url = os.environ.get("HOME_ASSISTANT_URL", "").strip()
        token = os.environ.get("HOME_ASSISTANT_TOKEN", "").strip()
        if not base_url and not token:
            return None
        if not base_url or not token:
            raise ValueError(
                "Set both HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN to enable Home Assistant."
            )
        return cls(base_url, token)

    def list_entities(self, arguments: Mapping[str, object]) -> str:
        raw_domain = arguments.get("domain", "all")
        if not isinstance(raw_domain, str):
            raise TypeError("Home Assistant domain must be text.")
        domain = raw_domain.strip().casefold()
        if domain != "all" and domain not in self.ALLOWED_DOMAINS:
            raise ValueError(
                "Choose all, light, switch, fan, climate, scene, script, or automation."
            )
        states = self._request("GET", "/api/states")
        if not isinstance(states, list):
            raise HomeAssistantError("Home Assistant returned an invalid entity list.")
        matches: list[str] = []
        for item in states:
            if not isinstance(item, Mapping):
                continue
            entity_id = item.get("entity_id")
            if not isinstance(entity_id, str) or not self.ENTITY_ID_PATTERN.fullmatch(entity_id):
                continue
            item_domain = entity_id.split(".", 1)[0]
            if item_domain not in self.ALLOWED_DOMAINS or (
                domain != "all" and item_domain != domain
            ):
                continue
            attributes = item.get("attributes", {})
            friendly_name = (
                attributes.get("friendly_name", entity_id)
                if isinstance(attributes, Mapping)
                else entity_id
            )
            state = item.get("state", "unknown")
            matches.append(
                f"{str(friendly_name).replace(chr(10), ' ')[:100]} "
                f"({entity_id}): {str(state).replace(chr(10), ' ')[:80]}"
            )
            if len(matches) >= self.MAX_ENTITIES:
                break
        if not matches:
            return "Home Assistant returned no matching supported entities."
        return "\n".join(matches)

    def get_state(self, arguments: Mapping[str, object]) -> str:
        entity_id = self._entity_id(arguments.get("entity_id"))
        item = self._state(entity_id)
        attributes = item.get("attributes", {})
        name = (
            attributes.get("friendly_name", entity_id)
            if isinstance(attributes, Mapping)
            else entity_id
        )
        state = item.get("state", "unknown")
        return (
            f"{str(name).replace(chr(10), ' ')[:100]} ({entity_id}) "
            f"is {str(state).replace(chr(10), ' ')[:80]}."
        )

    def control(self, arguments: Mapping[str, object]) -> str:
        entity_id = self._entity_id(arguments.get("entity_id"))
        action = arguments.get("action")
        value = arguments.get("value", "")
        if not isinstance(action, str) or not isinstance(value, str):
            raise TypeError("Home Assistant action and value must be text.")
        action = action.strip().casefold()
        value = value.strip()
        domain = entity_id.split(".", 1)[0]
        item = self._state(entity_id)

        if domain in {"light", "switch", "fan"}:
            if action not in self.SIMPLE_SERVICES or value:
                raise ValueError(
                    "For lights, switches, and fans choose turn_on, turn_off, or toggle."
                )
            service = action
            service_data: dict[str, object] = {"entity_id": entity_id}
        elif domain == "climate":
            service, service_data = self._climate_service(entity_id, action, value, item)
        elif domain in {"scene", "script"}:
            if action != "activate" or value:
                raise ValueError("For scenes and scripts choose activate and leave value empty.")
            service = "turn_on"
            service_data = {"entity_id": entity_id}
        elif domain == "automation":
            if action != "trigger" or value:
                raise ValueError("For automations choose trigger and leave value empty.")
            service = "trigger"
            service_data = {"entity_id": entity_id}
        else:
            raise ValueError("That Home Assistant entity domain is not supported.")

        self._request("POST", f"/api/services/{domain}/{service}", service_data)
        return f"Home Assistant accepted {action} for {entity_id}."

    def _climate_service(
        self,
        entity_id: str,
        action: str,
        value: str,
        item: Mapping[str, object],
    ) -> tuple[str, dict[str, object]]:
        attributes = item.get("attributes", {})
        if not isinstance(attributes, Mapping):
            attributes = {}
        if action == "set_hvac_mode":
            modes = attributes.get("hvac_modes")
            if (
                value not in self.HVAC_MODES
                or not isinstance(modes, list)
                or value not in modes
            ):
                raise ValueError("Choose a supported HVAC mode reported by this climate entity.")
            return "set_hvac_mode", {"entity_id": entity_id, "hvac_mode": value}
        if action == "set_temperature":
            unit = attributes.get("temperature_unit")
            if unit not in {"°C", "C", "celsius", "°F", "F", "fahrenheit"}:
                raise ValueError("Home Assistant did not report a supported temperature unit.")
            try:
                temperature = float(value)
            except ValueError as exc:
                raise ValueError(
                    "Temperature must be a number in the entity's reported unit."
                ) from exc
            if not math.isfinite(temperature):
                raise ValueError("Temperature must be a finite number.")
            fahrenheit = str(unit).casefold() in {"°f", "f", "fahrenheit"}
            lower, upper = (64, 80) if fahrenheit else (18, 27)
            if not lower <= temperature <= upper:
                raise ValueError(f"Temperature must be between {lower} and {upper} {unit}.")
            return "set_temperature", {"entity_id": entity_id, "temperature": temperature}
        raise ValueError("For climate entities choose set_hvac_mode or set_temperature.")

    def _state(self, entity_id: str) -> Mapping[str, object]:
        item = self._request("GET", f"/api/states/{entity_id}")
        if not isinstance(item, Mapping):
            raise HomeAssistantError("Home Assistant returned an invalid entity state.")
        return item

    @classmethod
    def _entity_id(cls, raw: object) -> str:
        if (
            not isinstance(raw, str)
            or not cls.ENTITY_ID_PATTERN.fullmatch(raw.strip())
            or raw.strip().split(".", 1)[0] not in cls.ALLOWED_DOMAINS
        ):
            raise ValueError("Use an entity ID from a supported Home Assistant domain.")
        return raw.strip()

    @staticmethod
    def _validate_base_url(base_url: str) -> str:
        try:
            parsed = urlsplit(base_url.strip())
            hostname = parsed.hostname
            parsed.port
        except ValueError as exc:
            raise ValueError("Home Assistant URL is invalid.") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Home Assistant URL must be an HTTP(S) origin without credentials or paths."
            )
        if parsed.scheme == "http":
            normalized_host = hostname.casefold().rstrip(".")
            try:
                address = ipaddress.ip_address(normalized_host)
                local_host = address.is_private or address.is_loopback
            except ValueError:
                local_host = normalized_host in {"localhost", "homeassistant"} or (
                    normalized_host.endswith(".local")
                )
            if not local_host:
                raise ValueError("Use HTTPS for non-local Home Assistant URLs.")
        return f"{parsed.scheme}://{parsed.netloc}"

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
    ) -> object:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(
            self._base_url + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            return self._transport(request, self.TIMEOUT_SECONDS)
        except HTTPError as exc:
            if exc.code in {301, 302, 303, 307, 308}:
                raise HomeAssistantError(
                    "Home Assistant redirected the request; redirects are refused."
                ) from exc
            if exc.code in {401, 403}:
                raise HomeAssistantError(
                    "Home Assistant authorization failed; check the access token."
                ) from exc
            raise HomeAssistantError(f"Home Assistant returned HTTP {exc.code}.") from exc
        except URLError as exc:
            raise HomeAssistantError(
                "Could not connect to the configured Home Assistant server."
            ) from exc

    @classmethod
    def _http_json(cls, request: Request, timeout: int) -> object:
        try:
            with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
                payload = response.read(cls.MAX_RESPONSE_BYTES + 1)
        except HTTPError:
            raise
        if len(payload) > cls.MAX_RESPONSE_BYTES:
            raise HomeAssistantError("Home Assistant response exceeded the size limit.")
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HomeAssistantError("Home Assistant returned invalid JSON.") from exc
