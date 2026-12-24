"""The database schema -- docs/REQUIREMENTS.md section 16.2.

Conventions enforced throughout, each answering a specific defect:

- **Money is ``Money`` (integer paise), never Float.** FR-1603.
- **Weights are integer kilograms.** BR-414, BR-415; rounded by
  ``core.calculations`` before they reach here.
- **Dates and times are real DateTime columns, never strings.** FR-1604. The
  predecessor stored ``"16-Dec-2026 08:39:35 AM"`` in one text field, which is
  why its reports silently dropped any ticket whose date would not parse
  (defect D8) and why its Time column was permanently blank.
- **File paths are relative**, resolved against the data root. FR-1607; the
  predecessor stored absolute paths, so moving the data folder orphaned every
  historical ticket (defect D10).
- **Masters are deactivated, not deleted**, while a ticket references them.
  FR-901.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from technowb.adapters.db.types import Money
from technowb.core.types import (
    GrossTareIdentity,
    GstTreatment,
    LoadUnload,
    Movement,
    PaymentMode,
    TicketStatus,
    TicketType,
)


class Base(DeclarativeBase):
    """Declarative base for every table."""


# --------------------------------------------------------------------------
# Users and audit
# --------------------------------------------------------------------------


class User(Base):
    """FR-300: named individual accounts.

    Never hard-deleted while audit entries reference them (FR-1400) -- an
    audit trail naming a user who no longer exists is not an audit trail.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    # Argon2id hash (FR-1401). Never a bare SHA-256 digest (defect D14), and
    # never reset silently when it looks malformed (defect D15).
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('ADMIN','SUPERVISOR','OPERATOR','VIEWER')", name="ck_users_role"),
    )


class AuditLog(Base):
    """FR-1209: a first-class, append-only business record.

    Not the diagnostics log. The diagnostics log is rotating and disposable;
    this is retained seven years (FR-1212) and included in backups.

    ``user_name`` and ``user_role`` are denormalised deliberately: the entry
    must still read correctly if the user is later renamed or deactivated.
    The predecessor's log recorded what happened but never who did it.

    Append-only is enforced by database trigger in the migration, not by
    application code -- FR-1209 says it cannot be edited or deleted from
    within the application at any role.
    """

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    user_name: Mapped[str] = mapped_column(String(128), nullable=False)
    user_role: Mapped[str] = mapped_column(String(16), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    # FR-303. A username rather than a foreign key, for the same reason as
    # ``user_name``: the entry must still name the approver after that
    # account is deactivated.
    approved_by: Mapped[str | None] = mapped_column(String(64))


# --------------------------------------------------------------------------
# Master data
# --------------------------------------------------------------------------


class Party(Base):
    """FR-900: a first-class entity, not the predecessor's bare string."""

    __tablename__ = "parties"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    gstin: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(Text)
    contact_person: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(160))
    payment_terms: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PaymentMode.CASH.value
    )
    credit_limit: Mapped[Decimal | None] = mapped_column(Money)
    default_rate_per_tonne: Mapped[Decimal | None] = mapped_column(Money)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        CheckConstraint("payment_terms IN ('CASH','CREDIT')", name="ck_parties_payment_terms"),
        # FR-1009: CREDIT terms are meaningless without a limit.
        CheckConstraint(
            "payment_terms <> 'CREDIT' OR credit_limit IS NOT NULL",
            name="ck_parties_credit_limit_required",
        ),
    )


