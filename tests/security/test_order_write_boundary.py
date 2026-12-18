"""Security constitution §1 — no order reaches IBKR except through the seven functions in
`GATED_OWNERS` below, and no toolkit or MCP handler references them or their endpoints.

The gates (Touch ID, then a confirmation dialog) live inside `place_order`,
`modify_order`, `cancel_order`, `reply_order`, `place_bracket_and_confirm` and
`attach_order_and_confirm` (+ `_resolve_one_reply` for the chained replies). That is the right place — innermost call
site — but until 2026-09-13 it was
enforced by docstrings and grep: `client._post("/iserver/account/…/orders", …)` from a new
tool handler would have been lint-clean, fully typed and gate-free
(docs/audits/security-architecture-audit-2026-09-13.md, B1). These tests read the source.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import subprocess
from typing import Any

import pytest

from .structural import (
    PACKAGE_DIR,
    attribute_names_referenced,
    call_lines,
    callee_name,
    function_named,
    functions_calling,
    functions_using_url_templates,
    methods_reaching_the_network,
    names_referenced,
    package_sources,
)

pytestmark = pytest.mark.security

CLIENT = (PACKAGE_DIR / "client.py").read_text()
MODEL_LAYER = {name: (PACKAGE_DIR / name).read_text() for name in ("claude_tools.py", "mcp_server.py")}

# The `{}`-templated forms of the three order-WRITE endpoints. Read endpoints differ in
# shape: `/iserver/account/orders` (no account segment) and `/iserver/account/order/status/`.
ORDER_WRITE_PATTERNS = (
    r"/iserver/account/\{\}/orders$",  # POST place
    r"/iserver/account/\{\}/order/\{\}$",  # POST modify, DELETE cancel
    r"/iserver/reply/\{\}$",  # POST reply
)
GATED_OWNERS = {
    "place_order",
    "modify_order",
    "cancel_order",
    "reply_order",
    "_resolve_one_reply",
    # A bracket is one POST of an ARRAY of tickets, so it builds the place endpoint itself
    # rather than calling `place_order` — the single-order path is live-proven and must not
    # gain a branch (claudia_ui gap #36). It therefore owns the URL and must gate it.
    "place_bracket_and_confirm",
    # One child attached to an order already working: the same array endpoint, a one-element
    # array, its own Touch ID scoped to the ticket and the parent id (2026-10-17).
    "attach_order_and_confirm",
}
GATE_CALLS = (
    "require_touch_id",
    # Gate 1 for a chained write: it runs `require_touch_id` and returns the authorization
    # that write's replies ride on, so a method calling it has fingerprinted the human.
    "_authorize_order_write",
    "confirm_order_dialog",
    "confirm_modify_dialog",
    "confirm_cancel_dialog",
    "confirm_reply_dialog",
    "confirm_bracket_dialog",
)
NETWORK_CALLS = ("_post", "_get", "_put", "with_retry")
ORDER_WRITE_NAMES = {
    "place_order",
    "modify_order",
    "cancel_order",
    "reply_order",
    "place_order_and_confirm",
    "modify_order_and_confirm",
    "place_bracket_and_confirm",
    "attach_order_and_confirm",
    "_resolve_one_reply",
    "_authorize_order_write",
    "OrderWriteAuthorization",
    "_post",
    "_put",
    "_session",
}


def test_order_write_endpoints_are_built_only_inside_the_gated_methods():
    owners = functions_using_url_templates(CLIENT, ORDER_WRITE_PATTERNS)
    assert set(owners) == GATED_OWNERS, owners


def test_every_gated_method_runs_a_gate_before_its_first_network_call():
    for name in GATED_OWNERS:
        fn = function_named(CLIENT, name)
        gates = call_lines(fn, GATE_CALLS)
        network = call_lines(fn, NETWORK_CALLS)
        assert gates, f"{name} calls no gate"
        assert network, f"{name} makes no network call"
        assert min(gates) < min(network), f"{name}: network call at line {min(network)} precedes a gate"


def test_the_model_layer_never_references_an_order_write():
    """`claude_tools.py` and `mcp_server.py` are what the model can drive. Neither may name
    an order-write method, the raw `_post`/`_session` primitives, or the authorization
    value — whether to call it, mock it, or mint it."""
    for filename, source in MODEL_LAYER.items():
        hits = (attribute_names_referenced(source) | names_referenced(source)) & ORDER_WRITE_NAMES
        assert not hits, f"{filename} references {sorted(hits)}"


def test_order_write_authorizations_are_minted_in_exactly_one_place():
    """An `OrderWriteAuthorization` lets a chained reply skip a second fingerprint. Only
    `client._authorize_order_write` — which has just run Touch ID — may construct one."""
    owners: dict[str, set[str]] = {}
    for path, source in package_sources():
        found = functions_calling(source, "OrderWriteAuthorization")
        if found:
            owners[path.name] = found
    assert owners == {"client.py": {"_authorize_order_write"}}, owners


def test_every_gated_write_records_an_audit_entry():
    """MCP security checklist 8.1 (2026-11-09): each gated write carries `@_audited_write("<its own
    name>")`, so every order write — sent, denied at Gate 1, declined or timed out at Gate 2,
    refused by the package itself, rejected by IBKR — leaves one redacted record. The decorator is on
    the gated method itself, beside the gates, for the same reason the gates are: a wrapper one
    level up can be bypassed by calling what it wraps."""
    for name in GATED_OWNERS:
        fn = function_named(CLIENT, name)
        audited = [d for d in fn.decorator_list if isinstance(d, ast.Call) and callee_name(d) == "_audited_write"]
        assert audited, f"{name} is not decorated with _audited_write"
        assert audited[0].args and ast.literal_eval(audited[0].args[0]) == name, (
            f"{name}'s audit label is not its own name"
        )


# ── An order-write request is sent once ────────────────────────────────────────

# Feedback A8 from the ClaudIA side; the operator, 2026-11-28: "yes agree to the fix, it is safer
# as well". `with_retry` sends a request again on a 429 and on a 503 with no text of IBKR's. An
# empty 503 does not say whether IBKR took the order, so after one Touch ID and one dialog the
# second request could be a second order nobody authorised. Every request primitive a gated
# method calls is an order-write request — it may build an order-write URL nowhere else (the
# first test of this file) — and each passes `max_retries=0`. `_get` is left out: a GET writes
# nothing. Every other primitive is in, so one the client grows later is held here unasked.
_WRITE_PRIMITIVES = tuple(name for name in NETWORK_CALLS if name != "_get")

# The one exemption, keyed by its owner and the body it sends, unparsed.
SENT_AGAIN_EXEMPT = {
    ("_resolve_one_reply", "{'confirmed': False}"): (
        "The chain's decline. A no can place, change or cancel nothing, and sent once, a declined "
        "question that meets an empty 503 stays unanswered at IBKR with nobody left to answer it: "
        "the chain raises next. `reply_order` is sent once whatever its flag says: its caller holds "
        "the reply id and can answer again. Held by "
        "tests/test_client.py::test_the_chains_decline_answered_an_empty_503_is_still_sent_again."
    ),
}


def _order_write_requests(source: str, owners: set[str]) -> list[tuple[str, int, str, bool]]:
    """(owner, line, body sent, sent once) for each request-primitive call in each owner.

    Sent once means `max_retries=0` written as a literal int: `False == 0` in Python, and a
    bool there is not what the line means to say.
    """
    found = []
    for name in sorted(owners):
        for node in ast.walk(function_named(source, name)):
            if not (isinstance(node, ast.Call) and callee_name(node) in _WRITE_PRIMITIVES):
                continue
            body = ast.unparse(node.args[1]) if len(node.args) > 1 else ""
            once = any(
                kw.arg == "max_retries"
                and isinstance(kw.value, ast.Constant)
                and type(kw.value.value) is int
                and kw.value.value == 0
                for kw in node.keywords
            )
            found.append((name, node.lineno, body, once))
    return found


def test_every_order_write_request_is_sent_once():
    """Seven requests pass `max_retries=0`; the decline, named above, keeps its retries.

    Its limit, stated rather than implied: it reads the calls written in each gated method's own
    body. A request moved into a helper the method calls is not seen. A method left with no
    request of its own fails the `seen` check; one that keeps another request does not, which is
    the review's point of 2026-11-28 and not made transitive here.
    """
    found = _order_write_requests(CLIENT, GATED_OWNERS)
    seen = {owner for owner, *_ in found}
    assert seen == GATED_OWNERS, f"no request seen in {sorted(GATED_OWNERS - seen)}: the guard is blind there"
    exempt = {(owner, body) for owner, _line, body, _once in found} & set(SENT_AGAIN_EXEMPT)
    assert exempt == set(SENT_AGAIN_EXEMPT), "an exemption outlives its call site"
    again = [
        f"{owner}:{line}" for owner, line, body, once in found if not once and (owner, body) not in SENT_AGAIN_EXEMPT
    ]
    assert again == [], f"order-write requests that may be sent again after one Touch ID: {again}"


def test_the_sent_once_probe_sees_a_request_that_may_be_sent_again():
    """The control: without it, the test above could pass because the probe sees nothing."""
    snippet = (
        "class C:\n"
        "    def no_keyword(self, account_id, body):\n"
        '        return self._post(f"/iserver/account/{account_id}/orders", body)\n'
        "    def through_with_retry(self, url):\n"
        "        return with_retry(lambda: self._session.delete(url), path=url)\n"
        "    def three(self, reply_id):\n"
        '        return self._post(f"/iserver/reply/{reply_id}", {"confirmed": True}, max_retries=3)\n'
        "    def false_is_not_zero(self, reply_id):\n"
        '        return self._post(f"/iserver/reply/{reply_id}", {"confirmed": True}, max_retries=False)\n'
        "    def once(self, account_id, body):\n"
        '        return self._post(f"/iserver/account/{account_id}/orders", body, max_retries=0)\n'
    )
    owners = {"no_keyword", "through_with_retry", "three", "false_is_not_zero", "once"}
    found = {owner: once for owner, _line, _body, once in _order_write_requests(snippet, owners)}
    assert found == {
        "no_keyword": False,
        "through_with_retry": False,
        "three": False,
        "false_is_not_zero": False,
        "once": True,
    }


# ── Guards on the guards ───────────────────────────────────────────────────────


def test_the_endpoint_probe_sees_a_new_call_site():
    sneaky = (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        return self._post(f"/iserver/account/{account_id}/orders", body)\n'
        "    def also_sneaky(self, reply_id):\n"
        '        url = f"{self._base}/iserver/reply/{reply_id}"\n'
        "        return url\n"
    )
    assert set(functions_using_url_templates(sneaky, ORDER_WRITE_PATTERNS)) == {"sneaky", "also_sneaky"}


# Both cases above build the URL with an f-string, which is the form client.py happens to
# use today — so on their own they prove only that the probe fires for the shape already
# there. The property this suite claims is stronger: that an order-write URL built ANYWHERE
# outside the gated set is seen. These are the ordinary Python spellings of the same URL.
# Each was verified missed before the probe was widened on 2026-09-16.
_SNEAKY_SPELLINGS = {
    "concatenation": (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        return self._post("/iserver/account/" + account_id + "/orders", body)\n'
    ),
    "percent-format": (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        return self._post("/iserver/account/%s/orders" % account_id, body)\n'
    ),
    "str.format": (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        return self._post("/iserver/account/{}/orders".format(account_id), body)\n'
    ),
    "str.join": (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        return self._post("/".join(["/iserver/account", account_id, "orders"]), body)\n'
    ),
    "module-level constant": (
        '_PLACE = "/iserver/account/{}/orders"\n'
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        "        return self._post(_PLACE.format(account_id), body)\n"
    ),
    "built over two statements": (
        "class C:\n"
        "    def sneaky(self, account_id, body):\n"
        '        path = "/iserver/account/" + account_id\n'
        '        return self._post(path + "/orders", body)\n'
    ),
}


@pytest.mark.parametrize("spelling", sorted(_SNEAKY_SPELLINGS))
def test_the_endpoint_probe_sees_a_call_site_however_the_url_is_spelled(spelling):
    """A gate-free order write must be visible whatever string idiom builds its URL.

    Until 2026-09-16 the probe reconstructed only `ast.Constant` and `ast.JoinedStr`, in
    function bodies. Every spelling below was therefore invisible, and a new order-write
    call site written in any of them would have passed `pytest -m security` silently —
    which is the single thing this test exists to prevent. The f-string cases above passed
    throughout, so the suite looked green and specific while covering one member of a class.

    The limitation was recorded nowhere: `docs/security-architecture.md` § 5 states the
    property as "endpoint templates only in the gated set", unqualified.
    """
    seen = functions_using_url_templates(_SNEAKY_SPELLINGS[spelling], ORDER_WRITE_PATTERNS)
    assert "sneaky" in seen, f"a {spelling} order-write URL is invisible to the probe"


def test_the_reference_probe_sees_an_order_write_in_a_handler():
    snippet = "def _auto_cancel(self, inputs):\n    return self._client.cancel_order(inputs['a'], inputs['o'])\n"
    assert attribute_names_referenced(snippet) & ORDER_WRITE_NAMES == {"cancel_order"}


@pytest.mark.parametrize("primitive", ["_get", "_post", "_put"])
def test_the_ordering_probe_sees_a_network_call_before_a_gate(primitive):
    """Parameterised over every HTTP primitive the client has.

    `_put` was added 2026-09-16 for the two FYI write endpoints. A primitive the probe does
    not know about is a way to reach the network before a gate that this file would not
    see — which is the whole point of the file.
    """
    snippet = f'def bad(self):\n    self.{primitive}("/x")\n    require_touch_id("later")\n'
    fn = function_named(snippet, "bad")
    assert min(call_lines(fn, NETWORK_CALLS)) < min(call_lines(fn, GATE_CALLS))


def test_the_ordering_probe_knows_every_http_primitive_the_client_has():
    """The list above is hand-written; this fails if `client.py` grows another primitive."""
    primitives = set(re.findall(r"^    def (_[a-z]+)\(self, path", CLIENT, re.M))
    assert primitives, "no HTTP primitives matched — the check would be vacuous"

    assert primitives <= set(NETWORK_CALLS), (
        f"HTTP primitives the ordering probe cannot see: {sorted(primitives - set(NETWORK_CALLS))}"
    )


# ── The body the dialog showed is the body that is sent ────────────────────────


@pytest.mark.parametrize("method", ["place_order", "modify_order"])
def test_a_body_mutated_after_the_dialog_is_not_the_body_sent(client, method):
    """Gate 2 renders the caller's dict; the request body was then built from that same
    dict *after* the dialog returned. A caller mutating it in that window — a concurrent
    proposal update, a bug — would send what the human never saw. The 2026-07-11 audit
    noted it and dropped it as unreachable; the fix is one copy (audit 2026-09-13, B9)."""
    from unittest.mock import patch

    order = {"conid": 1, "side": "BUY", "quantity": 1, "orderType": "MKT", "tif": "DAY"}
    shown = {}

    def dialog(*args, **kwargs):
        shown.update(args[1] if method == "modify_order" else args[0])
        order["quantity"] = 999  # the CALLER's dict changes while the human is looking

    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_order_dialog", side_effect=dialog),
        patch("ibkr_core_mcp.client.confirm_modify_dialog", side_effect=dialog),
        patch.object(client, "_post", return_value={}) as post,
    ):
        if method == "place_order":
            client.place_order("U1234567", order)
            sent = post.call_args.args[1]["orders"][0]
        else:
            client.modify_order("U1234567", "123", order)
            sent = post.call_args.args[1]
    assert shown["quantity"] == 1
    assert sent["quantity"] == 1, "the body sent is not the body the dialog showed"


def test_a_bracket_mutated_after_the_dialog_is_not_the_bracket_sent(client):
    """The same property for the bracket, which the parametrized test above cannot express:
    its body is an ARRAY, and the mutation can land on the child rather than the parent.

    `place_bracket_and_confirm` copies both at entry AND builds the ticket array before the
    dialog opens, so the request body is frozen before the human looks at it.
    """
    from unittest.mock import patch

    parent = {"conid": 1, "cOID": "C-1", "side": "SELL", "quantity": 1, "orderType": "MKT"}
    child = {"conid": 1, "parentId": "C-1", "side": "BUY", "quantity": 1, "orderType": "LMT", "price": 2.0}
    shown: dict[str, dict[str, Any]] = {}

    def dialog(shown_parent, shown_children, _account):
        shown["parent"] = dict(shown_parent)
        shown["child"] = dict(shown_children[0])
        # Both of the CALLER's dicts change while the human is looking.
        parent["quantity"] = 999
        child["price"] = 0.01

    with (
        patch("ibkr_core_mcp.client.require_touch_id"),
        patch("ibkr_core_mcp.client.confirm_bracket_dialog", side_effect=dialog),
        patch.object(client, "_post", return_value=[{"order_id": "1"}]) as post,
    ):
        client.place_bracket_and_confirm("U1234567", parent, [child])

    sent_parent, sent_child = post.call_args.args[1]["orders"]
    assert shown["parent"]["quantity"] == 1 and shown["child"]["price"] == 2.0
    assert sent_parent["quantity"] == 1, "the parent sent is not the parent the dialog showed"
    assert sent_child["price"] == 2.0, "the child sent is not the child the dialog showed"


# ── The gate-ordering check, transitively ──────────────────────────────────────


# One call is allowed to precede the gates, and only this one. IBKR documents
# `GET /iserver/accounts` as a prerequisite that "must be called before modifying an order"
# (`client.get_brokerage_accounts` docstring, receive-brokerage-accounts.md), and the
# ordering is deliberate: `tests/test_client.py::test_place_order_initializes_accounts_
# before_touch_id` requires it by name, so that a dead session fails fast instead of after
# two human gates. It is a READ of the operator's own account list, on loopback, and it can
# neither place, modify, cancel nor confirm an order.
PRE_GATE_EXEMPT = {
    "_ensure_accounts_initialized": (
        "IBKR's documented prerequisite for order operations; a GET of the operator's own "
        "account list. Ordering pinned by test_place_order_initializes_accounts_before_touch_id."
    ),
    "get_order_status": (
        "The attach write reads its parent from IBKR BEFORE Gate 1 and refuses one that is not "
        "working, so no fingerprint is spent on an order nothing can be attached to (claudia_ui "
        "gap #36, design 2026-10-17 § 1): a GET of the operator's own order — the read "
        "`cancel_order` makes between its gates for its dialog. Ordering pinned by "
        "test_attach_refuses_a_parent_that_is_not_working_before_any_gate."
    ),
}


def test_no_gated_method_reaches_the_network_indirectly_before_a_gate():
    """`test_every_gated_method_runs_a_gate_before_its_first_network_call` asks whether a
    gated method calls `_get`/`_post`/`_put` ITSELF. The property four documents stated was
    broader — "both gates ... before any network call reaches IBKR" — and one call deeper
    was invisible: every gated method opens with `_ensure_accounts_initialized()`, which
    issues `GET /iserver/accounts` on a fresh session, before Gate 1 (SEC-02).

    Driven 2026-09-16 with Gate 1 denying: 1 request on a fresh session, 0 once the flag is
    already set. The second arm is what proves the first is real rather than a harness
    artefact — and the documents have been corrected to the property that is both true and
    the one that matters: no ORDER-WRITE request precedes the gates.
    """
    reaching = methods_reaching_the_network(CLIENT, NETWORK_CALLS) - set(PRE_GATE_EXEMPT)
    offenders = {}
    for name in GATED_OWNERS:
        fn = function_named(CLIENT, name)
        gates = call_lines(fn, GATE_CALLS)
        early = [ln for ln in call_lines(fn, reaching - {name}) if ln < min(gates)]
        if early:
            offenders[name] = early
    assert offenders == {}, f"network reached before a gate, indirectly: {offenders}"


def test_the_transitive_probe_sees_the_exempted_call():
    """The control. Without the exemption the probe must report every gated method that
    opens with `_ensure_accounts_initialized()` — otherwise
    `test_no_gated_method_reaches_the_network_indirectly_before_a_gate` passes because the
    probe is blind, not because the property holds.

    Five of them since 2026-09-21: `place_bracket_and_confirm` opens the same way, because a
    bracket needs the account list resolved exactly as a single order does; six since
    2026-10-17, `attach_order_and_confirm` likewise. `_resolve_one_reply`
    is absent because it does not make that call — it runs inside a chain whose opening write
    already did."""
    reaching = methods_reaching_the_network(CLIENT, NETWORK_CALLS)
    assert "_ensure_accounts_initialized" in reaching

    seen = set()
    for name in GATED_OWNERS:
        fn = function_named(CLIENT, name)
        gates = call_lines(fn, GATE_CALLS)
        if [ln for ln in call_lines(fn, reaching - {name}) if ln < min(gates)]:
            seen.add(name)
    assert seen == {
        "place_order",
        "modify_order",
        "cancel_order",
        "reply_order",
        "place_bracket_and_confirm",
        "attach_order_and_confirm",
    }, seen


def test_the_transitive_probe_ignores_a_helper_that_touches_nothing():
    """The counter-case: a probe that called everything network-reaching would make the
    exemption list meaningless. Pure validators must not be flagged."""
    reaching = methods_reaching_the_network(CLIENT, NETWORK_CALLS)
    for pure in ("_validate_conid", "_validate_account_id", "_order_label", "_require_numeric"):
        assert pure not in reaching, f"{pure} does not touch the network"


def test_no_pre_gate_exemption_outlives_its_call_site():
    """An exemption nothing exercises is a hole left open for a reason that has expired."""
    for name in PRE_GATE_EXEMPT:
        used = any(call_lines(function_named(CLIENT, owner), (name,)) for owner in GATED_OWNERS)
        assert used, f"{name} is exempted but no gated method calls it"


# Every PUBLIC gated write, each driven with a denied Gate 1. Held in a named constant so
# `test_the_denied_gate_case_list_covers_every_public_gated_write` can assert it is complete:
# a write added without a case here would be silently exempt from the behavioural half of
# SEC-02, which is the failure this whole file exists to prevent one level up.


def _attach_to_a_working_parent(c: Any) -> None:
    """The attach write reads its parent from IBKR before any gate and refuses one that is
    not working, so a denied Gate 1 is reachable only through a working parent: that read
    is answered here, and the write — the thing under test — is what the denied gate stops."""
    from unittest.mock import patch

    working = {
        "order_status": "Submitted",
        "side": "B",
        "total_size": "1",
        "conid": 265598,
        "order_type": "LIMIT",
        "limit_price": "150.0",
        "tif": "DAY",
        "symbol": "AAPL",
    }
    with patch.object(c, "get_order_status", return_value=working):
        c.attach_order_and_confirm("U1234567", "123", {"orderType": "LMT", "price": 170.0})


_DENIED_GATE_CASES = [
    ("place_order", lambda c: c.place_order("U1234567", {"conid": 265598, "side": "BUY", "quantity": 1})),
    ("modify_order", lambda c: c.modify_order("U1234567", "123", {"conid": 265598, "quantity": 1})),
    ("cancel_order", lambda c: c.cancel_order("U1234567", "123")),
    ("reply_order", lambda c: c.reply_order("11111111-1111-4111-8111-111111111111")),
    (
        "place_bracket_and_confirm",
        lambda c: c.place_bracket_and_confirm(
            "U1234567",
            {"conid": 265598, "cOID": "C-1", "side": "BUY", "quantity": 1},
            [{"conid": 265598, "parentId": "C-1", "side": "SELL", "quantity": 1}],
        ),
    ),
    ("attach_order_and_confirm", _attach_to_a_working_parent),
]


def test_the_denied_gate_case_list_covers_every_public_gated_write():
    """The list above is written by hand; `GATED_OWNERS` is what the source is checked
    against. A write present in one and absent from the other is exempt from this control
    without anything saying so — the same hand-written-list gap that let a fifth Gate 2
    dialog escape its own class-level checks (2026-09-21)."""
    covered = {name for name, _ in _DENIED_GATE_CASES}
    public = {name for name in GATED_OWNERS if not name.startswith("_")}
    assert covered == public, f"never driven against a denied Gate 1: {sorted(public - covered)}"


@pytest.mark.parametrize(("name", "call"), _DENIED_GATE_CASES)
def test_a_denied_gate_1_sends_no_order_write_however_fresh_the_session(client, name, call):
    """The behavioural half of SEC-02, and the property the documents now state.

    On a FRESH session one request precedes the gates — `GET /iserver/accounts`, IBKR's
    documented prerequisite. Zero order writes do, whether the session is fresh or not.
    Both arms are asserted: without the pre-initialised case the test cannot distinguish
    "no order write escaped" from "nothing was attempted at all".
    """
    from unittest.mock import MagicMock, patch

    from ibkr_core_mcp.exceptions import HumanAuthError

    for fresh in (False, True):
        client._accounts_initialized = not fresh
        seen: list[tuple[str, str]] = []

        def record(method, url, *args, _seen=seen, **kwargs):
            _seen.append((method, url))
            response = MagicMock()
            response.status_code = 200
            response.json.return_value = {"accounts": ["U1234567"]}
            return response

        with (
            patch.object(client._session, "request", side_effect=record),
            patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
            patch("ibkr_core_mcp.client.confirm_order_dialog"),
            patch("ibkr_core_mcp.client.confirm_modify_dialog"),
            patch("ibkr_core_mcp.client.confirm_cancel_dialog"),
            patch("ibkr_core_mcp.client.confirm_reply_dialog"),
            patch("ibkr_core_mcp.client.confirm_bracket_dialog"),
            pytest.raises(HumanAuthError),
        ):
            call(client)

        writes = [u for m, u in seen if m in {"POST", "DELETE"}]
        assert writes == [], f"{name}: order write escaped a denied gate: {writes}"

        reads = [u for m, u in seen if m == "GET"]
        expected = 1 if fresh else 0
        assert len(reads) == expected, f"{name}: fresh={fresh} expected {expected} GET, got {reads}"
        if fresh:
            assert reads[0].endswith("/iserver/accounts")


# `GATED_OWNERS` is the methods that build an order-write URL, and until 2026-12-17 the one
# check that every order write leaves a record was read from it. Two public methods ask for
# Touch ID and are not in it: `place_order_and_confirm` and `modify_order_and_confirm` ask once
# for the whole chain, BEFORE they enter the gated method that carries the record, so a Touch ID
# refused there left no line (review of 2026-12-17, segment S1, finding 1). The list below is
# therefore checked against the public methods of `client.py` that call `require_touch_id` or
# `_authorize_order_write` themselves, not against `GATED_OWNERS`.
# Each case names the action its record carries: the gated method the write belongs to.
_REFUSED_TOUCH_ID_CASES = [
    *((name, name, call) for name, call in _DENIED_GATE_CASES),
    (
        "place_order_and_confirm",
        "place_order",
        lambda c: c.place_order_and_confirm("U1234567", {"conid": 265598, "side": "BUY", "quantity": 1}),
    ),
    (
        "modify_order_and_confirm",
        "modify_order",
        lambda c: c.modify_order_and_confirm("U1234567", "123", {"conid": 265598, "quantity": 1}),
    ),
]


def test_the_refused_touch_id_case_list_covers_every_public_method_that_asks_for_it():
    """Read from the source, so a ninth public method of `client.py` that calls `require_touch_id`
    or `_authorize_order_write` itself fails here until it has a case below. Its limit, stated:
    it reads direct calls by name, in `client.py`. A method that asks through another helper or
    an alias, or from another module, is not seen (the independent review of 2026-12-17)."""
    asking = functions_calling(CLIENT, "require_touch_id") | functions_calling(CLIENT, "_authorize_order_write")
    public = {name for name in asking if not name.startswith("_")}
    covered = {name for name, _action, _call in _REFUSED_TOUCH_ID_CASES}
    assert covered == public, f"never driven against a refused Touch ID: {sorted(public ^ covered)}"


@pytest.mark.parametrize(("name", "action", "call"), _REFUSED_TOUCH_ID_CASES)
def test_a_refused_touch_id_leaves_one_denied_record_on_every_public_way_in(client, tmp_path, name, action, call):
    """`SECURITY.md` § Audit Record: an order write denied at Gate 1 leaves one record, `denied`.
    Driven, not read: `test_every_gated_write_records_an_audit_entry` reads a decorator, and a
    Touch ID asked for outside the decorated method is a refusal it cannot see."""
    from unittest.mock import patch

    from ibkr_core_mcp import audit
    from ibkr_core_mcp.exceptions import HumanAuthError

    path = tmp_path / "audit.jsonl"
    audit.configure(path)
    with (
        patch("ibkr_core_mcp.client.require_touch_id", side_effect=HumanAuthError("denied")),
        pytest.raises(HumanAuthError),
    ):
        call(client)
    lines = path.read_text().splitlines() if path.exists() else []
    writes = [record for record in map(json.loads, lines) if record["kind"] == "order_write"]
    recorded = [(record["action"], record["decision"], record["outcome"]) for record in writes]
    assert recorded == [(action, "denied", "HumanAuthError")], f"{name}: {recorded}"


# ---------------------------------------------------------------------------
# Section headers must not mislabel what follows them (API-13)
# ---------------------------------------------------------------------------

_RULE = re.compile(r"^\s*# -{10,}\s*$")
_READ_ONLY_LABEL = re.compile(r"read[- ]only|\breads\b", re.I)


def _section_headers(source: str) -> list[tuple[int, str]]:
    """Banner comments only — a line between two `# ------` rules.

    Deliberately narrow. An ordinary comment that happens to start with a capital is not a
    section header, and a probe that treats it as one reports noise instead of findings.
    """
    lines = source.splitlines()
    found = []
    for i in range(1, len(lines) - 1):
        if _RULE.match(lines[i - 1]) and _RULE.match(lines[i + 1]) and lines[i].lstrip().startswith("#"):
            found.append((i + 1, lines[i].strip().lstrip("#").strip()))
    return found


def test_no_read_only_section_header_sits_above_a_write():
    """API-13: `# Watchlists (read-only)` sat directly above `place_order`.

    That one banner covered every order write, every alert write, both watchlist writes and
    both notification writes — eleven methods that change state on IBKR's servers, four of
    them behind both human gates. Nothing executed differently; a reader skimming the most
    safety-critical file in the package saw "read-only" above `place_order`, which is the
    kind of wrong that survives precisely because it looks like orientation rather than a
    claim.
    """
    source = (PACKAGE_DIR / "client.py").read_text()
    headers = _section_headers(source)
    assert len(headers) >= 5, f"only {len(headers)} section banners found — the probe has stopped seeing them"

    defined = sorted(
        (node.lineno, node.name)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    )
    writes = ORDER_WRITE_NAMES | {
        "create_alert",
        "delete_alert",
        "activate_alert",
        "create_watchlist",
        "delete_watchlist",
        "mark_notification_read",
        "update_delivery_option",
    }

    offenders: dict[str, list[str]] = {}
    for index, (line, title) in enumerate(headers):
        if not _READ_ONLY_LABEL.search(title):
            continue
        end = headers[index + 1][0] if index + 1 < len(headers) else len(source.splitlines())
        inside = [name for ln, name in defined if line < ln < end and name in writes]
        if inside:
            offenders[title] = inside

    assert not offenders, f"section headers labelled read-only that contain writes: {offenders}"


def test_every_public_gated_write_is_named_in_the_README_and_SECURITY_docs():
    """A gated write missing from the documented list reads as an UNGATED one.

    Found 2026-09-21: `place_bracket_and_confirm` had been in `GATED_OWNERS` and in
    SECURITY.md since it shipped, and was absent from BOTH of README's enumerations — the
    macOS requirement and the security section — each of which lists the write methods Touch
    ID gates. A reader checking whether the bracket path is gated would have concluded it is
    not, which is the opposite of the truth and the more dangerous direction to be wrong in.

    `test_documented_controls.py` guards SECURITY.md's *regex* against the code; nothing
    guarded the *enumeration*, so the omission was invisible. This is the class-level version:
    the list is derived from `GATED_OWNERS`, never written out again.

    Its limit, stated rather than implied: this asserts the name APPEARS, not that the
    sentence around it is true. It catches omission, which is the failure that happened.
    """
    root = pathlib.Path(__file__).resolve().parents[2]
    public = {name for name in GATED_OWNERS if not name.startswith("_")}
    for doc in ("README.md", "SECURITY.md"):
        text = (root / doc).read_text()
        missing = sorted(name for name in public if name not in text)
        assert not missing, f"{doc} never names these gated order writes: {missing}"


# A document that enumerates the gated writes and omits one tells the reader that write is
# UNGATED. That happened on 2026-09-21 with `place_bracket_and_confirm` and README, and the
# guard written in response read exactly two files — so the same omission survived in FIVE
# more documents, including CLAUDE.md's own "Gated endpoints" table and the trust-boundary
# map in docs/security-architecture.md. A control scoped to the instance is not a control
# for the class. This is the class, and the fifth document (`docs/windows-setup.md`, whose
# fingerprint paragraph lists four of the five) was found by this guard rather than by the
# review that prompted it.
#
# "Enumerates" is a measured threshold, not a guess. Against the five PUBLIC members of
# `GATED_OWNERS`, the living documents split cleanly: seven name four or five of them and
# are genuinely listing the gated writes, while the two that mention one or two in passing
# (`docs/test-coverage.md`, `docs/ibkr-api-behaviors-reference.md`) name three and omit
# `place_order` or `modify_order`, which no real enumeration would. Hence four. The sixth
# public member, `attach_order_and_confirm` (2026-10-17), left the seven enumerating documents
# where they were and pushed one more over the threshold by being named in it:
# `docs/consumers.md`, a dated per-release log that never lists the gated set and is excluded
# below for the same reason as CHANGELOG.
#
# The first version of this guard used a threshold of five, calibrated by hand against the
# wrong set — the seven names a reader thinks of, rather than the five `GATED_OWNERS`
# actually holds (`place_order_and_confirm` and `modify_order_and_confirm` are not in it;
# they delegate rather than build the URL). At five nothing was inspected at all and the
# guard passed over an empty set. `test_the_enumeration_guard_actually_INSPECTS_some_documents`
# is what caught that, which is the whole reason it exists.
_ENUMERATION_THRESHOLD = 4

# Two exclusions, both principled rather than convenient.
_NOT_AN_ENUMERATION = {
    # Dated entries describing what was true when written. An entry from 2026-09-16 naming
    # the five writes that existed then is correct, and editing it would falsify the record
    # — the same reason CLAUDE.md gives for leaving cpapi-v1 URLs in audit artifacts.
    "CHANGELOG.md",
    # The same shape, per release, for consumers: each section says what changed in that
    # release and names the writes that changed then. It crossed the threshold on 2026-10-17
    # by naming the sixth write in its own section, not by enumerating the gated set.
    "docs/consumers.md",
}
_NOT_AN_ENUMERATION_DIRS = (
    # Evidence artifacts, committed as run and not maintained.
    "docs/audits/",
)


def _living_markdown_naming_gated_writes(root: pathlib.Path) -> dict[str, list[str]]:
    """Tracked markdown that enumerates the public gated writes → the ones it omits."""
    public = sorted(name for name in GATED_OWNERS if not name.startswith("_"))
    listed = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.split()
    out: dict[str, list[str]] = {}
    for rel in listed:
        if rel in _NOT_AN_ENUMERATION or rel.startswith(_NOT_AN_ENUMERATION_DIRS):
            continue
        text = (root / rel).read_text()
        # Word boundaries: a bare `in` counts `place_order` as present in any document that
        # only ever says `place_order_and_confirm`, which inflates the count of documents
        # that are not enumerating anything.
        present = [name for name in public if re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text)]
        if len(present) >= _ENUMERATION_THRESHOLD:
            out[rel] = [name for name in public if name not in present]
    return out


def test_every_document_that_enumerates_the_gated_writes_enumerates_them_ALL():
    """The class-level version of the README omission."""
    root = pathlib.Path(__file__).resolve().parents[2]
    incomplete = {doc: missing for doc, missing in _living_markdown_naming_gated_writes(root).items() if missing}
    assert not incomplete, (
        "these documents list the Touch-ID-gated order writes but omit one, which reads to a "
        f"reader as 'that method is ungated': {incomplete}"
    )


def test_the_enumeration_guard_actually_INSPECTS_some_documents():
    """The vacuity check. If the threshold, the exclusions or the `git ls-files` call ever
    stop matching anything, the test above passes over an empty set and guards nothing —
    which is how a control spends the attention that would have noticed the gap. The four
    documents named here are the ones the 2026-09-21 omission was found in, plus the two the
    original guard covered."""
    root = pathlib.Path(__file__).resolve().parents[2]
    inspected = set(_living_markdown_naming_gated_writes(root))
    for required in (
        "README.md",
        "SECURITY.md",
        "CLAUDE.md",
        "docs/security-architecture.md",
        "docs/api-reference.md",
        "docs/order-management-examples.md",
        "docs/windows-setup.md",
    ):
        assert required in inspected, f"{required} is no longer inspected by the enumeration guard"
