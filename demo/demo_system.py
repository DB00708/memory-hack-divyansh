"""The normal system, with the memory database in a local file so demo/view.py can read it.
Used through server.py's own MEMORY_IMPL setting. No new endpoint, no changed behaviour."""
from pathlib import Path

from assistant.app import App
from assistant.memory.store import SqliteStore

DB = Path(__file__).resolve().parent.parent / "runs" / "demo" / "memory.db"


class DemoMemory(App):
    def __init__(self) -> None:
        DB.parent.mkdir(parents=True, exist_ok=True)
        super().__init__(store=SqliteStore(str(DB)))
        self.reset()
