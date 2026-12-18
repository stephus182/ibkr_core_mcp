"""Exception hierarchy for ibkr_core_mcp.

Every error this package *raises for itself* derives from `IBKRCoreError`, so a caller can
catch the whole surface with one `except` and still discriminate on the subclass
when it needs to. The split exists because the recovery differs per class:
`IBKRAuthError` means re-authenticate, `IBKRRateLimitError` means back off,
`HumanAuthError` means a security gate was declined and must not be retried
automatically, and `ConfigError` means the caller's environment is wrong.

**A dependency's exception is a different thing, and this sentence used to cover it by
implication.** It read "Every error raised by this package" until 2026-09-17, while a 200
response carrying a non-JSON body — the HTML page the Client Portal Gateway serves once its
session lapses — left `IBKRClient` as `requests.exceptions.JSONDecodeError`, outside this
hierarchy, with a message naming neither the endpoint nor what arrived (audit finding
API-15). That one is converted at the boundary now: `client._decode` is the single place a
response is decoded, and it raises `IBKRAPIError`. Where this package wraps a dependency
whose failure the caller must act on, wrap it at the boundary and add the subclass here
rather than widening this claim.
"""


class IBKRCoreError(Exception):
    """Base exception for all ibkr_core_mcp errors."""


class IBKRAuthError(IBKRCoreError):
    """Session not authenticated or cookie extraction failed."""


class IBKRRateLimitError(IBKRCoreError):
    """Gateway returned 429 or 503 — after the retries, or at once on a 503 carrying IBKR's own
    sentence (not retried since 2026-10-02) and on a gated order write's own request, which is
    sent once (since 2026-11-28; its message says the outcome is not known); `.status_code` says
    which.

    On a 429 the IP is in IBKR's fifteen-minute penalty box, for every endpoint. The pacer that
    should have prevented it (`rate_limiter.EndpointPacer`) budgets per process while IBKR
    counts per IP, so the first suspect is another process on this machine — a script, a test
    run, the MCP server — talking to the same gateway; the second is this process having been
    warned that a call was over the limit and sent anyway (the pacer never holds a call longer
    than 65 s). **A 503 is not a pacing verdict and means neither**: it is the gateway being
    unavailable, or IBKR's own answer to a request it cannot serve — the order-status endpoint
    documents a 503 for an order it holds no cached information about. `.detail` carries
    IBKR's sentence when the 503 came with one (register F36).
    """

    def __init__(self, message: str, status_code: int = 0, detail: str = "") -> None:
        """Record the message and the HTTP status the gateway answered.

        Args:
            message: Human-readable description of the failure.
            status_code: 429 or 503 from the gateway; 0 when unknown, so callers can branch
                on it without it ever being None — the same contract as `IBKRAPIError`.
            detail: IBKR's own `error` text from the last response's body; "" when the body
                carried none.
        """
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class IBKRAPIError(IBKRCoreError):
    """Non-auth HTTP error from the IBKR gateway."""

    def __init__(self, message: str, status_code: int = 0) -> None:
        """Record the message and the originating HTTP status.

        Args:
            message: Human-readable description of the failure.
            status_code: HTTP status from the gateway; 0 when unknown, so callers
                can branch on the code without it ever being None.
        """
        super().__init__(message)
        self.status_code = status_code


class CacheError(IBKRCoreError):
    """Base cache error."""


class CacheMissError(CacheError):
    """Requested data not in Drive cache."""


class CacheWriteError(CacheError):
    """Failed to write to Drive cache."""


class DriveSignInRequiredError(CacheError):
    """There is no usable Google Drive token, and an operator has to sign in.

    Raised by `gdrive_auth.require_credentials` when the token file is absent, expired with
    nothing to refresh it, or refused on refresh. Until 2026-11-30 the two Drive classes
    answered that by running Google's interactive flow where the call stood, which a model's
    tool call could reach. Nothing does that now: the message names the command to run,
    `python -m ibkr_core_mcp.gdrive_auth`. A `CacheError`, so a caller that already catches
    Drive failures catches this one.
    """


class StoreError(IBKRCoreError):
    """SQLite store error."""


class BacktestError(IBKRCoreError):
    """Base backtest error."""


class BacktestSyntaxError(BacktestError):
    """Strategy code has a syntax error."""


class BacktestRuntimeError(BacktestError):
    """Strategy code raised an exception at runtime."""


class ConfigError(IBKRCoreError):
    """Missing or invalid configuration."""


class HumanAuthError(IBKRCoreError):
    """Raised when Touch ID is denied, times out, unavailable, or the user cancels the confirmation dialog."""


class ConfirmationTimeoutError(HumanAuthError):
    """The Gate 2 dialog dismissed itself with no decision: nothing was sent, the order is as it was.

    A subclass, so every `except HumanAuthError` keeps catching it; its own type, so a consumer
    can record a timeout as a timeout. Until 2026-09-29 the dialog's auto-dismiss raised the
    abandon button's "Order cancelled by user", and a consumer told its user an order had been
    cancelled when the timeout had kept it (claudia_ui gap #67, register F21). The message names
    what the timeout leaves — nothing sent to IBKR, the order as it was — never an action.
    """