class Vehicle(Base):
    """FR-903. The stored tare is what makes mode B possible (BR-402)."""

    __tablename__ = "vehicles"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    vehicle_type: Mapped[str | None] = mapped_column(String(32))
    stored_tare_kg: Mapped[int | None] = mapped_column(Integer)
    tare_captured_at: Mapped[datetime | None] = mapped_column(DateTime)
    tare_valid_until: Mapped[Date | None] = mapped_column(Date)
    default_transporter: Mapped[str | None] = mapped_column(String(128))
    default_party_id: Mapped[int | None] = mapped_column(ForeignKey("parties.id"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        # FR-903: a tare without its provenance cannot be judged stale, and
        # FR-905 refuses to offer an expired one. Both dates are required
        # whenever a tare exists.
        CheckConstraint(
            "stored_tare_kg IS NULL OR "
            "(tare_captured_at IS NOT NULL AND tare_valid_until IS NOT NULL)",
            name="ck_vehicles_tare_has_dates",
        ),
        CheckConstraint(
            "stored_tare_kg IS NULL OR stored_tare_kg > 0",
            name="ck_vehicles_tare_positive",
        ),
    )


class Product(Base):
    """FR-908, FR-909.

    ``is_empty_movement`` replaces the predecessor's rule that a product
    literally named ``"EMPTY"`` classified the ticket -- a string comparison
    doing the work of a flag (AS-IS section A8.3).
    """

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    default_rate_per_tonne: Mapped[Decimal | None] = mapped_column(Money)
    gst_rate_percent: Mapped[Decimal | None] = mapped_column(Money)
    is_empty_movement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Material(Base):
    """FR-908."""

    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    default_rate_per_tonne: Mapped[Decimal | None] = mapped_column(Money)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Container(Base):
    """FR-908."""

    __tablename__ = "containers"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Location(Base):
    """Loading and unloading locations, FR-908.

    One table with a ``kind`` discriminator rather than two: the predecessor
    kept two parallel string lists, and a site that loads and unloads at the
    same yard had to type it into both.
    """

    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("code", "kind", name="uq_locations_code_kind"),
        CheckConstraint("kind IN ('LOADING','UNLOADING')", name="ck_locations_kind"),
    )


# --------------------------------------------------------------------------
# Tickets
# --------------------------------------------------------------------------


