"""Roles and the permission matrix -- docs/REQUIREMENTS.md §3.

The predecessor had **three** permission checks in the entire application:
the Settings dialog, Factory Reset, and one UI branch. Everything else --
deleting a bill by number, resetting data, manual weight override, reprinting
-- was open to its shared ``CUSTOMER`` login (AS-IS §A7.2). FR-302 requires
every capability to be enforced at the point of action, not merely by hiding
a menu item.

The matrix is declared as data rather than scattered through `if` statements,
so the whole policy can be read, audited and tested in one place. A
capability absent from a role's set is denied; there is no implicit grant.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "Capability",
    "NotPermittedError",
    "Role",
    "can",
    "capabilities_of",
    "require",
    "requires_supervisor_approval",
]


class Role(StrEnum):
    """§3.1. Exactly one role per person -- no per-user customisation."""

    ADMIN = "ADMIN"
    SUPERVISOR = "SUPERVISOR"
    OPERATOR = "OPERATOR"
    VIEWER = "VIEWER"


class Capability(StrEnum):
    """Every action the permission matrix governs -- §3.2."""

    WEIGH = "WEIGH"
    PRINT_TICKET = "PRINT_TICKET"
    REPRINT_TICKET = "REPRINT_TICKET"
    VIEW_REPORTS = "VIEW_REPORTS"
    EXPORT_REPORTS = "EXPORT_REPORTS"
    EDIT_MASTERS = "EDIT_MASTERS"
    SET_STORED_TARE = "SET_STORED_TARE"
    CHANGE_RATE = "CHANGE_RATE"
    MANUAL_WEIGHT_OVERRIDE = "MANUAL_WEIGHT_OVERRIDE"
    CANCEL_TICKET = "CANCEL_TICKET"
    VOID_PENDING_TICKET = "VOID_PENDING_TICKET"
    RECORD_PAYMENT = "RECORD_PAYMENT"
    OVERRIDE_CREDIT_LIMIT = "OVERRIDE_CREDIT_LIMIT"
    VIEW_AUDIT = "VIEW_AUDIT"
    MANAGE_USERS = "MANAGE_USERS"
    CHANGE_SETTINGS = "CHANGE_SETTINGS"
    MANAGE_LICENCE = "MANAGE_LICENCE"
    RESET_DATA = "RESET_DATA"


class NotPermittedError(PermissionError):
    """An action was attempted without the capability for it.

    Subclasses the builtin ``PermissionError`` so a caller that only cares
    that access was denied can catch either.
    """


# §3.2, transcribed. A capability not listed for a role is DENIED -- there is
# no inheritance and no implicit grant, so adding a capability means deciding
# explicitly who gets it rather than having it appear for everyone senior.
_OPERATOR: frozenset[Capability] = frozenset(
    {
        Capability.WEIGH,
        Capability.PRINT_TICKET,
        Capability.REPRINT_TICKET,
        Capability.VIEW_REPORTS,
        Capability.EXPORT_REPORTS,
        Capability.RECORD_PAYMENT,
    }
)

_SUPERVISOR: frozenset[Capability] = _OPERATOR | {
    Capability.EDIT_MASTERS,
    Capability.SET_STORED_TARE,
    Capability.CHANGE_RATE,
    Capability.MANUAL_WEIGHT_OVERRIDE,
    Capability.CANCEL_TICKET,
    Capability.VOID_PENDING_TICKET,
    Capability.OVERRIDE_CREDIT_LIMIT,
    Capability.VIEW_AUDIT,
}

_ADMIN: frozenset[Capability] = _SUPERVISOR | {
    Capability.MANAGE_USERS,
    Capability.CHANGE_SETTINGS,
    Capability.MANAGE_LICENCE,
    Capability.RESET_DATA,
}

# A Viewer is the owner's accountant or office staff: read-only, and
# explicitly NOT a cut-down Operator -- it must not be able to weigh.
_VIEWER: frozenset[Capability] = frozenset(
    {
        Capability.VIEW_REPORTS,
        Capability.EXPORT_REPORTS,
        Capability.VIEW_AUDIT,
    }
)

_MATRIX: dict[Role, frozenset[Capability]] = {
    Role.ADMIN: _ADMIN,
    Role.SUPERVISOR: _SUPERVISOR,
    Role.OPERATOR: _OPERATOR,
    Role.VIEWER: _VIEWER,
}

# Capabilities an Operator may exercise with a Supervisor standing over the
# keyboard -- FR-303. The audit record names BOTH people, so the override is
# attributable rather than anonymous.
_SUPERVISOR_APPROVABLE: frozenset[Capability] = frozenset(
    {
        Capability.MANUAL_WEIGHT_OVERRIDE,
        Capability.CANCEL_TICKET,
        Capability.VOID_PENDING_TICKET,
        Capability.OVERRIDE_CREDIT_LIMIT,
        Capability.CHANGE_RATE,
        Capability.SET_STORED_TARE,
    }
)


def capabilities_of(role: Role) -> frozenset[Capability]:
    """Everything this role may do."""
    return _MATRIX[role]


def can(role: Role, capability: Capability) -> bool:
    """Whether ``role`` may perform ``capability``."""
    return capability in _MATRIX[role]


def require(role: Role, capability: Capability) -> None:
    """Raise unless ``role`` may perform ``capability``.

    FR-302: called at the point of action. Hiding a menu item is presentation,
    not enforcement -- the predecessor's partial-reset menu entry was hidden
    from nobody and could delete bills.
    """
    if can(role, capability):
        return

    if requires_supervisor_approval(capability) and role is Role.OPERATOR:
        raise NotPermittedError(
            f"{capability.value} requires Supervisor authorisation. "
            "Ask a Supervisor to approve it (FR-303)."
        )
    raise NotPermittedError(f"{role.value} is not permitted to {capability.value}")


def requires_supervisor_approval(capability: Capability) -> bool:
    """Whether an Operator can have this approved in place -- FR-303.

    The alternative is logging the Operator out and back in as a Supervisor,
    which in a cabin with a queue of trucks means the Supervisor's credentials
    end up written on the wall.
    """
    return capability in _SUPERVISOR_APPROVABLE
