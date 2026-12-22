"""Keep the npm build and extension panel aligned with the offline bundle and bridge."""
import json
import re
from pathlib import Path

from dfm_agent.config import available_profiles


EXT = Path(__file__).resolve().parents[1] / "extensions/lceda-dfm-guard"


def test_extension_npm_loader_contract() -> None:
    package = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    args = package["scripts"]["build"].split()
    assert "--format=iife" in args
    assert "--global-name=edaEsbuildExportName" in args
    # The published SDK uses 0.x, independent of the editor's engines.eda version.
    assert package["devDependencies"]["@jlceda/pro-api-types"].startswith("^0.")


def test_extension_offers_all_bridge_profiles() -> None:
    html = (EXT / "iframe/panel.html").read_text(encoding="utf-8")
    select = html.split('<select id="profile">', 1)[1].split("</select>", 1)[0]
    assert set(re.findall(r'<option value="([^"]+)"', select)) == set(available_profiles())