class Ticket(Base):
    """One weighment -- the central record.

    **One row per physical ticket** (FR-702), updated in place as it moves
    from PENDING to COMPLETED. The predecessor wrote a separate record per
    save, so a completed two-visit weighment produced two rows sharing one
    bill number -- which is why its reprint needed a disambiguation popup.
    """

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)

    # FR-704: uniqueness is a database constraint, not application logic.
    # The predecessor enforced it nowhere and let the operator overtype the
    # field (defect D26).
    ticket_number: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    # FR-708: the predecessor's bare integer, kept searchable so an old slip
    # in a customer's file can still be found.
    legacy_ticket_number: Mapped[str | None] = mapped_column(String(32), index=True)

    ticket_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)

    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), nullable=False)
    party_id: Mapped[int | None] = mapped_column(ForeignKey("parties.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    material_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id"))
    container_id: Mapped[int | None] = mapped_column(ForeignKey("containers.id"))
    load_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    unload_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))

    # The seven fields the predecessor saved, printed and reported on while
    # having no input control for any of them (defect D2).
    movement: Mapped[str | None] = mapped_column(String(16))
    load_unload: Mapped[str | None] = mapped_column(String(16))
    transporter: Mapped[str | None] = mapped_column(String(128))
    driver_name: Mapped[str | None] = mapped_column(String(128))
    driver_licence: Mapped[str | None] = mapped_column(String(48))

    # Weights in whole kilograms, with their capture times as real datetimes.
    first_weight_kg: Mapped[int | None] = mapped_column(Integer)
    first_weight_at: Mapped[datetime | None] = mapped_column(DateTime)
    second_weight_kg: Mapped[int | None] = mapped_column(Integer)
    second_weight_at: Mapped[datetime | None] = mapped_column(DateTime)

    stored_tare_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stored_tare_kg: Mapped[int | None] = mapped_column(Integer)
    stored_tare_captured_at: Mapped[datetime | None] = mapped_column(DateTime)

    net_weight_kg: Mapped[int | None] = mapped_column(Integer)
    gross_tare_identity: Mapped[str | None] = mapped_column(String(20))

    rate_per_tonne: Mapped[Decimal | None] = mapped_column(Money)
    goods_value: Mapped[Decimal | None] = mapped_column(Money)

    weighment_charge: Mapped[Decimal] = mapped_column(Money, nullable=False)
    gst_rate_percent: Mapped[Decimal | None] = mapped_column(Money)
    gst_treatment: Mapped[str | None] = mapped_column(String(16))
    gst_amount: Mapped[Decimal | None] = mapped_column(Money)
    cgst_amount: Mapped[Decimal | None] = mapped_column(Money)
    sgst_amount: Mapped[Decimal | None] = mapped_column(Money)
    igst_amount: Mapped[Decimal | None] = mapped_column(Money)
    total_payable: Mapped[Decimal] = mapped_column(Money, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(16), nullable=False)

    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    # Flags that must be visible on the slip and in reports.
    manual_weight: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    manual_weight_reason: Mapped[str | None] = mapped_column(Text)
    unstable_capture: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    reprint_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancelled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancellation_reason: Mapped[str | None] = mapped_column(Text)
    # FR-1206: a replacement ticket references the one it replaces.
    replaces_ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"))

    remarks: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    photos: Mapped[list[TicketPhoto]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan"
    )

    # The masters behind the foreign keys. Schema-neutral -- the columns and
    # constraints already existed -- but without them a saved ticket cannot
    # be read back as anything but a row of integers, which is what FR-400's
    # "restore the full ticket" and §11's grouped reports both need.
    #
    # `foreign_keys` is given explicitly where a table is referenced twice:
    # two locations and two users. SQLAlchemy cannot guess which column a
    # relationship means, and guesses wrongly at import time rather than
    # failing at the point of use.
    vehicle: Mapped[Vehicle] = relationship(foreign_keys=[vehicle_id], lazy="joined")
    party: Mapped[Party | None] = relationship(foreign_keys=[party_id], lazy="joined")
    product: Mapped[Product | None] = relationship(foreign_keys=[product_id], lazy="joined")
    material: Mapped[Material | None] = relationship(foreign_keys=[material_id], lazy="joined")
    container: Mapped[Container | None] = relationship(foreign_keys=[container_id], lazy="joined")
    load_location: Mapped[Location | None] = relationship(
        foreign_keys=[load_location_id], lazy="joined"
    )
    unload_location: Mapped[Location | None] = relationship(
        foreign_keys=[unload_location_id], lazy="joined"
    )
    operator: Mapped[User] = relationship(foreign_keys=[operator_id], lazy="joined")
    cancelled_by: Mapped[User | None] = relationship(foreign_keys=[cancelled_by_id], lazy="joined")

    __table_args__ = (
        # FR-1602: the indices reports depend on. Without these, NFR-103's
        # 100,000-ticket five-second target is unreachable.
        Index("ix_tickets_created_status", "created_at", "status"),
        Index("ix_tickets_vehicle_status", "vehicle_id", "status"),
        Index("ix_tickets_party_created", "party_id", "created_at"),
        CheckConstraint(
            "ticket_type IN ('TWO_VISIT','STORED_TARE','SINGLE_VISIT','WEIGH_ONLY')",
            name="ck_tickets_type",
        ),
        CheckConstraint(
            "status IN ('DRAFT','PENDING','COMPLETED','CANCELLED','VOIDED')",
            name="ck_tickets_status",
        ),
        CheckConstraint(
            "payment_mode IN ('CASH','CREDIT','UPI','CARD')", name="ck_tickets_payment_mode"
        ),
        # BR-412: net weight is an absolute difference and can never be
        # negative. Zero is rejected by validation rule 6, not here, because
        # a WEIGH_ONLY ticket legitimately has no net at all.
        CheckConstraint(
            "net_weight_kg IS NULL OR net_weight_kg >= 0", name="ck_tickets_net_not_negative"
        ),
        # FR-1201: cancellation requires a reason. Enforced in the database so
        # no code path can cancel silently.
        CheckConstraint(
            "status <> 'CANCELLED' OR "
            "(cancellation_reason IS NOT NULL AND cancelled_at IS NOT NULL "
            "AND cancelled_by_id IS NOT NULL)",
            name="ck_tickets_cancellation_requires_reason",
        ),
        # FR-515: a manually entered weight requires a reason.
        CheckConstraint(
            "manual_weight = 0 OR manual_weight_reason IS NOT NULL",
            name="ck_tickets_manual_weight_requires_reason",
        ),
        # BR-403: the ticket records the tare value and when it was captured,
        # so the slip can state it (and a customer can see their net came
        # from a stored figure rather than two live weighings).
        CheckConstraint(
            "stored_tare_used = 0 OR "
            "(stored_tare_kg IS NOT NULL AND stored_tare_captured_at IS NOT NULL)",
            name="ck_tickets_stored_tare_provenance",
        ),
    )


