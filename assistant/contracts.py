"""Shared types and interfaces. Owned by the manager thread: other threads ask for changes, they do not edit.

The stores and fields follow the participant's version 3 diagrams (docs/design/diagrams/v3-*).
Field names are implementation detail. Where a diagram is silent, say so in code with:
    # model proposal, not approved: <open item number or reason>
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Protocol, Sequence

Endpoint = Literal["message", "answer", "act"]
Mode = Literal["direct", "quoted"]
Origin = Literal["stated", "inferred"]
ClaimStatus = Literal["current", "closed", "cancelled", "disputed", "ambiguous", "quarantined"]
ChangeType = Literal["same", "set", "cancel", "exception"]


# ------------------------------------------------------------------ memory records ----
@dataclass
class Part:
    """One raw piece of an incoming message. Saved before any model call."""
    id: str                      # "<message_id>#<n>"
    message_id: str
    ts: str                      # ISO 8601 with offset, from the message
    said_by: str                 # "user", "assistant", or a contact's name or handle
    mode: Mode                   # set by code. The model may only downgrade direct -> quoted
    text: str
    channel: Literal["chat", "event"]
    source: str = "chat"         # chat | inbound | user | assistant
    op: str = ""                 # event op, empty for chat
    data: dict[str, Any] = field(default_factory=dict)   # raw event data
    relevance: str = ""
    pending: bool = False        # extraction failed and must be rerun


@dataclass
class Claim:
    """One fact. Slot key = subject_id + predicate + qualifier."""
    id: str
    subject_id: str
    predicate: str
    qualifier: str
    value: str                   # canonical value from the normaliser
    span: str                    # exact quoted words that support it
    origin: Origin
    status: ClaimStatus
    valid_from: str
    valid_to: str | None = None
    observed_at: str = ""
    reason: str = ""             # for example the reason for a cancellation
    one_day: bool = False        # a one-day exception
    family: str = ""             # fact family, used by forget
    text: str = ""               # short readable statement, used for search and answers


@dataclass
class Support:
    claim_id: str
    part_id: str
    kind: Literal["root", "copy"]
    copied_from: str | None = None     # part_id of the root that this copy repeats


@dataclass
class Entity:
    id: str
    name: str
    aliases: list[str] = field(default_factory=list)
    resolved: bool = True


@dataclass
class Tombstone:
    """What remains after a forget. Holds no readable text: keyed hashes only."""
    id: str
    ts: str
    counts: dict[str, int] = field(default_factory=dict)
    term_hashes: list[str] = field(default_factory=list)
    value_hashes: list[str] = field(default_factory=list)
    slot_keys: list[str] = field(default_factory=list)       # keyed hashes
    families: list[str] = field(default_factory=list)        # keyed hashes


@dataclass
class SearchHit:
    kind: Literal["claim", "part"]
    id: str
    score: float


@dataclass
class ForgetOp:
    part_id: str                      # the user + direct part that asked
    target_words: str
    kind: Literal["fact", "message"] = "fact"
    family: str = ""
    entities: list[str] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)       # labelled "in"
    part_ids: list[str] = field(default_factory=list)        # labelled "in"
    used_model: bool = False


class Store(Protocol):
    def reset(self) -> None: ...

    def add_part(self, part: Part) -> None: ...
    def get_part(self, part_id: str) -> Part | None: ...
    def update_part(self, part: Part) -> None: ...
    def parts(self, *, message_id: str | None = None, pending: bool | None = None) -> list[Part]: ...
    def delete_parts(self, part_ids: Iterable[str]) -> None: ...

    def add_claim(self, claim: Claim) -> None: ...
    def get_claim(self, claim_id: str) -> Claim | None: ...
    def update_claim(self, claim: Claim) -> None: ...
    def claims(self, *, subject_id: str | None = None, predicate: str | None = None,
               qualifier: str | None = None, family: str | None = None,
               statuses: Sequence[str] | None = None) -> list[Claim]: ...
    def delete_claims(self, claim_ids: Iterable[str]) -> None: ...

    def add_support(self, support: Support) -> None: ...
    def supports(self, *, claim_id: str | None = None, part_id: str | None = None,
                 copied_from: str | None = None) -> list[Support]: ...
    def delete_supports(self, *, claim_id: str | None = None, part_id: str | None = None) -> None: ...

    def upsert_entity(self, entity: Entity) -> None: ...
    def entities(self, name: str | None = None) -> list[Entity]: ...

    def search(self, query: str, k: int = 20, kinds: Sequence[str] = ("claim", "part")) -> list[SearchHit]:
        """Keyword (FTS5) plus meaning (bge-small) search. Deleted rows never return."""
        ...

    def add_tombstone(self, tombstone: Tombstone) -> None: ...
    def tombstones(self) -> list[Tombstone]: ...

    def add_action(self, record: dict[str, Any]) -> None: ...
    def actions(self) -> list[dict[str, Any]]: ...

    def scan_text(self, needles: Sequence[str]) -> list[tuple[str, str]]:
        """Leak scan: (table, row id) for every stored text, search entry or action that contains a needle."""
        ...


# ------------------------------------------------------------------ model client ----
@dataclass(frozen=True)
class MemoryRef:
    id: str
    estimated_tokens: int


@dataclass(frozen=True)
class PromptRef:
    id: str
    version: str                 # first 12 characters of the SHA-256 of the template


@dataclass
class Usage:                     # None means the provider did not report it. Never write 0 for unknown.
    prompt: int | None = None
    cached: int | None = None
    completion: int | None = None
    reasoning: int | None = None
    total: int | None = None
    cost_usd: float | None = None


@dataclass
class LLMResult:
    content: str
    tool_calls: list[dict[str, Any]]
    finish_reason: str
    usage: Usage
    latency_ms: int
    model_returned: str


class ModelError(Exception):
    """Base class for every model client error."""


class BudgetExceeded(ModelError):
    """The call would break a limit. Nothing was sent."""


class ModelTimeout(ModelError):
    pass


class ModelHTTPError(ModelError):
    def __init__(self, status: int, body: str):
        super().__init__(f"model gateway returned HTTP {status}")
        self.status, self.body = status, body


class ModelResponseError(ModelError):
    pass


class ModelClient(Protocol):
    def chat(self, messages: list[dict[str, Any]], *, purpose: str, prompt: PromptRef,
             memory_refs: Sequence[MemoryRef] = (), tools: list[dict[str, Any]] | None = None,
             max_tokens: int = 500, temperature: float = 0.0,
             reasoning_effort: str = "none") -> LLMResult: ...


# ------------------------------------------------------------------ logs ----
class Recorder(Protocol):
    """Four stores (round 4): operational log and change log hold no text; the local trace store holds
    full text with secrets masked, each record tagged; Langfuse gets ids only. Never raises."""
    def llm_call(self, record: dict[str, Any], tags: Sequence[str]) -> None: ...
    def tool_call(self, record: dict[str, Any], tags: Sequence[str]) -> None: ...
    def request(self, record: dict[str, Any]) -> None: ...
    def memory_change(self, *, operation: str, item_id: str, source_message_id: str,
                      before: Any = None, after: Any = None, reason: str = "") -> None: ...
    def flush(self) -> None: ...
    def delete_traces(self, ids: Sequence[str], needles: Sequence[str]) -> int: ...
    def scan_traces(self, needles: Sequence[str]) -> list[str]: ...


# ------------------------------------------------------------------ forget filter ----
class Guard(Protocol):
    """The forget filter. Applied to answers, evidence, replies, drafts, tool fields and new writes."""
    def blocks_text(self, text: str) -> bool: ...
    def blocks_claim(self, claim: Claim) -> bool: ...


class AllowAll:
    """Placeholder until the forget module provides the real filter."""
    def blocks_text(self, text: str) -> bool:
        return False

    def blocks_claim(self, claim: Claim) -> bool:
        return False


@dataclass
class Deps:
    store: Store
    llm: ModelClient
    recorder: Recorder
    guard: Guard
