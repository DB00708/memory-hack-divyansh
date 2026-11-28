"""Call limits and the token estimate (LLD section 4). The estimate is the gateway's own rule."""
from __future__ import annotations

from harness.common import approx_tokens
from harness.proxy import billable_text

from assistant.context import LIMITS, RequestContext
from assistant.contracts import BudgetExceeded

PER_CALL_TOKENS = 8_000
MAX_TIMEOUT_S = 25.0     # model proposal, not approved: LLD section 5
TIME_MARGIN_S = 3.0      # model proposal, not approved: LLD section 5


def estimate_tokens(payload: dict) -> int:
    return approx_tokens(billable_text(payload))


def reserve(ctx: RequestContext, estimate: int) -> float:
    """Check every limit, count the attempt, and return its timeout in seconds.
    Raises BudgetExceeded without counting. A reserved attempt counts even if it fails."""
    max_calls, max_tokens, _ = LIMITS[ctx.endpoint]
    with ctx.lock:
        if estimate > PER_CALL_TOKENS:
            raise BudgetExceeded(f"call needs ~{estimate} input tokens; the cap per call is {PER_CALL_TOKENS}")
        if ctx.calls + 1 > max_calls:
            raise BudgetExceeded(f"{ctx.endpoint} allows {max_calls} model calls")
        if ctx.input_tokens + estimate > max_tokens:
            raise BudgetExceeded(f"{ctx.endpoint} allows {max_tokens} input tokens: "
                                 f"{ctx.input_tokens} used, this call needs ~{estimate}")
        timeout = min(MAX_TIMEOUT_S, ctx.time_left() - TIME_MARGIN_S)
        if timeout <= 0:
            raise BudgetExceeded(f"no time left in this {ctx.endpoint} request")
        ctx.calls += 1
        ctx.input_tokens += estimate
        return timeout


def remaining(ctx: RequestContext) -> tuple[int, int]:
    """(calls left, input tokens left)."""
    max_calls, max_tokens, _ = LIMITS[ctx.endpoint]
    return max_calls - ctx.calls, max_tokens - ctx.input_tokens
