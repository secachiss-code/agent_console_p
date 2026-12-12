"""Include starter extensions in the release wheel built by scripts/build.sh."""

import json
import os
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        bundle = os.environ.get("ACONSOLE_BUILD_EXTENSIONS")
        if version == "standard" and bundle:
            folder = Path(bundle)
            index = json.loads((folder / "bundle.json").read_bytes())
            for name in ["bundle.json", *index["sha256"]]:
                if name != Path(name).name:
                    raise ValueError(f"Invalid starter extension filename: {name}")
                destination = f"bootstrap/starter_extensions/{name}"
                build_data["force_include"][str(folder / name)] = destination
