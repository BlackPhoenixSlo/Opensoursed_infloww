#!/usr/bin/env python3
import json
from pathlib import Path

import _harness

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / "loginExtensionMulti" / "manifest.json").read_text())


def case_every_content_script_host_has_a_host_permission():
    hosts = set(MANIFEST["host_permissions"])
    matches = {m for cs in MANIFEST["content_scripts"] for m in cs["matches"]}
    assert matches - hosts == set(), f"content-script hosts without host_permissions: {sorted(matches - hosts)}"


_harness.run()
