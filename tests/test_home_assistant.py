"""Tests for bounded Home Assistant REST access."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from integrations.home_assistant import HomeAssistantConnector
from security.permissions import RiskLevel
from tools.filesystem import WorkspaceFileTools
from tools.registry import build_default_registry


class HomeAssistantConnectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.states = [
            {
                "entity_id": "light.living_room",
                "state": "off",
                "attributes": {"friendly_name": "Living room"},
            },
            {
                "entity_id": "climate.downstairs",
                "state": "cool",
                "attributes": {
                    "friendly_name": "Downstairs AC",
                    "temperature_unit": "°C",
                    "hvac_modes": ["off", "cool", "heat", "auto"],
                },
            },
            {
                "entity_id": "sensor.outside",
                "state": "19",
                "attributes": {"friendly_name": "Outside"},
            },
            {
                "entity_id": "automation.morning_routine",
                "state": "on",
                "attributes": {"friendly_name": "Morning routine"},
            },
        ]
        self.requests = []

        def transport(request, _timeout):
            self.requests.append(request)
            if request.full_url.endswith("/api/states"):
                return self.states
            if "/api/states/" in request.full_url:
                entity_id = request.full_url.rsplit("/", 1)[-1]
                return next(
                    (state for state in self.states if state["entity_id"] == entity_id),
                    None,
                )
            if request.get_method() == "POST":
                return []
            raise AssertionError(f"Unexpected request: {request.full_url}")

        self.connector = HomeAssistantConnector(
            "http://homeassistant.local:8123",
            "private-token",
            transport=transport,
        )

    def test_lists_only_supported_entities_and_reads_states(self) -> None:
        listed = self.connector.list_entities({"domain": "all"})
        self.assertIn("Living room (light.living_room): off", listed)
        self.assertNotIn("sensor.outside", listed)
        self.assertIn(
            "Downstairs AC (climate.downstairs) is cool.",
            self.connector.get_state({"entity_id": "climate.downstairs"}),
        )
        self.assertEqual(
            self.requests[-1].get_header("Authorization"),
            "Bearer private-token",
        )

    def test_light_control_posts_only_the_fixed_service_and_entity(self) -> None:
        result = self.connector.control(
            {"entity_id": "light.living_room", "action": "turn_on", "value": ""}
        )
        request = self.requests[-1]
        self.assertEqual(
            request.full_url,
            "http://homeassistant.local:8123/api/services/light/turn_on",
        )
        self.assertEqual(json.loads(request.data), {"entity_id": "light.living_room"})
        self.assertIn("accepted turn_on", result)

    def test_climate_controls_validate_entity_modes_and_comfort_range(self) -> None:
        self.connector.control(
            {
                "entity_id": "climate.downstairs",
                "action": "set_temperature",
                "value": "23.5",
            }
        )
        self.assertEqual(
            json.loads(self.requests[-1].data),
            {"entity_id": "climate.downstairs", "temperature": 23.5},
        )
        with self.assertRaisesRegex(ValueError, "between 18 and 27"):
            self.connector.control(
                {
                    "entity_id": "climate.downstairs",
                    "action": "set_temperature",
                    "value": "35",
                }
            )
        with self.assertRaisesRegex(ValueError, "supported HVAC mode"):
            self.connector.control(
                {
                    "entity_id": "climate.downstairs",
                    "action": "set_hvac_mode",
                    "value": "emergency",
                }
            )

    def test_triggers_only_a_selected_home_assistant_automation(self) -> None:
        self.connector.control(
            {
                "entity_id": "automation.morning_routine",
                "action": "trigger",
                "value": "",
            }
        )
        request = self.requests[-1]
        self.assertEqual(
            request.full_url,
            "http://homeassistant.local:8123/api/services/automation/trigger",
        )
        self.assertEqual(
            json.loads(request.data),
            {"entity_id": "automation.morning_routine"},
        )

    def test_rejects_unregistered_entities_and_arbitrary_services(self) -> None:
        with self.assertRaisesRegex(ValueError, "supported Home Assistant domain"):
            self.connector.control(
                {"entity_id": "lock.front_door", "action": "unlock", "value": ""}
            )
        with self.assertRaisesRegex(ValueError, "turn_on"):
            self.connector.control(
                {"entity_id": "light.living_room", "action": "run_script", "value": ""}
            )
        self.assertFalse(any(request.get_method() == "POST" for request in self.requests))

    def test_requires_https_for_remote_hosts_and_both_environment_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "Use HTTPS"):
            HomeAssistantConnector("http://assistant.example.com", "token")
        with patch.dict(
            os.environ,
            {"HOME_ASSISTANT_URL": "http://homeassistant.local:8123", "HOME_ASSISTANT_TOKEN": ""},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "Set both"):
                HomeAssistantConnector.from_environment()

    def test_home_assistant_tools_are_registered_as_approval_gated_controls(self) -> None:
        with TemporaryDirectory() as temp_dir:
            registry = build_default_registry(
                WorkspaceFileTools(Path(temp_dir) / "workspace"),
                home_assistant=self.connector,
            )
        self.assertEqual(
            registry.get("home_assistant_list_entities").risk_level,
            RiskLevel.OBSERVE,
        )
        self.assertEqual(
            registry.get("home_assistant_control").risk_level,
            RiskLevel.CONTROLLED,
        )
        with self.assertRaises(KeyError):
            registry.get("run_shell_command")


if __name__ == "__main__":
    unittest.main()