class ConfirmationDeclinedError(HumanAuthError):
    """The human pressed a Gate 2 dialog's abandon button: nothing was sent.

    A subclass, so every `except HumanAuthError` keeps catching it; its own type, so a consumer
    matches the TYPE and not the wording. Until 2.2.0 the abandon button raised a bare
    `HumanAuthError("Order cancelled by user")` on every dialog — including the cancel dialog's
    `KEEP ORDER`, where the click had kept the order — and claudia_ui recognised a decline by
    finding those words in the message (register F6). The message is each dialog's own sentence
    for what the click leaves in place: not sent, left unchanged, kept, not confirmed.
    """


class ConfirmationFailedError(HumanAuthError):
    """Gate 2 ended without a human decision and not by its own timer: nothing was sent.

    The bracket dialog refused a pair that is not a bracket; no dialog backend was available (not
    macOS, and no tkinter); osascript was not found; or the dialog answered something
    unreadable. On the client's gated writes Touch ID had been passed. A subclass, so every
    `except HumanAuthError` keeps catching it; its own type, so a consumer can tell it from a
    Touch ID failure. Not every dialog that fails to appear raises it: an osascript that exits
    non-zero having shown nothing reads as a decline, and an error starting a process other than
    "not found", or tkinter with no display, leaves as itself (as before 2.2.0). Until 2.2.0 the
    fifteen places in `order_confirm.py` that raise it raised a bare `HumanAuthError`, which is
    Touch ID's (Gate 1's) type: a host read them as Touch ID, and the audit record filed them
    `denied` (claudia_ui's feedback of 2026-11-25, A6). Every message is unchanged; the audit word
    is `error`.
    """


class ReplyNotConfirmedError(HumanAuthError):
    """A question IBKR asked before accepting an order write was not confirmed, and IBKR was
    answered no.

    Raised by the reply chain of `place_order_and_confirm`, `modify_order_and_confirm` and the
    bracket, after the `{"confirmed": false}` POST. Its own type because it is neither Gate 2
    outcome: the write had already been sent when IBKR asked, so "nothing was sent" is not true
    of it. The message says what happened and why — declined at the dialog, nobody answered in
    time, the dialog could not be completed, or Touch ID was not passed for it — and quotes
    IBKR's question; `__cause__` is the dialog's own error, or Touch ID's, for a consumer that
    wants the reason as a type. Until 2.2.0 the first three arrived as
    `HumanAuthError("User declined IBKR order reply")` (register F34). The fourth (feedback A3,
    2026-12-07) is the question's own Touch ID, asked once the chain's 300 s authorization has
    run out: until then a failure there left IBKR's question unanswered and arrived as Touch
    ID's bare `HumanAuthError`.
    """


class OrderValidationError(IBKRCoreError, ValueError):
    """Raised when this package refuses an order write because it would break a safety rule.

    Not a broker rejection and not a human declining: the library itself is refusing to send
    the request. That means H1 — a bracket child may never be larger than the position
    its parent actually created (`IBKRClient.modify_order`) — a `manual_indicator` that is
    not a boolean (`IBKRClient.cancel_order`), and, since 2.2.0, an attach whose parent is not
    the same working order after the gates as before them
    (`IBKRClient.attach_order_and_confirm`, which reads the parent again after its dialog).

    **It inherits from both `IBKRCoreError` and `ValueError` on purpose**, and each parent is
    load-bearing:

    - `IBKRCoreError` is the base `exceptions.py` tells every caller to catch, and a refusal
      that escaped it would surface as an unhandled crash in a host app.
    - `ValueError` is what `IBKRClient._bracket_tickets` already raises for the SAME rule at
      submission time, and what `docs/order-management-examples.md` shows callers catching.
      One rule broken on two paths must not need two `except` clauses.

    The distinct NAME matters as much as the bases. Raising `HumanAuthError` here would have
    been type-correct — it is an `IBKRCoreError`, and `confirm_bracket_dialog` uses it for
    this very rule — but a consuming app classifies failures by exception type name, and
    claudia_ui's would have reported this refusal to the operator as "Touch ID authentication
    failed or was cancelled" (`order_flow._FAILURE_PATTERNS`, read 2026-09-22). The human
    authenticated perfectly well; the library declined the order. A wrong explanation on a
    refused order write sends the operator to debug the wrong thing.
    """


class FlexQueryError(IBKRCoreError):
    """Raised when a Flex Query request fails, times out, or returns unexpected XML."""


class StreamingError(IBKRCoreError):
    """Raised when the IBKR WebSocket connection fails or returns an unexpected message."""


class GatewayError(IBKRCoreError):
    """Raised when the IBKR Client Portal Gateway cannot be started or reached."""


class RestartRefusedError(GatewayError):
    """`GatewayManager.start()` / `restart()` refused to end the session the container holds.

    A restart gives the gateway a fresh Java process and so a clean, unauthenticated session.
    It is refused — before any Docker command — where it would destroy something or help
    nothing: a LIVE session, a login IBKR REFUSED (a restart did not clear one, 2026-10-08), or
    one IBKR is still VALIDATING. `force=True` overrides. `code` is the pre-flight's verdict
    code; `reason` its headline and guidance (register F45, step 2, condition F).
    """

    def __init__(self, reason: str, *, code: int) -> None:
        """Carry the verdict's code and its text."""
        super().__init__(reason)
        self.reason = reason
        self.code = code
