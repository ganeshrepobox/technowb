**Cabin-ready pilot build.** Runs alongside the existing system; licensing and data migration are deliberately out of scope.

## Install this over v0.1.0

Two defects found on the installed copy made the product unusable for a real site, and both are fixed here. **Uninstall is not needed** — run this installer over the existing one. Your database, settings, photographs and tickets live in `%PROGRAMDATA%\technowb\` and are untouched; there is no schema migration in this release.

The version number changed for one reason: three different installers must not all be called `technowb-setup-0.1.0.exe`. v0.1.0 was published twice — once unable to start (D31) and once fixed — and this build changes what the product can *do*. Delete every copy of `technowb-setup-0.1.0.exe` you can find, on any machine or USB stick.

## What was broken

**You could not add a customer (D32).** The Masters screen listed master data and had no way to add any. Vehicles, containers and locations are created by being typed on the weighment screen, so they looked fine; parties, products and materials have that deliberately switched off, so those three could not be created *anywhere in the application*. Typing a new customer name on the weighment screen refused the save with "not in the party list" and no screen could add the party.

**You could not type a weight (D33).** Entering a weight by hand was built completely — Supervisor authority, a mandatory reason, the same range checks as a live capture, the audit record, the mark on the printed slip, the count in the reports — and nothing in the application could reach it. The weight boxes were read-only for the life of the window, for every role. If the indicator had failed, no ticket could be raised at all.

**The diagnostics bundle looked like it had not been written.** It had. It goes to `%PROGRAMDATA%\technowb\exports\`, and Windows Explorer hides `ProgramData` by default, so browsing to it finds no such folder.

## What is new

- **Master data → Add...** on every tab, with the fields each master actually has: a vehicle's type, a party's GSTIN and payment terms, a product's empty-movement flag. A party on CREDIT terms is refused without a credit limit. Duplicates are matched the same way the weighment screen matches a typed name, so a party you add is the row the cabin screen will find — not a second one splitting that customer's ledger.
- **Enter Weight by Hand [F6]** on the cabin screen. A Supervisor or Admin can use it directly; an Operator gets a Supervisor sign-in prompt at the keyboard, and the audit entry names the approver — not a shared password, which is how the old system worked. A reason is required, the ticket is marked on the customer's slip, and the authority lasts one ticket.
- The audit entry also records **what the indicator was reading at that moment**. A disputed ticket a year later turns on whether the indicator was dead or working and disagreed with, and nothing else can answer that.
- **Help → Create a diagnostics bundle** now says the folder is hidden and offers a button that opens Explorer with the zip already selected, ready to attach to an email.

## Download

`technowb-setup-0.1.1.exe` — 68.8 MB
SHA-256 `26224b52462bb94b47d592365b909d1c338e11e2f5e894d39470332a6dcd2fc0`

Verify on the target machine before running it:

```
certutil -hashfile technowb-setup-0.1.1.exe SHA256
```

## What it needs on the target PC

**Nothing installed beforehand.** The bundle carries its own Python 3.13 runtime, Qt 6, OpenCV and the Visual C++ runtime. No Python, no pip and no internet access are required, at install or at run time.

- **64-bit Windows 10 1809 or later**, and **administrator rights to install**. The install is per-machine, into `Program Files`, because a per-user install would give each operator login its own database and split the ticket series.
- **This build is not code-signed**, so Windows SmartScreen will warn on first run: choose *More info*, then *Run anyway*. Signing needs an Azure Trusted Signing account, which does not exist yet — see item 2.6 in `docs/V1-SCOPE.md`.
- Application data goes to `%PROGRAMDATA%\technowb\`, never inside `Program Files`, and **an uninstall leaves it in place**: weighment history is a legal record.

## Check that it can start, before looking for a window

```
start /wait "" "C:\Program Files\technowb\technowb.exe" --self-test --data-root "%TEMP%\wb-selftest"
echo exit code: %ERRORLEVEL%
```

Exit 0 and `ok -- start-up completed` means the data tree, the database and the schema are all reachable. Anything else: read `%TEMP%\wb-selftest\logs\technowb.log` rather than hunting for a window.

Verified on this build before it was published: `--self-test` exit 0 (15 tables), `--check` exit 0 with all 11 required dependencies present, and the first window appearing from the packaged executable.

## What to try first on the installed copy

In this order, because the first two are what was broken and the third has never been tested anywhere:

1. **Master data → Parties → Add...** — add a real customer, then raise a ticket against that name on the weighment screen. This is the path that was impossible.
2. **Enter Weight by Hand [F6]** — give a reason, type a first and second weight, check the net calculates and that the printed slip carries the manual-weight mark.
3. **Sign in as a standard Windows user, not an Administrator**, and save a ticket. The installer grants write access to the data folders by name and that grant has never been exercised by a non-admin on a real install. A ticket that fails to save there is a permissions problem, not a code one.

## What is still unproven

Start-up is verified on the packaged build. Beyond the window, these have still never run from a frozen build on a real machine:

- the **camera tiles** actually painting — the PySide6/OpenCV conflict surfaces only in a frozen build
- the **Reports window** opening — the specific thing defect D30 broke in the old system
- **printing** to real hardware, and all eight slip layouts
- the **serial indicator** against the real weighbridge

If something misbehaves, **Help → Create a diagnostics bundle** and send the zip rather than describing the symptom.

## Known, recorded, not fixed in this build

- **D34 — the rate per tonne is editable by every role.** The `CHANGE_RATE` capability exists in the permission matrix and is checked nowhere, so an Operator can set what a customer is charged. Locking it down is a decision about how your cabin works, not a bug fix.
- **D35 — credit limits are not enforced.** The rule is written and says "Supervisor authorisation required", but the party ledger is never passed to it, so it can never fire. A party on CREDIT terms can run up any balance.

Both are in `CHANGELOG.md` and marked in the test suite so they cannot be quietly forgotten.

## Still outstanding for v1.0

Hardware sign-off on the eight print layouts, `DUPLICATE COPY` sign-off (FR-809), a week of parallel running with the figures reconciled, and code signing.
