"""HC3 REST API client."""

from __future__ import annotations

import requests
from requests.auth import HTTPBasicAuth


class HC3Client:
    """Thin wrapper around requests.Session for the HC3 REST API."""

    def __init__(self, host: str, user: str, password: str) -> None:
        self.base_url = f"http://{host}/api"
        self._session = requests.Session()
        self._session.auth = HTTPBasicAuth(user, password)
        self._session.headers.update({"Content-Type": "application/json"})

    # ------------------------------------------------------------------
    # Core HTTP helpers
    # ------------------------------------------------------------------

    def get(self, path: str, **kwargs):
        resp = self._session.get(f"{self.base_url}{path}", **kwargs)
        resp.raise_for_status()
        return resp.json()

    def post(self, path: str, data, **kwargs):
        resp = self._session.post(f"{self.base_url}{path}", json=data, **kwargs)
        resp.raise_for_status()
        return resp.json() if resp.content else None

    def put(self, path: str, data, **kwargs):
        resp = self._session.put(f"{self.base_url}{path}", json=data, **kwargs)
        resp.raise_for_status()
        return resp.json() if resp.content else None

    def delete(self, path: str, **kwargs):
        resp = self._session.delete(f"{self.base_url}{path}", **kwargs)
        resp.raise_for_status()

    def exists(self, path: str) -> bool:
        """Return True if GET returns 2xx, False on 404, raise on other errors."""
        resp = self._session.get(f"{self.base_url}{path}")
        if resp.status_code == 404:
            return False
        resp.raise_for_status()
        return True

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    @classmethod
    def from_config(cls, config: dict) -> HC3Client:
        return cls(config["host"], config["user"], config["password"])
