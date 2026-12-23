---
name: add-migration
description: Add or change a database schema element in technowb using Alembic. Use for any new table, column, index or constraint, and whenever a model in adapters/sqlite_repository.py changes. Customer data preservation across upgrades (NFR-502) depends on getting this right every time.
---

# Changing the schema

This product is installed at many customer sites, each running a different version, each holding weighment data that is their legal record. **NFR-502 requires that an upgrade preserves all data, settings and licence.** A schema change without a tested migration is a support incident that destroys a customer's records.

A migration is not optional, and it is not something to improvise during an upgrade.

## Procedure

### 1. Change the model first
Edit the SQLAlchemy model in `adapters/sqlite_repository.py`. Keep the field naming aligned with the entity definitions in `docs/REQUIREMENTS.md` §16.2 — that schema is the agreed contract, not a suggestion.

### 2. Autogenerate, then read what it produced
```bash
.venv/Scripts/python -m alembic revision --autogenerate -m "FR-nnn: add stored tare validity"
```

**Autogenerate is a draft, not an answer.** Open the generated file in `migrations/versions/` and check:

- SQLite cannot `ALTER COLUMN`, drop a column before 3.35, or add a constraint to an existing table. Alembic works around this with a batch operation — confirm it used one:
  ```python
  with op.batch_alter_table("tickets") as batch_op:
      batch_op.add_column(sa.Column("stored_tare_value", sa.Numeric(), nullable=True))
  ```
- A new column on a populated table must be `nullable=True` **or** carry a `server_default`. Otherwise the migration fails on every existing customer install while succeeding on your empty dev database.
- Indexes required by FR-1602 (ticket number, vehicle, party, date, status) are present.
- Money columns are `Numeric`, never `Float` (FR-1603). Weights in kilograms are integers.
- Dates are real date/time types, never strings (FR-1604, defect D8).

### 3. Write the downgrade properly
Autogenerate writes a plausible `downgrade()`. Verify it actually reverses the change. A migration you cannot roll back is a migration you cannot safely ship.

Where a downgrade would genuinely lose data, say so explicitly rather than pretending:
```python
def downgrade() -> None:
    # Irreversible: cancellation reasons cannot be reconstructed.
    raise NotImplementedError("Downgrade would discard FR-1201 cancellation reasons")
```

### 4. Test both directions against realistic data
```bash
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m alembic downgrade -1
.venv/Scripts/python -m alembic upgrade head
```

Run this against a database **with rows in it**, not an empty one. Most migration bugs are invisible on an empty schema — that is precisely how they reach customers.

Add an integration test in `tests/integration/` that seeds representative data, migrates, and asserts the data survived intact.

### 5. Check the installer path
`build_tools/installer.iss` runs pending migrations on upgrade. If your change needs anything beyond `alembic upgrade head` — a data backfill, a file move, a settings key rename — that logic belongs in the migration itself, not in the installer.

## Rules

- **One logical change per migration.** Easier to review, easier to roll back, and the failure is attributable.
- **Never edit a migration that has shipped.** It has already run at customer sites. Write a new one.
- **Never delete a column holding business data** without the owner's explicit decision. Deactivate instead — the pattern `docs/REQUIREMENTS.md` FR-901 already applies to master records.
- **Back up before migrating in production.** FR-1700's scheduled backup does not relieve the installer of taking one immediately before an upgrade.
- Reference the requirement ID in the migration message.

## The first migration

The baseline revision creates the full schema from `docs/REQUIREMENTS.md` §16.2 — `users`, `tickets`, `ticket_photos`, `parties`, `vehicles`, `products`, `materials`, `containers`, `locations`, `payments`, `audit_log`, `settings`, `licence_state`.

Two constraints in that schema are load-bearing and must be enforced by the **database**, not by application code:

- **`tickets.ticket_number` is UNIQUE** (FR-704). The predecessor enforced this nowhere and let the operator overtype the field (D26).
- **`audit_log` is append-only** (FR-1209). No `UPDATE`, no `DELETE` from within the application at any role.
