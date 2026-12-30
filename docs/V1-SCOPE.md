# v1.0 scope — the cabin-ready pilot

**Agreed 24 December 2026.** This document fixes what v1.0 is and, more
usefully, what it is not. Anything not listed as IN is deferred, and adding
to the IN list is a decision, not a drift.

## The shape of v1.0

A working weighbridge application that runs **alongside** the predecessor at
the owner's own site. The old system stays installed and read-only for
historical tickets; v1.0 takes new weighments from the day it is switched on.

That parallel arrangement is what makes the boundary possible. It removes
migration (§18, 18 requirements) and licensing (§15, 15 requirements) from
v1.0 entirely — not by cutting corners, but because neither is needed until
the old system is switched off or the product is sold to a second site.

## IN — v1.0 is not done until all of this is true

### Gate 1: an operator can work a shift — **CLOSED 24 Dec 2026, REOPENED 30 Dec 2026**

Reopened by D32 and D33, both found by the owner on the installed copy and both fixed the
same day. The gate was closed on tests that proved each piece worked and none that asked
whether an operator could reach it — the same miss as D31, one layer up. Items 1.4 and 1.6
now carry what was actually true when they were first marked done.

| # | Item | Requirements | State |
|---|---|---|---|
| 1.1 | Save wiring — the Save button writes a ticket and prints a slip | FR-400s, FR-1605 | **done** |
| 1.2 | Pending-ticket resume, including the two-pending chooser | FR-400, BR-409, BR-410, A2, A3 | **done** |
| 1.3 | Printing path — PDF to a Windows printer | FR-803, FR-804, FR-805 | **done** |
| 1.4 | Masters UI — vehicles, parties, products, materials, stored tares | FR-901, §9 (11) | **done** (listed, renamed and deactivated only until D32 — there was no Add, so parties, products and materials could not be created anywhere in the application) |
| 1.5 | Cancel and void UI | §12 (14) | **done** |
| 1.6 | Manual weight entry — authorisation, reason, audit, slip mark | FR-514 to FR-519 | **done** (built end to end but unreachable from the UI until D33; the weight boxes were read-only for every role) |

### Gate 2: it is safe to trust with a site's records

| # | Item | Requirements | State |
|---|---|---|---|
| 2.1 | Reports — register, day-end, open-ticket ageing, party summary, audit | §11 | **done** (five of the nine catalogued; the rest are the same query with a different GROUP BY) |
| 2.2 | Export — Excel, PDF and CSV, with totals in every format | FR-1120 to FR-1125 | **done** |
| 2.3 | Backup, restore and the diagnostics bundle | §17 (9) | **done**, including the diagnostics bundle (NFR-700) |
| 2.4 | Cameras — capture on save, storage, preview | FR-815 to FR-820 | **done** |
| 2.5 | Installer rebuilt; `--check` **and** `--self-test` passing on the packaged build | NFR-501, D30, D31 | **done** (the first build installed and could not start — `--check` alone was never a sufficient gate) |
| 2.6 | Code signing (NFR-505) | NFR-505 | **blocked on the owner** — needs an Azure Trusted Signing account; see below |

### Gate 3: the owner's sign-offs

| # | Item | Who |
|---|---|---|
| 3.1 | FR-809 — `DUPLICATE COPY` on the second A5_DOUBLE slip | owner |
| 3.2 | All eight layouts printed on the real hardware — thermal roll and dot matrix especially, where the driver decides the margins | owner |
| 3.3 | A week of parallel running against the old system, with the figures reconciled | owner |
| 3.4 | An Azure Trusted Signing account, so the installer can be signed (NFR-505) | owner |

Item 3.4 is not code. Without a signature every new customer gets a Windows
SmartScreen warning on first install, which for a paid product is a poor
first impression and a support call. `build_tools/sign.py` is written and
waiting; it needs six environment variables from a Trusted Signing profile:

```
AZURE_TENANT_ID  AZURE_CLIENT_ID  AZURE_CLIENT_SECRET
TRUSTED_SIGNING_ENDPOINT  TRUSTED_SIGNING_ACCOUNT  TRUSTED_SIGNING_PROFILE
```

Trusted Signing rather than a traditional OV certificate because since 2023
OV certificates require a hardware token, which cannot be driven from a
build script. The pilot can run unsigned -- the owner installing it on their
own cabin PC will click through one warning -- but the first external
customer should not have to.

For 3.2, point the live print tests at the real printer rather than clicking
through the UI eight times:

```
set TECHNOWB_PRINT_TEST=<the cabin printer>
python -m pytest tests/integration/test_printing.py
```

Not a print-to-file driver: `Microsoft Print to PDF` prompts for a filename,
stalls with nobody to answer it, and then fails in `StartDoc`.

## OUT — deferred past v1.0, deliberately

| Area | Requirements | Why it can wait |
|---|---|---|
| **Licensing and activation** (§15) | 15 | Needed to sell to a second site, not to run at the first. |
| **Migration from the predecessor** (§18) | 18 | Not needed while the old system stays installed and read-only for history. Becomes mandatory the day it is switched off. |
| **Credit ledger and party statements** (part of §10) | ~10 | Only if the site sells on credit. Cash and the charge calculation are in v1.0. |
| **Tally export** (FR-1014) | 1 | Accounting integration; the Excel export covers the interim. |
| **Email queue** (part of §13) | ~4 | The day-end copy can be sent by hand from the export. |

Deferred does not mean unplanned. The schema already carries `Payment` and
`LicenceState`, so none of these needs a migration when its turn comes.

## Acceptance criteria that apply to v1.0

From §20. The scenarios tied to deferred areas are not release gates for
v1.0 and are listed here so nobody has to work that out twice.

- **Apply:** A1–A11 (weighment), B1–B10 (weight acquisition), C1–C7
  (printing), D1–D4 (money, cash paths), E1–E10 (reports and audit),
  F1, F2, F7, F8, F9 (platform, backup, restore).
- **Do not apply to v1.0:** D5–D8 (credit ledger), F3–F6 (licence, trial,
  grace, activation), F10 (migration reconciliation).

## Order of work

Gate 1 first, in order, because each item makes the next testable end to
end. 1.1 before everything: until the Save button writes a ticket, no part
of the application can be exercised the way an operator will use it.

Gate 2 next, with 2.5 — the packaged build — re-run after each item rather
than once at the end. The build is where defect D30 lived, and a packaging
failure found late is the expensive kind.

## What would reopen this document

- The owner decides to switch the old system off at go-live. That pulls
  migration (§18) into v1.0 and changes the release date materially.
- A second site is sold before the pilot finishes. That pulls licensing
  (§15) in.
- The pilot shows operators cannot work without something listed as OUT.
  That is a real finding and worth acting on; a preference is not.
