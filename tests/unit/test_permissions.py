"""The permission matrix -- docs/REQUIREMENTS.md §3.

These tests exist because the predecessor had three permission checks in the
whole application (AS-IS §A7.2). The matrix is the replacement, so it is
asserted exhaustively rather than sampled: a capability silently appearing in
a role's set is a privilege escalation that no feature test would notice.
"""

from __future__ import annotations

import pytest

from technowb.core.permissions import (
    Capability,
    NotPermittedError,
    Role,
    can,
    capabilities_of,
    require,
    requires_supervisor_approval,
)


def test_every_role_is_in_the_matrix() -> None:
    """A role with no entry would raise KeyError at the point of action."""
    for role in Role:
        assert isinstance(capabilities_of(role), frozenset)


def test_every_capability_is_granted_to_someone() -> None:
    """A capability no role holds is dead code pretending to be policy."""
    granted = set[Capability]()
    for role in Role:
        granted |= capabilities_of(role)
    assert granted == set(Capability)


def test_admin_holds_every_capability() -> None:
    """§3.1: the Admin is the site owner; nothing is withheld from them."""
    assert capabilities_of(Role.ADMIN) == frozenset(Capability)


def test_role_hierarchy_is_strict_for_the_operator_line() -> None:
    """Operator ⊂ Supervisor ⊂ Admin, each strictly."""
    operator = capabilities_of(Role.OPERATOR)
    supervisor = capabilities_of(Role.SUPERVISOR)
    admin = capabilities_of(Role.ADMIN)
    assert operator < supervisor < admin


# The matrix transcribed a second time, independently of the implementation.
# If these two ever disagree, one of them is wrong and the test says which
# capability -- which a comparison against the module's own constants could
# never do, because it would be comparing the matrix with itself.
_EXPECTED = {
    Role.VIEWER: {
        "VIEW_REPORTS",
        "EXPORT_REPORTS",
        "VIEW_AUDIT",
    },
    Role.OPERATOR: {
        "WEIGH",
        "PRINT_TICKET",
        "REPRINT_TICKET",
        "VIEW_REPORTS",
        "EXPORT_REPORTS",
        "RECORD_PAYMENT",
    },
    Role.SUPERVISOR: {
        "WEIGH",
        "PRINT_TICKET",
        "REPRINT_TICKET",
        "VIEW_REPORTS",
        "EXPORT_REPORTS",
        "RECORD_PAYMENT",
        "EDIT_MASTERS",
        "SET_STORED_TARE",
        "CHANGE_RATE",
        "MANUAL_WEIGHT_OVERRIDE",
        "CANCEL_TICKET",
        "VOID_PENDING_TICKET",
        "OVERRIDE_CREDIT_LIMIT",
        "VIEW_AUDIT",
    },
    Role.ADMIN: {
        "WEIGH",
        "PRINT_TICKET",
        "REPRINT_TICKET",
        "VIEW_REPORTS",
        "EXPORT_REPORTS",
        "RECORD_PAYMENT",
        "EDIT_MASTERS",
        "SET_STORED_TARE",
        "CHANGE_RATE",
        "MANUAL_WEIGHT_OVERRIDE",
        "CANCEL_TICKET",
        "VOID_PENDING_TICKET",
        "OVERRIDE_CREDIT_LIMIT",
        "VIEW_AUDIT",
        "MANAGE_USERS",
        "CHANGE_SETTINGS",
        "MANAGE_LICENCE",
        "RESET_DATA",
    },
}


@pytest.mark.parametrize("role", list(Role))
def test_matrix_matches_the_specification(role: Role) -> None:
    actual = {capability.value for capability in capabilities_of(role)}
    assert actual == _EXPECTED[role]


def test_viewer_cannot_weigh() -> None:
    """§3.1. A Viewer is the accountant, not a junior Operator.

    Called out separately because "read-only user" is routinely implemented
    as "Operator minus a few things", which would leave weighing enabled and
    let the office produce tickets nobody in the cabin saw.
    """
    assert not can(Role.VIEWER, Capability.WEIGH)
    assert not can(Role.VIEWER, Capability.PRINT_TICKET)
    assert not can(Role.VIEWER, Capability.REPRINT_TICKET)
    assert not can(Role.VIEWER, Capability.RECORD_PAYMENT)


def test_operator_cannot_reach_the_dangerous_capabilities() -> None:
    """The predecessor's shared CUSTOMER login could do all of these."""
    for capability in (
        Capability.RESET_DATA,
        Capability.CHANGE_SETTINGS,
        Capability.MANAGE_USERS,
        Capability.MANAGE_LICENCE,
        Capability.EDIT_MASTERS,
    ):
        assert not can(Role.OPERATOR, capability)


def test_reset_data_is_admin_only() -> None:
    """D-register: partial reset deleted bills from a menu anyone could reach."""
    holders = [role for role in Role if can(role, Capability.RESET_DATA)]
    assert holders == [Role.ADMIN]


def test_require_passes_silently_when_permitted() -> None:
    assert require(Role.OPERATOR, Capability.WEIGH) is None


def test_require_raises_when_denied() -> None:
    with pytest.raises(NotPermittedError) as excinfo:
        require(Role.VIEWER, Capability.WEIGH)
    message = str(excinfo.value)
    assert "VIEWER" in message
    assert "WEIGH" in message


def test_denial_is_catchable_as_the_builtin() -> None:
    """Callers that only care that access was refused need not import us."""
    with pytest.raises(PermissionError):
        require(Role.VIEWER, Capability.WEIGH)


def test_operator_denial_names_the_approval_route() -> None:
    """FR-303: the error tells the operator what to do, not just 'no'.

    A refusal with no remedy in a cabin with a queue of trucks is how an
    operator ends up with the Supervisor's password on a sticky note.
    """
    with pytest.raises(NotPermittedError) as excinfo:
        require(Role.OPERATOR, Capability.CANCEL_TICKET)
    assert "Supervisor" in str(excinfo.value)
    assert "FR-303" in str(excinfo.value)


def test_viewer_denial_does_not_promise_approval() -> None:
    """A Viewer cannot have weighing approved in place; it is not approvable."""
    with pytest.raises(NotPermittedError) as excinfo:
        require(Role.VIEWER, Capability.WEIGH)
    assert "Supervisor" not in str(excinfo.value)


@pytest.mark.parametrize(
    "capability",
    [
        Capability.MANUAL_WEIGHT_OVERRIDE,
        Capability.CANCEL_TICKET,
        Capability.VOID_PENDING_TICKET,
        Capability.OVERRIDE_CREDIT_LIMIT,
        Capability.CHANGE_RATE,
        Capability.SET_STORED_TARE,
    ],
)
def test_approvable_capabilities_are_held_by_a_supervisor(capability: Capability) -> None:
    """An Operator cannot be granted in place what no Supervisor may do."""
    assert requires_supervisor_approval(capability)
    assert can(Role.SUPERVISOR, capability)


@pytest.mark.parametrize(
    "capability",
    [
        Capability.RESET_DATA,
        Capability.MANAGE_USERS,
        Capability.CHANGE_SETTINGS,
        Capability.MANAGE_LICENCE,
    ],
)
def test_admin_only_capabilities_are_never_approvable(capability: Capability) -> None:
    """A Supervisor standing over the keyboard must not unlock a factory reset."""
    assert not requires_supervisor_approval(capability)


def test_capability_values_match_their_names() -> None:
    """The stored audit string is the member name; a typo would corrupt history."""
    for capability in Capability:
        assert capability.value == capability.name
    for role in Role:
        assert role.value == role.name
