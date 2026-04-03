"""Default scenario handler – pure CRUD, no special capabilities."""

from __future__ import annotations

from ..base import ConfigField, ResourceHandler
from .. import register_handler


class DefaultScenarioHandler(ResourceHandler):
    type_key = "scenario"
    subtype = "scenario"
    driver = None
    display_name = "Scenario"
    description = "Use-case scenario that bundles skills"
    capabilities = set()  # Pure CRUD, no actions

    def config_fields(self) -> list[ConfigField]:
        # Scenarios store their data in extra_json (examples, skills, image),
        # not in config_json.  No config fields needed.
        return []


register_handler(DefaultScenarioHandler())
