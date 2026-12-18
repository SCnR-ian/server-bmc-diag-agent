"""Ways to read Redfish resources: over HTTP from a real BMC or mockup server,
from a DMTF mockup folder on disk, or from an in-memory tree (simulated fleet).

Every transport answers get("/redfish/v1/...") with the JSON payload, the same
shape a BMC returns, so the collector and checks never know which one is used.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path


class RedfishError(Exception):
    pass


def _norm(path: str) -> str:
    path = path.split("#", 1)[0].rstrip("/")
    return path or "/redfish/v1"


class HttpTransport:
    """Reads a live Redfish service (a BMC, or the DMTF Redfish Mockup Server)."""

    def __init__(self, base_url: str, auth: tuple[str, str] | None = None,
                 verify: bool = True, timeout: float = 10.0):
        import requests

        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        if auth:
            self.session.auth = auth
        self.session.verify = verify
        self.timeout = timeout

    def get(self, path: str) -> dict:
        url = self.base_url + _norm(path)
        try:
            resp = self.session.get(url, timeout=self.timeout)
        except Exception as exc:  # connection refused, timeout, TLS ...
            raise RedfishError(f"GET {url} failed: {exc.__class__.__name__}") from None
        if resp.status_code != 200:
            raise RedfishError(f"GET {url} -> HTTP {resp.status_code}")
        return resp.json()


class DirTransport:
    """Reads a DMTF mockup folder (each resource is <path>/index.json)."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def get(self, path: str) -> dict:
        rel = _norm(path)[len("/redfish/v1"):].lstrip("/")
        f = self.root / rel / "index.json"
        if not f.is_file():
            raise RedfishError(f"no resource {path}")
        return json.loads(f.read_text())


class TreeTransport:
    """Reads an in-memory {path: payload} tree, used for simulated fleets."""

    def __init__(self, tree: dict[str, dict]):
        self.tree = tree

    def get(self, path: str) -> dict:
        try:
            return copy.deepcopy(self.tree[_norm(path)])
        except KeyError:
            raise RedfishError(f"no resource {path}") from None


def load_tree(root: str | Path) -> dict[str, dict]:
    """Load a whole mockup folder into a {"/redfish/v1/...": payload} tree."""
    root = Path(root)
    tree = {}
    for f in root.rglob("index.json"):
        rel = f.parent.relative_to(root).as_posix()
        key = "/redfish/v1" + ("" if rel == "." else "/" + rel)
        tree[key] = json.loads(f.read_text())
    return tree