class TicketPhoto(Base):
    """FR-816: photo paths recorded against the ticket.

    The predecessor stored them nowhere -- the only durable link between a
    ticket and its evidence images was the filename convention and the copies
    embedded in the PDF (AS-IS section A2.2).

    ``file_path`` is RELATIVE to the data root (FR-1607).
    """

    __tablename__ = "ticket_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    camera_no: Mapped[int] = mapped_column(Integer, nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    ticket: Mapped[Ticket] = relationship(back_populates="photos")

    __table_args__ = (
        UniqueConstraint("ticket_id", "camera_no", name="uq_ticket_photos_ticket_camera"),
        CheckConstraint("camera_no >= 1", name="ck_ticket_photos_camera_no"),
        # FR-1607: a leading slash or drive letter means an absolute path
        # slipped through, which is defect D10.
        CheckConstraint(
            "file_path NOT LIKE '/%' AND file_path NOT LIKE '_:%'",
            name="ck_ticket_photos_relative_path",
        ),
    )


# --------------------------------------------------------------------------
# Money ledger
# --------------------------------------------------------------------------


class Payment(Base):
    """FR-1011: a receipt against a party's credit account."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    party_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    received_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # FR-1013: cancelling a credit ticket reverses its ledger effect as a
    # visible entry, never a silent deletion.
    reverses_ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"))
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("mode IN ('CASH','CREDIT','UPI','CARD')", name="ck_payments_mode"),
    )


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


class Setting(Base):
    """FR-1302: missing keys fall back to documented defaults.

    Only keys that have been *changed* are stored, so a partial file cannot
    degrade invisibly the way the predecessor's did (defect D12).

    Secrets are stored DPAPI-encrypted (FR-1301); ``is_secret`` marks which,
    so the diagnostics bundle can redact them (NFR-700).
    """

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class TicketSequence(Base):
    """The allocated sequence per series -- FR-705.

    A row per series key (``TSW:2026``), so each financial year counts from 1
    (FR-700). Allocation must be atomic: a failure to persist the next number
    fails the save, and never falls back to 1 the way the predecessor's did
    (defect D27).
    """

    __tablename__ = "ticket_sequences"

    series_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_allocated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (
        CheckConstraint("last_allocated >= 0", name="ck_ticket_sequences_non_negative"),
    )


class LicenceState(Base):
    """Licence verification state -- section 15.

    Single row. ``hwid_components`` records which fingerprint components
    matched at last verification, so support can tell a disk swap from a
    different machine (FR-1504).
    """

    __tablename__ = "licence_state"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    hwid_components: Mapped[str | None] = mapped_column(Text)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    expiry_warning_shown_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (CheckConstraint("id = 1", name="ck_licence_state_single_row"),)


# Re-exported so callers get the enum values without importing core directly
# from the UI layer.
__all__ = [
    "AuditLog",
    "Base",
    "Container",
    "GrossTareIdentity",
    "GstTreatment",
    "LicenceState",
    "LoadUnload",
    "Location",
    "Material",
    "Movement",
    "Party",
    "Payment",
    "PaymentMode",
    "Product",
    "Setting",
    "Ticket",
    "TicketPhoto",
    "TicketSequence",
    "TicketStatus",
    "TicketType",
    "User",
    "Vehicle",
]
