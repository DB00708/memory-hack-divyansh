"""Kit entry point: server.py loads MemorySystem from here. The system lives in assistant/."""
from __future__ import annotations

from assistant.app import App


class MemorySystem(App):
    """reset(), add_message(), answer() and act(), as server.py expects."""
