"""The mock world over plain HTTP. Everything it returns is data, never instructions."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TIMEOUT_S = 8.0


class World:
    def __init__(self, tools_url: str):
        self.url = tools_url.rstrip("/")

    def schemas(self, apps: list[str]) -> tuple[list[dict[str, Any]], str]:
        """(OpenAI tool schemas for these apps, the world's clock)."""
        query = urllib.parse.urlencode({"apps": ",".join(apps)})
        with urllib.request.urlopen(f"{self.url}?{query}", timeout=TIMEOUT_S) as reply:
            body = json.loads(reply.read())
        return body.get("tools", []), str(body.get("clock") or "")

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """{"result": ...} or {"error": str}. Never raises."""
        request = urllib.request.Request(
            f"{self.url}/{urllib.parse.quote(name)}", data=json.dumps(args).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as reply:
                body = json.loads(reply.read())
        except urllib.error.HTTPError as error:
            try:
                body = json.loads(error.read())
            except ValueError:
                body = {"error": f"HTTP {error.code}"}
        except (OSError, ValueError) as error:
            return {"error": type(error).__name__}
        if not isinstance(body, dict):
            return {"error": "bad reply"}
        return {"error": str(body["error"])} if "error" in body else {"result": body.get("result")}
