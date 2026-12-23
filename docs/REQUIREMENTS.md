# Weighbridge Management Software — Requirements Specification

| | |
|---|---|
| **Version** | 1.0 |
| **Date** | 23 December 2026 |
| **Status** | For development |
| **Supersedes** | The existing "Vishnu Weighbridge Software" (see [AS-IS-BEHAVIOUR.md](AS-IS-BEHAVIOUR.md)) |
| **Companion documents** | [AS-IS-BEHAVIOUR.md](AS-IS-BEHAVIOUR.md) — what the current app does, and the defect register. [PRINT-LAYOUTS.md](PRINT-LAYOUTS.md) — binding ticket geometry. |

---

## How to read this document

Requirements are identified as **FR-nnn** (functional), **NFR-nnn** (non-functional) and **BR-nnn** (business rule). Use these IDs in tickets, commits and tests.

Each requirement carries a priority:

- **MUST** — the product is not acceptable without it.
- **SHOULD** — expected in the first release; may be deferred only with the owner's agreement.
- **MAY** — desirable; implement if effort allows.

Where the existing software already does something correctly, this document says **"keep"** and points at the relevant section of AS-IS-BEHAVIOUR.md. Do not redesign those parts. Where the existing software is defective, the defect is referenced as **Dnn** from the defect register in AS-IS-BEHAVIOUR.md §A9, and this document specifies the replacement.

---

## 1. Purpose, scope and audience

### 1.1 What the product is

A Windows desktop application that runs in a weighbridge (truck scale) cabin. A vehicle drives onto the platform, the operator records its weight from the electronic weight indicator, the system calculates the load carried, and the operator prints a weighment slip that the driver takes away. The business earns a weighing fee per vehicle, and in some deployments also invoices for the goods weighed.

### 1.2 Commercial context

This is a **product sold to many weighbridge operators**, not an in-house tool. Each installation is a separate paying customer with their own company name, address, GST number, ticket layout preference, hardware and staff. That has consequences throughout this document:

- All branding and business detail is configuration, never code (§13).
- The product is licensed per machine with AMC renewal (§15).
- An installation must be serviceable remotely by a support engineer with no developer present (§19.7).
- A customer's data is theirs: migration in, backup, and export out must all work (§17, §18).

### 1.3 Deployment

**Single Windows PC, fully offline.** The weighbridge cabin typically has no reliable internet. There is no server, no cloud component and no multi-site consolidation in this release. Email is the one optional outbound integration and must never block a weighment when the network is down.

### 1.4 In scope

Weighment capture and ticketing; weight indicator and camera integration; printing; master data; charges, GST and credit accounts; reporting and export; users, roles and audit; settings; licensing; backup; migration from the existing software.

### 1.5 Out of scope

See §21 for the full list and the reasoning. In short: cloud/multi-site, RFID, ANPR, barrier control, unmanned operation, SMS/WhatsApp, mobile apps, and a public API.

### 1.6 Audience

The developer or coding agent building the replacement; the business owner approving scope; and the support engineer who will install and maintain it. It is written so a developer can build from it **without reading the existing `gui.py`**.

---

## 2. Glossary

The current software conflates several money and weight concepts, producing three unrelated fields (`fare`, `amount`, `rate_per_ton`) that nobody could distinguish. These definitions are binding.

| Term | Definition |
|---|---|
| **Weighbridge** | The platform and electronics that weigh a vehicle. Also called a truck scale. |
| **Weight indicator** | The electronic head unit on the platform that displays the weight and transmits it over a serial line. |
| **Gross weight** | The weight of the vehicle **with** its load. |
| **Tare weight** | The weight of the vehicle **without** its load (empty). |
| **Net weight** | The weight of the goods alone. Gross − Tare. Always positive. |
| **First weight** | The weight recorded on the vehicle's **first** appearance on the platform. May be gross or tare depending on direction of travel. |
| **Second weight** | The weight recorded on the vehicle's **second** appearance, completing the weighment. |
| **Stored tare** | A vehicle's empty weight recorded against its master record, so a loaded vehicle can be weighed once and netted against the stored figure. |
| **Weighment / Ticket** | One complete weighing transaction and the slip it produces. Used interchangeably. |
| **Pending ticket** | A weighment with a first weight recorded and no second weight. The vehicle is, in principle, still on site. |
| **Party** | The customer the weighment is billed to. Called "Customer" in the UI. |
| **Movement** | Whether the transaction is a **Sale** (goods leaving) or a **Purchase** (goods arriving). |
| **Load / Unload** | Whether the vehicle is being **loaded** or **unloaded** at this site. Distinct from Movement. |
| **Weighment charge** | The fee the weighbridge collects for performing the weighing. Replaces the old `fare` field. Always applies. |
| **Goods value** | The value of the material weighed = (net tonnes × rate per tonne). Replaces the old `amount` field. Applies only where the operator is also trading the goods. |
| **Rate per tonne** | The unit price used to compute goods value. |
| **Stability** | The state in which the indicator reading has held within a tolerance band for a minimum duration — the condition under which a weight may be captured. |
| **HWID** | A hardware fingerprint of the PC, used to lock a licence to one machine. |
| **AMC** | Annual Maintenance Contract. The recurring support and update agreement, enforced by the licence expiry date. |

---

## 3. Actors and permissions

### 3.1 Roles

| Role | Who | Purpose |
|---|---|---|
| **Admin** | The weighbridge owner or their IT contact | Full control: settings, users, masters, licensing, resets |
| **Supervisor** | Shift in-charge | Everything an Operator can do, plus approve cancellations, manual weight overrides and rate changes |
| **Operator** | Cabin staff | Day-to-day weighing, printing, reprinting, viewing reports |
| **Viewer** | Owner's accountant or office staff | Read-only: reports and exports, no weighing, no changes |

**FR-300 (MUST)** — Every user has a **named individual account**. Shared logins are not acceptable, because the audit trail (§12) is meaningless without a person's name on it. This replaces today's two shared accounts (AS-IS §A7.1).

**FR-301 (MUST)** — A person may hold exactly one role. There is no per-user permission customisation in this release.

### 3.2 Permission matrix

| Capability | Admin | Supervisor | Operator | Viewer |
|---|:---:|:---:|:---:|:---:|
| Capture weights, save a ticket | ✔ | ✔ | ✔ | — |
| Print and reprint a ticket | ✔ | ✔ | ✔ | — |
| View reports and export | ✔ | ✔ | ✔ | ✔ |
| Create / edit a party, vehicle or other master | ✔ | ✔ | — | — |
| Set or change a vehicle's stored tare | ✔ | ✔ | — | — |
| Change a rate on a ticket | ✔ | ✔ | — | — |
| Manual weight override | ✔ | ✔ | — | — |
| Cancel a saved ticket | ✔ | ✔ | — | — |
| Record a payment against a credit account | ✔ | ✔ | ✔ | — |
| View the audit report | ✔ | ✔ | — | ✔ |
| Manage users | ✔ | — | — | — |
| Change settings | ✔ | — | — | — |
| Licence activation / renewal | ✔ | — | — | — |
| Data reset / factory reset | ✔ | — | — | — |

**FR-302 (MUST)** — Every capability above is enforced at the point of action, not merely by hiding a menu item. Today only three checks exist and an Operator-equivalent login can delete bills and override weights (AS-IS §A7.2, D24).

**FR-303 (SHOULD)** — Where a Supervisor approval is required but the logged-in user is an Operator, the system offers **supervisor authorisation in place**: a modal in which a Supervisor enters their own credentials to approve the single action, without logging the Operator out. The audit record names both people.

---

## 4. The weighment lifecycle

This is the core of the product. Read it in full before writing any code.

### 4.1 States

```
                      ┌──────────────────────────────┐
                      │                              │
   (new)  ──────►  DRAFT  ──────►  PENDING  ──────►  COMPLETED
                      │              │                   │
                      │              └──────► VOIDED     │
                      │                                  │
                      └──────────────► (discarded)       ▼
                                                     CANCELLED
```

| State | Meaning | Persisted? |
|---|---|---|
| **DRAFT** | Being entered in the cabin. Not yet saved. | No |
| **PENDING** | First weight recorded and saved; awaiting the second weight. | Yes |
| **COMPLETED** | Both weights recorded; net calculated; ticket issued. | Yes |
| **CANCELLED** | A completed ticket voided by a Supervisor with a reason. Remains visible, excluded from totals. | Yes |
| **VOIDED** | A pending ticket abandoned (the vehicle never returned) — closed by a Supervisor with a reason. | Yes |

**BR-400 (MUST)** — State transitions are one-directional. A COMPLETED ticket can only become CANCELLED. A CANCELLED ticket is terminal. There is no un-cancel; a corrected ticket is a **new ticket** that references the cancelled one.

**BR-401 (MUST)** — A ticket number is consumed at the moment a ticket first reaches PENDING or COMPLETED, and is never reused — including by a cancelled ticket. Gaps in the series are therefore possible and are correct.

### 4.2 Mode A — Two-visit weighment (in / out)

The standard flow. **Keep the behaviour described in AS-IS §A3.1**, with the fixes noted.

**Visit 1:**
1. Operator enters the vehicle number. The system shows whether that vehicle already has pending tickets.
2. Operator fills in party, material, product, movement, load/unload, locations, container and rate as applicable.
3. Operator presses **Capture First Weight**. This is only enabled when the indicator reading is stable (§5.4).
4. Operator presses **Save**. The ticket is written as PENDING, the ticket number is allocated, a pending slip may optionally be printed.

**Visit 2:**
1. Operator enters the vehicle number. The system finds the pending ticket.
2. If exactly one pending ticket exists it is selected automatically. If more than one exists, the operator chooses from a list (§4.6).
3. The ticket's saved details are restored onto the form.
4. Operator presses **Capture Second Weight** (stability-gated).
5. Net weight is calculated and shown. Operator presses **Save**. The ticket becomes COMPLETED and the slip prints.

**FR-400 (MUST)** — On the second visit, the system restores the full saved ticket, not just three fields. Today only first weight, party and bill number are restored (AS-IS §A3.1), silently discarding the material, product and container the operator entered on the first visit.

**FR-401 (MUST)** — The system records **which weight was gross and which was tare**, derived from the Load/Unload field and confirmed by comparison of the two weights. The current software stores only `abs(difference)` and has no gross/tare semantics at all (AS-IS §A3.3) — so it cannot answer "what did this truck actually carry in?".

### 4.3 Mode B — Single visit with stored tare

For regular vehicles whose empty weight is known and trusted.

1. Operator enters the vehicle number. If the vehicle master holds a **stored tare** that is still valid (§9.3), the system offers it.
2. Operator confirms using the stored tare, fills the ticket details, and captures the **gross** weight once.
3. Net = Gross − Stored tare. The ticket is saved directly as COMPLETED and the slip prints.

**BR-402 (MUST)** — A stored tare may only be used when:
- the vehicle master has a tare value, **and**
- the tare's validity date has not passed (§9.3), **and**
- the operator explicitly confirms its use for this ticket.

**BR-403 (MUST)** — The ticket records that a stored tare was used, the tare value applied, and the date that tare was captured. The printed slip states it. A customer must be able to see that their net weight was derived from a stored figure rather than two live weighings.

**BR-404 (MUST)** — If the captured gross weight is **less than or equal to** the stored tare, the save is rejected with a clear message. This usually means the vehicle is empty or the stored tare is wrong.

**FR-402 (SHOULD)** — When the captured gross weight implies a net weight that deviates from this vehicle's historical average by more than a configurable percentage, warn the operator before saving. This catches a stale stored tare.

### 4.4 Mode C — Single visit, both weights entered

For correcting a missed entry, or where both weighings happened while the system was unavailable.

1. Operator enters all ticket details.
2. Operator captures or enters both the first and second weight in one sitting.
3. The ticket is saved directly as COMPLETED.

**FR-403 (MUST)** — This mode must work. In the current software it is **blocked outright** (AS-IS §A3.4 step 3, D3): the save routine refuses any ticket carrying a second weight unless a pending session was selected, and only the second-weight capture button sets that token.

**BR-405 (MUST)** — Where either weight in this mode was typed rather than captured from the indicator, the manual-override rules apply in full (§5.6): Supervisor authority, a mandatory reason, and an audit record.

### 4.5 Mode D — Weigh-only / charge-only ticket

For a public weighbridge walk-in who simply wants to know their weight and pay the fee.

1. Operator enters the vehicle number and minimal details.
2. A single weight is captured.
3. The weighment charge is recorded. **No net weight is calculated.**
4. The ticket is saved as COMPLETED with a type of `WEIGH_ONLY` and the slip prints.

**BR-406 (MUST)** — Weigh-only tickets are excluded from tonnage totals in reports but **included** in vehicle counts and charge revenue. Getting this wrong misstates the day's takings.

**BR-407 (MUST)** — A weigh-only ticket never creates a pending record and never appears in the pending-ticket list.

### 4.6 Vehicle matching

**BR-408 (MUST)** — A vehicle is matched to its pending tickets by **exact normalised vehicle number** — trimmed and uppercased. Keep this (AS-IS §A3.2); it is unambiguous and operators rely on it.

**BR-409 (MUST)** — Multiple concurrent pending tickets for one vehicle remain permitted, as today. When the operator captures a first weight for a vehicle that already has one, the system asks for confirmation before creating a second.

**BR-410 (MUST)** — When more than one pending ticket matches, the operator chooses from a list showing: ticket number, party, material, first weight, captured time, and **age**. Today's chooser omits material and age (AS-IS §A3.2), so an operator picking between two tickets for the same vehicle has little to go on.

**FR-404 (SHOULD)** — Offer partial-match lookup as an *assist*, not as the matching rule: typing the last four characters of a plate lists candidate pending tickets. Selection is still an explicit operator action.

### 4.7 Pending ticket ageing — a gap in the current product

Today, pending tickets **never expire** and accumulate indefinitely (AS-IS §A2.3). There is no way to see what is outstanding.

**FR-405 (MUST)** — An **Open Tickets** view lists every pending ticket with its age, sortable and filterable, available from the main screen in one action.

**FR-406 (MUST)** — Pending tickets older than a configurable threshold (default **24 hours**) are visually flagged as stale.

**FR-407 (MUST)** — A Supervisor can **void** a stale pending ticket with a mandatory reason. The ticket moves to VOIDED, stays visible, and is excluded from all totals.

**FR-408 (SHOULD)** — At application start, if any pending ticket exceeds the stale threshold, show a non-blocking notification with the count and a link to the Open Tickets view.

**BR-411 (MUST)** — Pending tickets are **never** auto-deleted or auto-voided. Only a human closes them. An automatic purge would destroy evidence of a vehicle that is genuinely still on site.

### 4.8 Save-time validation

Validation runs in this order; the first failure stops the save with a specific, actionable message.

| # | Rule | Applies to | Message intent |
|---|---|---|---|
| 1 | Vehicle number present | all modes | "Vehicle number is required" |
| 2 | Vehicle number is plausibly formatted (§6.3) | all modes | warn, do not block |
| 3 | All configured mandatory fields present (§6.2) | all modes | name the missing field |
| 4 | First weight present | A, B, C | "First weight is required" |
| 5 | Weight within range and capacity (§5.5) | all modes | state the limit |
| 6 | Second weight present and net > 0 | A, C | "Net weight must be greater than zero" |
| 7 | Gross > stored tare | B | "Gross weight is not greater than the stored tare" |
| 8 | Weighment charge is numeric | all modes | "Weighment charge must be a number" |
| 9 | Rate per tonne is numeric when goods value applies | all modes | "Rate must be a number" |
| 10 | Party credit limit not exceeded, when payment mode is Credit | all modes | warn with the balance; Supervisor may override |

**FR-409 (MUST)** — Rule 8 fixes a real exposure: the weighment charge is currently a **free-text field with no validation at all** (AS-IS §A2.2), so a typo silently becomes ₹0 in every revenue total because the report code coerces non-numerics to zero.

**FR-410 (MUST)** — A validation failure must never lose the operator's entered data. The form stays populated and focus moves to the offending field.

### 4.9 Calculation rules

**BR-412 (MUST)** — Net weight for modes A and C:

```
net = |second_weight − first_weight|
```

Keep the absolute difference (AS-IS §A3.3) — it correctly handles both directions of travel. But record gross/tare identity separately per FR-401.

**BR-413 (MUST)** — Net weight for mode B: `net = gross − stored_tare`.

**BR-414 (MUST)** — All weights are stored and displayed in **kilograms**. Where tonnes are needed (rates, report totals), convert at the point of use: `tonnes = kg / 1000`.

**BR-415 (MUST)** — Weights are **rounded**, not truncated, to the nearest kilogram. The current software truncates with `int()` at four separate points (AS-IS §A3.3), so a 1,234.9 kg reading becomes 1,234 kg — a systematic bias against whoever is being charged by weight.

**BR-416 (MUST)** — Goods value:

```
goods_value = round(net_kg / 1000 × rate_per_tonne, 2)
```

**BR-417 (MUST)** — A calculation failure is never silent. The current code returns net `"0"` on any parse error (AS-IS §A3.3). The rebuild must surface the error and refuse the save.

**FR-411 (MUST)** — Net weight, goods value and GST recalculate live as their inputs change, and are all read-only on the form. They are derived values and must never be directly editable.

---

## 5. Weight acquisition

### 5.1 Serial configuration

**FR-500 (MUST)** — Configurable: COM port, baud rate, **data bits, parity, stop bits** and flow control. The current software hard-codes 8-N-1 and exposes only port and baud (AS-IS §A4.1) — a real limitation when a customer's indicator needs 7-E-1.

**FR-501 (MUST)** — The port list is discovered from the system and presented as a dropdown, with each port's description, rather than requiring the operator to type `COM1`.

**FR-502 (SHOULD)** — A **Test Connection** action in settings opens the port, listens for a configurable few seconds, and shows the raw bytes received alongside the parsed weight. This is the single most useful commissioning tool and does not exist today.

### 5.2 Framing — keep all four

**FR-503 (MUST)** — Support all four framing modes exactly as the current reader does (AS-IS §A4.2, K1), tried in this order:

1. **STX/ETX** (`\x02` … `\x03`). If STX is seen but ETX has not yet arrived, discard leading junk and wait.
2. **CR / LF / CRLF** terminated. A trailing second terminator is consumed.
3. **Unframed burst** — parse the buffer as one message once **≥ 25 ms** have elapsed since the last byte.

This is genuinely good engineering and is why the product works across indicator brands without per-brand configuration. Do not replace it with a brand-specific parser.

**FR-504 (MUST)** — Buffer overflow guard: above 500 bytes, retain only the last 200. Keep as-is.

### 5.3 Parsing

**FR-505 (MUST)** — Decode as ASCII ignoring errors, strip, extract all numeric tokens matching `[-+]?\d+(?:\.\d+)?`, and take **the last one**. Keep (AS-IS §A4.3, K2) — this correctly handles `ST,GS,1234KG`, `+1234`, `1234 kg` and bare `1234`.

**FR-506 (SHOULD)** — Additionally **interpret the stability status word** where the indicator sends one. `ST` (stable) and `US` (unstable) prefixes are common and are currently discarded by the regex. Where present, the indicator's own stability flag takes precedence over the software's own stability detection (§5.4), because the indicator knows better.

### 5.4 Stability gate — new, and the most important safety requirement

Today a weight can be captured while the truck is still rolling (AS-IS §A4.4, D4). This is the single most likely cause of a disputed ticket.

**FR-507 (MUST)** — The system continuously evaluates stability: a reading is **stable** when every sample over a rolling window has stayed within a tolerance band.

| Parameter | Default | Configurable range |
|---|---|---|
| Tolerance band | ± 20 kg | 5–200 kg |
| Hold duration | 2.0 seconds | 0.5–10 seconds |

**FR-508 (MUST)** — **Capture First Weight** and **Capture Second Weight** are **disabled** while the reading is unstable, and enabled the moment stability is reached.

**FR-509 (MUST)** — The live weight display shows the stability state unmistakably — for example a coloured state indicator reading **STABLE** / **IN MOTION** — readable from across the cabin.

**FR-510 (SHOULD)** — A Supervisor may capture an unstable weight by explicit override. The ticket and audit record both note that the weight was captured while unstable.

### 5.5 Range and capacity

**FR-511 (MUST)** — Reject readings outside the configured range. Default minimum **0 kg**, default maximum **200,000 kg** (keep today's ceiling as the default, AS-IS §A4.3), both configurable per site because bridge capacities differ.

**FR-512 (SHOULD)** — Configurable **bridge rated capacity**, separate from the parse ceiling. A reading above rated capacity shows a prominent overload warning — this is a safety matter, not just a data matter.

**FR-513 (SHOULD)** — Configurable **minimum ticketable weight** (default 500 kg) below which a capture warns the operator that the platform may be empty.

> **Deferred, with the owner's agreement:** a zero / empty-platform check before each weighment, and automatic re-zeroing. Recorded in §22 as OQ-3. These are cheap to add later and worth revisiting.

### 5.6 Manual weight entry

**FR-514 (MUST)** — Manual weight entry requires **Supervisor or Admin** authority. Today it needs only a shared password that any operator may know (AS-IS §A4.6, D24).

**FR-515 (MUST)** — A **mandatory free-text reason** is captured before manual entry is permitted.

**FR-516 (MUST)** — Every manually entered weight writes an audit record naming the authoriser, the reason, the value entered and the last live reading from the indicator at that moment. The current software writes **nothing** (D24).

**FR-517 (MUST)** — A manually entered weight is flagged on the ticket record, shown in reports, and **marked on the printed slip**. A customer is entitled to know their weight was typed, not weighed.

**FR-518 (MUST)** — Manually entered weights are subject to the same range and capacity validation as captured weights. Today they bypass it entirely (AS-IS §A4.6).

**FR-519 (MUST)** — Manual entry authority applies to **one ticket only** and is cleared on save. Keep today's behaviour.

**FR-520 (SHOULD)** — Entering manual mode must **not** stop the serial reader. Today it does (AS-IS §A4.6), which means the operator loses sight of the live weight at exactly the moment they most need it for comparison.

### 5.7 Connection state and the offline alarm

**FR-521 (MUST)** — The reader maintains an explicit connection state machine: `DISCONNECTED → CONNECTING → CONNECTED → STALE → RECONNECTING`.

**FR-522 (MUST)** — When no valid reading has arrived for a configurable interval (default **5 seconds**), the UI shows a **prominent, unmissable "INDICATOR OFFLINE" alarm** and the live weight is visibly marked as stale. Today the operator simply sees a frozen number with no indication anything is wrong (AS-IS §A4.5) — they can weigh a truck against the previous truck's reading.

**FR-523 (MUST)** — While offline, weight capture is **disabled**.

**FR-524 (MUST)** — Reconnection uses **exponential backoff** (1 s, 2 s, 4 s … capped at 30 s), not a fixed-interval restart storm. The current watchdog restarts the reader every ~6 seconds indefinitely, producing 98.5% of all log volume and leaking a thread and a COM handle each time (D1).

**FR-525 (MUST)** — **Defect D1 must not be reproduced.** The reader's stop signal must not be named `_stop` on a class deriving from `threading.Thread`; it shadows `Thread._stop()` and makes every `join()` raise. Use a distinct name, and verify that threads are actually reaped on shutdown and on reconnect.

**FR-526 (SHOULD)** — Connection events — connect, disconnect, stale, reconnect — are logged at a rate-limited level so a genuine fault is visible in the log without 1,500 repetitions of the same line.

### 5.8 Simulator mode

**FR-527 (MUST)** — A **simulator** that generates realistic weight sequences without hardware: a settling curve into a stable value, configurable noise, and scripted scenarios (vehicle arrives, settles, departs; indicator goes offline; reading goes out of range).

This does not exist today (AS-IS §A4.7), which means the product cannot be demonstrated to a prospective customer, cannot be tested in CI, and cannot be developed without a physical indicator on the desk. For a product sold to many sites, this is a commercial requirement, not a developer convenience.

**FR-528 (MUST)** — Simulator mode is clearly marked on screen and **every ticket saved in simulator mode is permanently flagged as simulated**, so demo data can never be mistaken for real weighments.

---

## 6. Ticket data

### 6.1 Field catalogue

`M` = mandatory, `O` = optional, `C` = conditionally mandatory, `D` = derived (read-only).

| Field | Type | Req. | Validation | Default | On slip? |
|---|---|---|---|---|---|
| Ticket number | string | D | Unique, §7 | Auto | ✔ |
| Date | date | D | System clock | Now | ✔ |
| Time | time | D | System clock | Now | ✔ |
| Ticket type | enum | M | `TWO_VISIT` / `STORED_TARE` / `SINGLE_VISIT` / `WEIGH_ONLY` | `TWO_VISIT` | ✔ |
| Status | enum | D | §4.1 | `DRAFT` | ✔ when not COMPLETED |
| Vehicle number | string | **M** | Uppercase, trimmed, format check (§6.3) | — | ✔ |
| Party | ref | C | Must exist in party master unless free entry is permitted (§9.2) | — | ✔ |
| Product | ref | O | Master-backed | — | ✔ |
| Material | ref | O | Master-backed | — | ✔ |
| Container number | string | O | Uppercase, trimmed | — | ✔ |
| **Movement** | enum | C | `SALES` / `PURCHASE` | None | ✔ |
| **Load / Unload** | enum | C | `LOAD` / `UNLOAD` | None | ✔ |
| **Loading location** | ref | O | Master-backed | — | ✔ |
| **Unloading location** | ref | O | Master-backed | — | ✔ |
| Transporter | string | O | Free text | — | ✔ |
| Driver name | string | O | Free text | — | MAY |
| Driver licence no. | string | O | Free text | — | MAY |
| First weight | number | M (A,B,C) | §5.5 | — | ✔ |
| First weight time | datetime | D | Capture time | — | ✔ |
| Second weight | number | C | §5.5 | — | ✔ |
| Second weight time | datetime | D | Capture time | — | ✔ |
| Stored tare used | bool | D | §4.3 | false | ✔ when true |
| Stored tare value | number | C | From vehicle master | — | ✔ when used |
| Net weight | number | D | §4.9 | — | ✔ |
| Gross/tare identity | enum | D | FR-401 | — | MAY |
| **Rate per tonne** | number | C | ≥ 0, numeric | Party or product default | ✔ when goods value applies |
| **Goods value** | number | D | §4.9 | — | ✔ when applicable |
| Weighment charge | number | **M** | **Numeric**, ≥ 0 | Site default | ✔ |
| GST rate | number | C | From settings | Site default | ✔ when GST enabled |
| GST amount | number | D | §10.3 | — | ✔ when GST enabled |
| Total payable | number | D | §10.3 | — | ✔ |
| **Payment mode** | enum | **M** | `CASH` / `CREDIT` / `UPI` / `CARD` | Site default | ✔ |
| Operator | ref | D | Logged-in user | — | ✔ |
| Manual weight flag | bool | D | §5.6 | false | ✔ when true |
| Unstable capture flag | bool | D | §5.4 | false | ✔ when true |
| Simulated flag | bool | D | §5.8 | false | ✔ when true |
| Photo 1 / Photo 2 path | string | D | §8.5 | — | ✔ (image) |
| Reprint count | number | D | §8.4 | 0 | ✔ when > 0 |
| Cancellation reason | string | C | Mandatory when CANCELLED | — | ✔ when cancelled |
| Remarks | string | O | Free text | — | MAY |

**Fields shown in bold are the seven that exist in the current data model and on the printed ticket but have no input control at all** — permanently blank, with `goods_value` permanently ₹0 (AS-IS §A2.2, D2). Restoring them is a confirmed requirement.

### 6.2 Configurable mandatory fields

**FR-600 (MUST)** — Which optional fields are mandatory is **configurable per site**. One customer needs Transporter on every ticket; another never uses it. A hard-coded mandatory set would make the product unsellable to half the market.

**FR-601 (MUST)** — Fields marked M in §6.1 are mandatory at all sites and not configurable.

**FR-602 (MUST)** — `Movement` and `Load/Unload` are conditionally mandatory: required when the site has goods-trading enabled (§10.1), optional otherwise.

### 6.3 Vehicle number validation

**FR-603 (MUST)** — Normalise to uppercase, trimmed, with internal whitespace collapsed. Keep today's uppercase forcing (AS-IS K11) — it prevents master duplicates differing only by case.

**FR-604 (SHOULD)** — Validate against a configurable regular expression, shipped with a sensible Indian registration default (e.g. `^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}$`). A non-matching number produces a **warning the operator can accept**, never a hard block — trailers, site vehicles and foreign plates all exist.

**FR-605 (SHOULD)** — Warn when a vehicle number is a near-match for an existing master entry (one or two characters different), to catch typos that would otherwise create a duplicate vehicle.

### 6.4 Field behaviour

**FR-606 (MUST)** — Every master-backed field is a type-ahead combobox with prefix matching over the master list, as today (AS-IS K9). Keep the keyboard behaviour: `Down`/`Up` cycle with wrap-around, `Enter` commits the highlighted suggestion.

**FR-607 (MUST)** — **Enter advances to the next field** throughout the form. Keep (AS-IS K9) — cabin staff work almost entirely by keyboard.

**FR-608 (MUST)** — The form resets to no selection for Movement, Load/Unload and Payment mode on each new ticket, rather than remembering the previous ticket's choice. Keep today's deliberate policy; a sticky Sales/Purchase flag silently mislabels transactions.

**FR-609 (SHOULD)** — When a vehicle number is entered that has prior history, offer to prefill party, material, product and locations from the **last completed ticket**, as an explicit action the operator must accept — never automatically. The current software writes this history to `vehicle_last.json` on every save and then never reads it (AS-IS §A2.6); the policy comment says prefill was deliberately avoided. A prompted prefill gets the speed benefit without the risk of a silently wrong party.

---

## 7. Ticket numbering

### 7.1 Problems with the current scheme

A bare incrementing integer in a settings file, operator-editable, not uniqueness-checked, reset to 1 on data reset, and silently reset to 1 if the increment write fails (AS-IS §A2.2, D26, D27). Worse, a completed two-visit ticket deliberately produces **two records sharing one number** — which is why reprint needs a disambiguation popup.

### 7.2 The new scheme

**FR-700 (MUST)** — Format:

```
<SITE_PREFIX>/<FY>/<SEQUENCE>
e.g.  TSW/26-27/000147
```

| Component | Rule |
|---|---|
| `SITE_PREFIX` | 2–6 uppercase alphanumeric characters, from settings. Identifies the weighbridge. |
| `FY` | Financial year, `YY-YY`, with a configurable start month (default April, for India). |
| `SEQUENCE` | Zero-padded to a configurable width, default 6. Resets to 1 at the start of each financial year. |

**FR-701 (MUST)** — The separator, padding width, financial-year start month and whether the FY component appears at all are all configurable, so a site that wants plain sequential numbers can have them.

**FR-702 (MUST)** — **One ticket number per physical ticket.** A two-visit weighment holds one number from first weight through to completion. There is exactly one ticket record, updated in place as it moves from PENDING to COMPLETED — not two records as today.

**FR-703 (MUST)** — The ticket number is **generated by the system and never editable**, at any role. Today the field is readonly in the UI but the underlying entry accepts overtyping (D26).

**FR-704 (MUST)** — Uniqueness is enforced by the data store as a hard constraint, not by application logic alone.

**FR-705 (MUST)** — Allocation is atomic. A failure to persist the next number must **fail the save**, never silently fall back to 1 (D27).

**FR-706 (MUST)** — Gaps in the sequence are permitted and expected (cancelled and voided tickets consume numbers). The system must never attempt to backfill a gap.

**FR-707 (SHOULD)** — A ticket-number audit view shows the current series, the last allocated number, and any gaps with the reason each occurred.

### 7.3 Migration of the old series

**FR-708 (MUST)** — Migrated historical tickets retain their **original bare integer** as a `legacy_ticket_number` field, searchable and shown on reprints of historical tickets, so an old slip in a customer's file can still be found. New tickets start a fresh series under the new format. The owner has confirmed the series need not continue.

---

## 8. Printing

### 8.1 Layout parity

**FR-800 (MUST)** — Reproduce all eight print layouts **exactly** as specified in [PRINT-LAYOUTS.md](PRINT-LAYOUTS.md): `A4_SINGLE`, `A4_SINGLE_LARGE`, `A4_2`, `A4_3`, `A5_SINGLE`, `A5_DOUBLE`, `THERMAL`, `DOT`. Verification is by overlay comparison at 100% scale, then physical print on the target hardware (PRINT-LAYOUTS.md §B15, AS-IS K13).

This is a hard business requirement. Customers, transporters and auditors recognise these slips.

**FR-801 (MUST)** — Preserve the deliberate `A4_SINGLE` top-half-only constraint (PRINT-LAYOUTS.md §B4). It is a paper-cost decision by the business, not an oversight.

**FR-802 (SHOULD)** — Rename the misleading `A5_SINGLE` / `A5_DOUBLE` layouts, which are not A5 at all, while continuing to accept the old setting values on migration.

### 8.2 Printer handling

**FR-803 (MUST)** — **Printer selection in settings**, with a per-layout default and a system-printer dropdown. Today output goes to whatever the Windows default printer happens to be, via `os.startfile(pdf, "print")` (AS-IS §A8.4) — so a cabin with both a thermal printer and an office laser cannot reliably target either.

**FR-804 (MUST)** — **Configurable copy count** per layout, independent of the copies-per-sheet the layout itself provides.

**FR-805 (MUST)** — Print failures must be **reported to the operator**, with the ticket already safely saved. Printing is never allowed to fail a save, and a save is never allowed to silently fail to print.

**FR-806 (SHOULD)** — Configurable body font size, honouring the existing `font_size` setting which is currently stored and never read (AS-IS §A6).

**FR-807 (SHOULD)** — Standardise currency rendering. The slip prints `Rs `, the email body prints `₹`. Pick one — recommend `₹` with `Rs ` as a fallback where the font cannot render it.

### 8.3 Copy labelling

**FR-808 (MUST)** — Add copy labels to `A4_2`, which currently prints two unlabelled copies (PRINT-LAYOUTS.md §B6).

**FR-809 (MUST)** — Correct `A5_DOUBLE`, which currently labels **both** slips `ORIGINAL COPY` (PRINT-LAYOUTS.md §B9). The second must read `DUPLICATE COPY`. Confirm with the owner before release, as this is a visible change to a slip customers already receive.

### 8.4 Reprint

Today reprint is unrestricted: any role, unlimited times, byte-identical to the original, with no counter and no audit entry (AS-IS §A8.3). A reprinted slip is indistinguishable from the original — which is precisely how a weighbridge gets defrauded.

**FR-810 (MUST)** — Every reprint **increments a reprint counter** on the ticket and writes an audit record naming the user, the time and the reason where one is required.

**FR-811 (MUST)** — Every reprint after the first is **marked `REPRINT`** on the slip, with its sequence number and timestamp (PRINT-LAYOUTS.md §B14).

**FR-812 (MUST)** — Reprinting a CANCELLED ticket marks the slip **`CANCELLED`** prominently, with the cancellation reason.

**FR-813 (SHOULD)** — A configurable reprint limit per ticket, above which Supervisor authority is required.

**FR-814 (MUST)** — Reprint is driven from the ticket store, not from a PDF file on disk. Today a ticket whose PDF generation failed has `pdf: null` and **cannot be reprinted at all** (D6), and moving the bills folder orphans every historical ticket (D10). The rebuild regenerates the slip from stored data on demand.

### 8.5 Camera photographs

**FR-815 (MUST)** — Capture from up to two cameras on save, when enabled. Keep today's source handling (AS-IS §A5): USB by device index, or RTSP/HTTP URL, with bounded FFmpeg open and read timeouts, latest-frame-only preview decoupled from capture, and reconnect with backoff (K14).

**FR-816 (MUST)** — **Record photo paths against the ticket.** Today they are not stored anywhere (AS-IS §A2.2) — the only durable link is the filename convention and the copies embedded in the PDF.

**FR-817 (MUST)** — A capture failure must be **visible to the operator**, not merely logged. Today a ticket prints silently without its evidence photograph (D25) — the one artefact that settles a dispute.

**FR-818 (SHOULD)** — Use the high-resolution main stream for the saved photograph rather than the downscaled preview frame. The current code has a `capture_main_to_file()` path that is never called (AS-IS §A5).

**FR-819 (SHOULD)** — A **manual capture** button, so an operator can photograph something noteworthy outside the automatic save-time capture.

**FR-820 (MUST)** — Handle RTSP credentials correctly, including passwords containing `@` and other URL-reserved characters, which the current URL builder corrupts (D29).

---

## 9. Master data

### 9.1 The problem today

Masters are seven parallel arrays of bare uppercase strings (AS-IS §A2.4). A "customer" is a string. There is no code, no GST number, no address, no contact, no credit terms, no rate card, no per-vehicle tare — and no edit, only add and delete. Any free-typed value is silently appended to the master on save, so typos become permanent master entries.

### 9.2 Party (customer)

**FR-900 (MUST)** — A party is a first-class entity:

| Field | Req. | Notes |
|---|---|---|
| Party code | M | Unique, system-assigned or manual |
| Party name | M | |
| GST number | O | Validated for format when present |
| Address | O | Printed on the slip when present |
| Contact person, phone, email | O | Email used for ticket delivery (§10.6) |
| Payment terms | M | `CASH` / `CREDIT` |
| Credit limit | C | Required when terms are CREDIT |
| Default rate per tonne | O | Prefills the ticket |
| Default product, material | O | Prefills the ticket |
| Active flag | M | Inactive parties are hidden from new tickets but remain on historical ones |

**FR-901 (MUST)** — Masters support **create, edit and deactivate**. Deletion is permitted only when no ticket references the record; otherwise the record is deactivated. Today's hard delete would orphan historical tickets.

**FR-902 (MUST)** — Auto-creation of masters from free-typed values is **configurable and role-gated**. Default: Operators may **not** auto-create; Supervisors may, with a confirmation prompt. This stops a mistyped party name from becoming a permanent master entry, which is how today's master lists become unusable.

### 9.3 Vehicle

**FR-903 (MUST)** — A vehicle is a first-class entity:

| Field | Req. | Notes |
|---|---|---|
| Vehicle number | M | Unique, normalised per §6.3 |
| Vehicle type | O | Truck, trailer, tipper, tractor … |
| **Stored tare weight** | O | kg — enables mode B (§4.3) |
| **Tare captured date** | C | Required when a tare is present |
| **Tare valid until** | C | Required when a tare is present |
| Default transporter | O | |
| Default party | O | |
| Active flag | M | |

**FR-904 (MUST)** — Setting or changing a stored tare requires **Supervisor or Admin** authority and writes an audit record with the old and new values. A stored tare directly determines what a customer is charged.

**FR-905 (MUST)** — A stored tare past its validity date is **not offered** for mode B. The operator is told the tare has expired and must perform a two-visit weighment or have a Supervisor re-tare the vehicle.

**FR-906 (SHOULD)** — Configurable default tare validity period (default **90 days**) applied when a tare is captured.

**FR-907 (SHOULD)** — A vehicle's stored tare can be **captured directly from the indicator** in a dedicated Re-tare action, rather than typed.

### 9.4 Other masters

**FR-908 (MUST)** — Product, Material, Container, Loading location, Unloading location and Transporter as managed masters with a code, a name and an active flag. Product and Material may carry a default rate per tonne.

**FR-909 (MUST)** — Preserve the semantic that a product value of **`EMPTY`** classifies a ticket as an empty movement (AS-IS §A8.3). Replace the string-matching rule with an explicit `is_empty_movement` flag on the product master, and migrate the existing `EMPTY` value onto it.

**FR-910 (MUST)** — Forced uppercase on all master values. Keep (AS-IS K11).

---

## 10. Charges, tax and credit

### 10.1 Site configuration

**FR-1000 (MUST)** — A site setting determines whether **goods trading** is enabled. When off, rate per tonne and goods value are hidden throughout — form, slip and reports — and only the weighment charge applies. Most public weighbridges never trade the goods they weigh.

### 10.2 Weighment charge

**FR-1001 (MUST)** — The weighment charge is **numeric and validated** (FR-409). Default from a configurable site rate; the operator may change it within configurable bounds, and beyond those bounds Supervisor authority is required.

**FR-1002 (SHOULD)** — A **charge rate card**: different charges by vehicle type, party, or ticket type (for instance a lower weigh-only rate). Falls back to the site default.

### 10.3 GST

**FR-1003 (MUST)** — GST applies to the **weighment charge**. Configurable per site:

- GST enabled / disabled
- GST rate (default 18%)
- Whether the entered charge is **inclusive or exclusive** of GST
- The site's own GSTIN, and whether CGST+SGST (intra-state) or IGST (inter-state) applies

**FR-1004 (MUST)** — Calculation, stored on the ticket and printed on the slip:

```
exclusive:  taxable = charge
            gst     = round(taxable × rate / 100, 2)
            total   = taxable + gst

inclusive:  total   = charge
            taxable = round(total × 100 / (100 + rate), 2)
            gst     = total − taxable
```

Where CGST+SGST applies, the GST amount is split equally and both halves are shown separately.

**FR-1005 (SHOULD)** — GST on **goods value** where goods trading is enabled, with its own rate taken from the product master.

**FR-1006 (SHOULD)** — The slip is labelled a **Tax Invoice** when GST is enabled and the site GSTIN is configured, and carries the party's GSTIN when known.

### 10.4 Payment mode and credit accounts

**FR-1007 (MUST)** — Payment mode is mandatory on every ticket: `CASH`, `CREDIT`, `UPI` or `CARD`.

**FR-1008 (MUST)** — A ticket with payment mode `CREDIT` posts to the party's account and increases their outstanding balance.

**FR-1009 (MUST)** — `CREDIT` is only selectable for a party whose terms permit it. Selecting it for a cash-terms party is blocked with a clear message.

**FR-1010 (MUST)** — When a credit ticket would take the party past their credit limit, warn the operator with the current balance. A Supervisor may authorise it; the authorisation is audited.

**FR-1011 (MUST)** — **Payment receipts**: record a payment against a party, with date, amount, mode and reference. The receipt reduces the outstanding balance and prints its own acknowledgement.

**FR-1012 (MUST)** — A **party statement** showing opening balance, tickets, payments and closing balance over a date range — printable and exportable.

**FR-1013 (MUST)** — Cancelling a credit ticket reverses its effect on the party balance. The reversal is a visible ledger entry, not a silent deletion.

### 10.5 Accounting export

**FR-1014 (MUST)** — Export tickets and receipts in a format importable into **Tally**, over a chosen date range. Tally XML is the expected format; confirm the exact flavour with the owner's accountant (§22, OQ-5).

**FR-1015 (MUST)** — A general-purpose **Excel and CSV export** of the same data with all fields, for an accountant who does not use Tally.

**FR-1016 (SHOULD)** — The export records which tickets have already been exported, so a repeat export does not double-post. Re-export of an already-exported range is possible but requires explicit confirmation.

### 10.6 Ticket delivery by email

**FR-1017 (SHOULD)** — Keep the store-and-forward email queue (AS-IS §A8.5, K6): a save never blocks on the network, and sending is retried in the background. This architecture is correct for a cabin with a poor connection.

**FR-1018 (MUST)** — Send to **the party's own email address** from the party master, not to a single global recipient as today (AS-IS §A8.5). Optionally copy a site address.

**FR-1019 (MUST)** — Bounded retry: configurable maximum attempts with exponential backoff, then a **dead-letter state** visible to the Admin. Today a permanently failing message is retried every five minutes forever (D23).

**FR-1020 (MUST)** — A visible queue status, so an Admin can see what is unsent and why.

---

## 11. Reports

### 11.1 What is wrong today

A single flat grid with eight single-field equality filters, no grouping, no subtotals, no on-screen totals, no record count, no partial search, no status filter — and a data path that re-opens every ticket's Excel file, twice per generate (AS-IS §A8.1, D5). Tickets whose PDF failed are invisible (D6); so is anything with an unparseable date. One of the eight report types can never return a row (D2).

### 11.2 Common requirements

**FR-1100 (MUST)** — Every report runs against the ticket store directly. Never by reading per-ticket files.

**FR-1101 (MUST)** — Every report supports **combined filters** applied together, not one dimension at a time: date range, party, vehicle, product, material, movement, load/unload, payment mode, ticket type, status, and operator.

**FR-1102 (MUST)** — Text filters support **contains** matching as well as exact. Today only exact, case-insensitive equality is available, so an operator who cannot recall a party's exact spelling cannot find their tickets.

**FR-1103 (MUST)** — A **status filter** that defaults to excluding CANCELLED and VOIDED tickets from operational reports, with an explicit option to include them.

**FR-1104 (MUST)** — Every report displays a **record count** and **column totals on screen**, not only in an export.

**FR-1105 (MUST)** — Cancelled and voided tickets are **excluded from all totals** wherever they are shown.

**FR-1106 (MUST)** — Column sorting by clicking a header.

**FR-1107 (MUST)** — Double-clicking a row opens that ticket, with the option to reprint.

**FR-1108 (MUST)** — Reports reflect tickets saved since the window was opened; the data set refreshes on generate. Today it is loaded once at construction and never refreshed (D5), and the report-type selector has no change binding at all, so choosing a type leaves the value list stale (D19).

**FR-1109 (MUST)** — Date handling must be unambiguous: dates are stored as dates, not as formatted strings, so no report can silently drop a ticket because its date would not parse (AS-IS §A8.1).

**FR-1110 (MUST)** — Store date and time such that a **Time column actually shows a time**. Today it is permanently blank in the grid, the Excel export and the PDF, because the writer never emits it (D8).

### 11.3 Report catalogue

**FR-1111 (MUST) — Ticket register.** Every ticket in the range, one row each, all key fields. Replaces today's "All Bills". Filters per FR-1101.

**FR-1112 (MUST) — Day-end / shift summary.** The report the owner uses to reconcile cash and hand over a shift:

- Vehicle count, split by ticket type
- Total net tonnage
- Total weighment charges, with GST shown separately
- Split by payment mode: cash, credit, UPI, card
- Total goods value where applicable
- Count of cancelled and voided tickets
- Count of manual weight overrides
- Per-operator breakdown
- Opening and closing ticket number

**FR-1113 (MUST) — Party summary.** Grouped by party, with per-party subtotals for ticket count, net tonnage, charges and goods value, and a grand total. Expandable to the underlying tickets.

**FR-1114 (MUST) — Material and product summary.** Same shape, grouped by material or product.

**FR-1115 (MUST) — Vehicle summary.** Same shape, grouped by vehicle, plus average net weight per vehicle — which is what reveals a stale stored tare.

**FR-1116 (MUST) — Open tickets and ageing.** Every PENDING ticket with its age, bucketed (under 4 h, 4–12 h, 12–24 h, over 24 h), with stale tickets flagged. Satisfies FR-405.

**FR-1117 (MUST) — Audit and exception report.** Filterable by event type, user and date range. Covers cancellations, voids, manual weight overrides, unstable captures, reprints, rate overrides, credit-limit overrides, stored-tare changes, master changes, settings changes, user management, logins and failed logins, and data resets. Each row shows who, what, when, the reason and the old → new values.

**FR-1118 (MUST) — Party outstanding and statement.** Per FR-1012.

**FR-1119 (SHOULD) — Load/empty analysis.** Using the `is_empty_movement` product flag (FR-909) rather than today's string match, which cannot work at all (D2).

### 11.4 Export and printing

**FR-1120 (MUST)** — Every report exports to **Excel, PDF and CSV**. CSV does not exist today.

**FR-1121 (MUST)** — Every report has a **Print** button. Today printing a report means exporting a PDF and printing it yourself from a viewer (AS-IS §A8.3).

**FR-1122 (MUST)** — Report PDFs carry the **company header, GSTIN, report title, filter criteria, page numbers and a printed-on timestamp**. Today they carry only a title and a date range (AS-IS §A8.2).

**FR-1123 (MUST)** — Totals appear in **every** output: on screen, in Excel and in the PDF. Today only Excel has them — and they are written to hard-coded column indices, so the charges total lands in the Net Weight column (D7).

**FR-1124 (MUST)** — Export filenames follow a consistent convention across formats, with a remembered export folder. Today Excel suggests a filename and PDF does not (AS-IS §A8.2).

**FR-1125 (MUST)** — Report PDF cells **wrap**; long party names must not overflow or be clipped, and the table must fit the page width.

---

## 12. Corrections, cancellation and audit

### 12.1 The policy

**BR-1200 (MUST)** — A saved ticket is **never edited and never deleted**. A ticket that is wrong is **cancelled with a reason** and, where needed, replaced by a new ticket that references it.

This is the confirmed decision. The rationale: a weighment slip is a commercial document the customer already holds. Silently changing or deleting it destroys the only record of what was agreed. Today the sole remedy is deleting an entire bill number from disk with no record of who did it (AS-IS §A7, D9).

### 12.2 Cancellation

**FR-1200 (MUST)** — A **Supervisor or Admin** may cancel a COMPLETED ticket. Operators may not.

**FR-1201 (MUST)** — Cancellation requires a **mandatory reason**, selected from a configurable list with a free-text note. Suggested default reasons: wrong party, wrong vehicle, wrong material, weight error, duplicate ticket, customer cancelled, test ticket.

**FR-1202 (MUST)** — A cancelled ticket **remains visible** in all searches and in the ticket register, clearly marked CANCELLED, showing the reason, who cancelled it and when.

**FR-1203 (MUST)** — A cancelled ticket is **excluded from every total** — tonnage, charges, GST, goods value, vehicle count — in every report.

**FR-1204 (MUST)** — Its ticket number is **not reused** (BR-401).

**FR-1205 (MUST)** — A credit ticket's cancellation reverses its ledger effect as a visible entry (FR-1013).

**FR-1206 (SHOULD)** — When creating a replacement ticket, the operator can link it to the cancelled ticket; each then shows a reference to the other.

**FR-1207 (SHOULD)** — A configurable cancellation window (default: the same financial year) beyond which cancellation requires Admin rather than Supervisor authority.

### 12.3 Voiding a pending ticket

**FR-1208 (MUST)** — A Supervisor or Admin may **void** a PENDING ticket whose vehicle never returned, with a mandatory reason. Same visibility and exclusion rules as cancellation (FR-1202, FR-1203).

### 12.4 The audit log

**FR-1209 (MUST)** — The audit log is a **first-class, append-only record** — not an application log file. It is queryable, reportable (FR-1117), and cannot be edited or deleted from within the application at any role.

**FR-1210 (MUST)** — Every audit entry records: timestamp, **user name and role**, event type, the entity affected, a human-readable description, and old → new values where a change was made. Today's log records what happened but **never who did it** (AS-IS §A7).

**FR-1211 (MUST)** — Audited events, at minimum:

| Category | Events |
|---|---|
| Tickets | Created, completed, cancelled, voided, reprinted |
| Weights | Manual override (with reason and the live indicator reading at that moment), unstable capture |
| Money | Rate override, charge override outside bounds, credit-limit override, payment recorded |
| Masters | Party, vehicle or other master created, edited, deactivated; **stored tare set or changed** |
| Security | Login, failed login, logout, user created/edited/disabled, password changed or reset, permission change |
| System | Settings changed, licence activated or renewed, data reset, factory reset, backup taken, restore performed, migration run |

**FR-1212 (MUST)** — Audit entries are retained for a configurable period, default **7 years** (Indian statutory retention), and are included in backups.

**FR-1213 (SHOULD)** — The application log (diagnostics) remains separate from the audit log (business record). The diagnostics log is rotating and disposable; the audit log is not.

---

## 13. Settings and site configuration

### 13.1 Storage and safety

**FR-1300 (MUST)** — All mutable data — settings, database, photographs, backups, logs — lives **outside the installation directory**, under `%PROGRAMDATA%` or `%LOCALAPPDATA%`. Today live state is shipped inside `_internal\data` (D13), so the product needs write access under `Program Files` and loses the customer's configuration on every reinstall.

**FR-1301 (MUST)** — Secrets — SMTP password, camera passwords — are **encrypted at rest**, using the Windows Data Protection API or an equivalent bound to the machine. Today they sit in cleartext in a world-readable JSON file (D14).

**FR-1302 (MUST)** — Missing settings keys **fall back to documented defaults**. Today the default set is used only when the file is entirely absent, so a partial file degrades invisibly (D12) — exactly what happens after a factory reset, which writes `{}`.

**FR-1303 (MUST)** — Settings changes are audited (FR-1211).

**FR-1304 (SHOULD)** — Settings export and import, so a support engineer can replicate a working configuration or restore one over the phone.

### 13.2 Setting groups

| Group | Settings |
|---|---|
| **Company** | Name, address, phone, email, GSTIN, owner, logo, site prefix for ticket numbers |
| **Weighbridge** | Rated capacity, minimum ticketable weight, weight range min/max, unit (kg) |
| **Indicator** | COM port, baud, data bits, parity, stop bits, flow control, stability tolerance, stability hold duration, offline timeout, simulator mode |
| **Cameras** | Enable, per-camera source (index or URL), IP, user, password, auto-capture on save, image quality, retention period |
| **Printing** | Printer type, layout per type, target printer per layout, copy count, font size, reprint limit |
| **Ticket numbering** | Prefix, financial-year component on/off, FY start month, padding width, separator |
| **Charges and tax** | Goods trading on/off, default weighment charge, charge bounds, rate card, GST on/off, GST rate, inclusive/exclusive, CGST+SGST or IGST |
| **Mandatory fields** | Per-field mandatory flags (FR-600) |
| **Masters policy** | Auto-create on/off per master, minimum role permitted to auto-create |
| **Pending tickets** | Stale threshold, start-up notification on/off |
| **Email** | Enable, SMTP host, port, TLS mode, sender, password, site copy address, max retries, retry backoff |
| **Backup** | Enable, schedule, local path, secondary path, retention count, verify-on-write |
| **Users** | Password policy, lockout threshold, session timeout |
| **Licence** | Read-only status, activation and renewal actions |

**FR-1305 (MUST)** — Settings that are needed in the field but absent from the current dialog must be exposed: the ticket number, every password, and the camera preview size (AS-IS §A6).

---

## 14. Users, authentication and sessions

**FR-1400 (MUST)** — Admin manages user accounts: create, edit, disable, reset password. Users are never hard-deleted while audit entries reference them.

**FR-1401 (MUST)** — Passwords are stored using a **salted, iterated key derivation function** — Argon2id, scrypt, or PBKDF2 with a work factor appropriate to 2026 hardware. Bare unsalted SHA-256 (D14) is not acceptable.

**FR-1402 (MUST)** — **Never silently reset a password.** Today, any stored hash that is not exactly 64 characters triggers a silent reset to the shipped factory default (D15) — a takeover hazard on a machine whose default password is printed in the manual.

**FR-1403 (MUST)** — Configurable password policy: minimum length (default 8), and a forced change of the default Admin password on first run.

**FR-1404 (MUST)** — Account lockout after a configurable number of failed attempts (default 5), for a configurable period. Every failed attempt is audited. Today there is no lockout and no record of failures (AS-IS §A7.1).

**FR-1405 (MUST)** — The logged-in user's name and role are visible on screen at all times, and recorded on every ticket they save.

**FR-1406 (SHOULD)** — Configurable idle session timeout (default 30 minutes) requiring re-authentication — the cabin is often left unattended.

**FR-1407 (SHOULD)** — A **shift** concept: a user opens a shift at the start and closes it at the end, producing the day-end summary (FR-1112) scoped to that shift. This is what cabin staff actually need in order to hand over cash.

**FR-1408 (MUST)** — A fast **switch user** action that does not require restarting the application. Today the login window runs its own event loop on a root window that is subsequently destroyed, so switching users means a restart.

---

## 15. Licensing and activation

The current licensing model is sound in shape — offline, RSA-signed, node-locked (AS-IS §A7.3, K7) — and hostile in execution. Keep the shape; fix the execution.

### 15.1 Keep

**FR-1500 (MUST)** — Offline verification only. No internet dependency at launch, ever. A cabin with no connectivity must still start.

**FR-1501 (MUST)** — Licence file signed with **RSA-2048, PKCS#1 v1.5, SHA-256**, verified against a public key embedded in the application. Signing keys stay with the vendor.

**FR-1502 (MUST)** — Node-locked to a hardware fingerprint.

**FR-1503 (MUST)** — Keep the HWID reveal for support (Ctrl+Shift+H today, AS-IS K8), but make it **discoverable** — a visible "Licence information" screen showing the Machine ID with a Copy button, so a support engineer need not know a hidden key chord.

### 15.2 Fix

**FR-1504 (MUST)** — **Composite HWID that survives an OS reinstall.** Today the fingerprint is solely the Windows `MachineGuid`, which changes on reinstall and silently bricks a paying customer's installation (AS-IS §A7.3). Derive the fingerprint from several stable identifiers — motherboard serial, primary disk serial, MAC address, machine GUID — and accept a licence when a configurable majority still match. Record which components matched, for support diagnosis.

**FR-1505 (MUST)** — **Trial mode.** A time-limited (default 30-day) or ticket-limited evaluation with no licence file, clearly marked throughout the UI and on every printed slip. Without this the product cannot be demonstrated to a prospect.

**FR-1506 (MUST)** — **Advance expiry warning.** From a configurable window before expiry (default 30 days), show a dismissible notice on each launch stating the days remaining and how to renew. Today a licence expires with no prior warning at all.

**FR-1507 (MUST)** — **Grace period.** For a configurable period after expiry (default 14 days) the application continues to run fully, with an escalating notice. A weighbridge cannot stop trading because an AMC invoice is in the post.

**FR-1508 (MUST)** — **Remove the piracy accusation for ordinary expiry.** Today a paying customer whose AMC lapsed, or whose Windows was reinstalled, is shown "PIRATED COPY DETECTED" (AS-IS §A7.3). Distinguish the cases and word each appropriately:

| Condition | Message |
|---|---|
| Licence expired, within grace | "Your maintenance period ended on *date*. Please renew — contact *support*." Full function. |
| Licence expired, past grace | "Your maintenance period ended on *date*. Renew to continue." Read-only mode (FR-1510). |
| HWID mismatch | "This licence is registered to different hardware. If you have reinstalled Windows or changed this PC, contact support to re-activate. Your Machine ID is *X*." |
| File missing or signature invalid | "A valid licence was not found. Contact support with Machine ID *X*." |

**FR-1509 (MUST)** — Where the application must exit, it exits **deterministically** — not only when the user closes a modal, as today, where the dialog can simply be left open indefinitely.

**FR-1510 (SHOULD)** — Past the grace period, degrade to **read-only** rather than refusing to launch: existing tickets can be viewed, reported on and reprinted, but no new weighment can be saved. This protects the customer's access to their own records and is far easier to defend commercially.

**FR-1511 (MUST)** — **Self-service re-activation.** A screen that shows the new Machine ID, lets the user paste a replacement licence file or key, validates it immediately, and reports either success or the precise reason for failure.

**FR-1512 (MUST)** — **AMC renewal.** The licence carries a maintenance expiry that is renewed by issuing a replacement licence. The licence screen shows customer name, licence type, maintenance expiry, days remaining and Machine ID — everything a support call needs.

**FR-1513 (SHOULD)** — A small vendor-side **key generator** utility: enter customer name, Machine ID, expiry and edition; produce a signed licence file. This exists implicitly today but must become a maintained tool, since issuing licences is now a routine business process.

**FR-1514 (MAY)** — Feature tiers in the licence payload (for example Basic without cameras, Standard, Pro with accounting export), enforced at runtime. Not requested for this release, but the licence format should carry an edition field so tiers can be introduced later without a format change.

---

## 16. Data, storage and integrity

### 16.1 The store

**FR-1600 (MUST)** — A single **embedded relational database** file. Per-record spreadsheet files as the primary store (AS-IS §A2) cannot support querying, reporting, integrity or concurrency.

**FR-1601 (MUST)** — Referential integrity enforced by the database: a ticket's party, vehicle, product, material and operator are foreign keys.

**FR-1602 (MUST)** — Indexed at minimum on ticket number, vehicle number, party, ticket date and status. Reports must not table-scan.

**FR-1603 (MUST)** — Monetary values stored as exact decimals, never as binary floating point.

**FR-1604 (MUST)** — Dates and times stored as date/time types, never as formatted strings (FR-1109).

### 16.2 Entities

```
users             id, username, full_name, role, password_hash, active, created_at

tickets           id, ticket_number, legacy_ticket_number, type, status,
                  vehicle_id, party_id, product_id, material_id, container,
                  movement, load_unload, load_location_id, unload_location_id,
                  transporter, driver_name, driver_licence,
                  first_weight, first_weight_at,
                  second_weight, second_weight_at,
                  stored_tare_used, stored_tare_value,
                  net_weight, gross_tare_identity,
                  rate_per_tonne, goods_value,
                  weighment_charge, gst_rate, gst_amount, total_payable, payment_mode,
                  operator_id, manual_weight_flag, unstable_capture_flag, simulated_flag,
                  reprint_count, cancelled_at, cancelled_by, cancellation_reason,
                  remarks, created_at, updated_at

ticket_photos     id, ticket_id, camera_no, file_path, captured_at

parties           id, code, name, gstin, address, contact, phone, email,
                  payment_terms, credit_limit, default_rate, active

vehicles          id, number, type, stored_tare, tare_captured_at, tare_valid_until,
                  default_transporter, default_party_id, active

products          id, code, name, default_rate, gst_rate, is_empty_movement, active
materials         id, code, name, default_rate, active
containers        id, code, active
locations         id, code, name, kind (LOADING|UNLOADING), active

payments          id, party_id, amount, mode, reference, received_at, received_by

audit_log         id, occurred_at, user_id, user_name, user_role, event_type,
                  entity_type, entity_id, description, old_value, new_value, reason

settings          key, value, updated_at, updated_by
licence_state     hwid_components, last_verified_at, warning_shown_at
```

### 16.3 Integrity

**FR-1605 (MUST)** — All writes are transactional. A ticket, its photographs, its ledger effect and its audit entry commit together or not at all. Apply the same write discipline the current software already gets right for its JSON files — write to a temporary file, then atomically replace (AS-IS K3).

**FR-1606 (MUST)** — **Corruption is never handled silently.** Today a corrupt file is renamed `.corrupt` and replaced with defaults, with no warning (D11) — silent data loss. The rebuild must detect corruption, refuse to start with a clear message naming the problem and the most recent good backup, and offer restore.

**FR-1607 (MUST)** — **Relative paths** for photographs and generated documents, resolved against a configured data root. Today absolute paths are stored, so moving the data folder breaks reprint and all reporting (D10).

**FR-1608 (MUST)** — Deletion of any file belonging to a ticket must resolve the configured storage location, not a hard-coded one. Today deletion looks in `<data_dir>/bills` while saving honours a configurable `bills_dir`, so deletion silently fails whenever the folder has been relocated (D9).

**FR-1609 (SHOULD)** — An integrity check on start-up: ticket count against the number sequence, orphaned photographs, parties referenced but missing. Report findings to the Admin without blocking normal use.

### 16.4 Data reset

**FR-1610 (MUST)** — Keep the current safeguards (AS-IS K4, K5): a mandatory backup before any destructive reset, **the reset aborts if the backup fails**, and factory reset requires two-step confirmation — a password plus typing a confirmation phrase verbatim.

**FR-1611 (MUST)** — Data reset is **Admin-only**. Today the partial-reset menu entry, which can delete bills, is open to every role (AS-IS §A7.2).

**FR-1612 (MUST)** — Every reset is audited, recording what was reset and where the backup was written.

---

## 17. Backup and recovery

Today there is **no working automatic backup at all** — the backup module is dead code that would raise `NameError` if invoked (D17). The only backups are the pre-wipe copies taken before a reset. In practice the product has been relying on the project folder happening to sit inside OneDrive.

**FR-1700 (MUST)** — **Scheduled automatic backup**, enabled by default, with a configurable time (default 23:30) and frequency (default daily).

**FR-1701 (MUST)** — A backup is a **single verified archive** covering the database, settings (with secrets re-encrypted or excluded), photographs and the audit log.

**FR-1702 (MUST)** — Configurable **retention**: keep the last *N* backups (default 30) and prune older ones.

**FR-1703 (MUST)** — A **secondary backup target** — a second local path, a USB drive, or a network share — configurable per site. A backup that lives only on the failed disk is not a backup.

**FR-1704 (MUST)** — Each backup is **verified** after writing (archive integrity plus a database consistency check), and a failure raises a visible alert rather than failing quietly.

**FR-1705 (MUST)** — **Restore** from within the application: pick a backup, see its contents and date, confirm, restore. An untested restore path is not a backup strategy.

**FR-1706 (MUST)** — Backup status is visible: last successful backup, its location and size, with a prominent warning when the last success is older than a configurable threshold (default 48 hours).

**FR-1707 (SHOULD)** — A manual **Backup now** action, for use before an upgrade or a reset.

**FR-1708 (MAY)** — An optional cloud backup target. Deferred — the deployment is offline by design.

---

## 18. Migration from the current software

Migrating the customer's existing weighment history is a confirmed requirement.

### 18.1 Sources

| Source | Contains |
|---|---|
| `data/bill_index.json` | One entry per **save**, so two entries per completed two-visit ticket |
| `data/bills/**/Bill_*.xlsx` | The authoritative per-ticket field values, as a vertical key/value sheet |
| `data/bills/**/Bill_*.pdf` | The historical slips as printed |
| `data/first_weight_sessions.json` | Pending first weights |
| `data/masters.json` | Seven lists of bare uppercase strings |
| `data/vehicle_last.json` | Last-used details per vehicle |
| `data/photos/*.jpg` | Camera images, linked only by filename convention |
| `data/settings.json` | Company details and configuration |

### 18.2 Required handling

**FR-1800 (MUST)** — **Collapse the two-records-per-ticket design.** Group `bill_index.json` entries by `bill_no`; where a PENDING and a COMPLETED entry share a number, they are **one ticket**. Take the first weight and its timestamp from the PENDING record and everything else from the COMPLETED record. A number with only a PENDING record migrates as a pending (or, at the owner's choice, voided) ticket.

**FR-1801 (MUST)** — Handle the **`weight` vs `net_weight` key split**. `gui.py` writes the net weight under `weight`; `bill_manager` reads `net_weight` with `weight` as a fallback. The migration must accept either and verify the result against `|second − first|`, reporting any discrepancy rather than silently preferring one.

**FR-1802 (MUST)** — **Migrate tickets whose `pdf` is `null`.** These are invisible to the current reports (D6) but their `.xlsx` exists and holds valid data. They must not be lost a second time.

**FR-1803 (MUST)** — **Do not drop tickets with unparseable dates.** Today any ticket whose date string will not parse silently vanishes from date-filtered reports (AS-IS §A8.1). The migration must attempt every known format, and where none succeeds, import the ticket with a flagged date for manual correction — never discard it.

**FR-1804 (MUST)** — **Resolve the historical `Time` gap.** The per-ticket Excel has no `Time` row (D8); the time is embedded in the combined `Date` value. Split it into proper date and time fields during migration.

**FR-1805 (MUST)** — **Re-link photographs** by parsing the `bill_<no>_cam<n>_<timestamp>.jpg` convention and writing proper `ticket_photos` rows (FR-816).

**FR-1806 (MUST)** — **Convert absolute paths to relative** (FR-1607), and report any referenced file that no longer exists rather than failing the run.

**FR-1807 (MUST)** — **Preserve the original ticket number** as `legacy_ticket_number` (FR-708), searchable and shown on reprints of historical tickets.

**FR-1808 (MUST)** — **Promote masters to entities.** Each uppercase string becomes a record with a generated code, name and active flag. Merge values differing only by whitespace, reporting each merge. Seed vehicle and party defaults from `vehicle_last.json` where available.

**FR-1809 (MUST)** — **Migrate settings**, mapping old keys to new, carrying over company details, hardware configuration and layout choice. Dead keys (`font_size`, `preview_*_inch`, `manual_weight_enabled`, `thermal_layout`, `dot_layout`) are reported and dropped. Old password hashes are **not** carried over — named accounts are created fresh (§14), and the Admin sets passwords on first run.

**FR-1810 (MUST)** — **Migrate pending sessions** from `first_weight_sessions.json` as PENDING tickets. Note that the current code coerces a non-integer first weight to `0` (AS-IS §A2.3) — flag any pending session with a zero first weight for manual review rather than importing a false zero. The reader must also accept both on-disk shapes of this file: factory reset writes a bare array while every other code path writes `{"sessions": [...]}` (D20).

**FR-1811 (MUST)** — Accept the current `bills_subfolder_mode` layouts (`none`, `monthly`, `yearly`) when locating ticket files.

### 18.3 Process

**FR-1812 (MUST)** — Migration is a **separate, explicitly invoked tool**, not something that happens silently on first launch.

**FR-1813 (MUST)** — A **dry-run mode** that reads everything, validates and reports, but writes nothing.

**FR-1814 (MUST)** — A **reconciliation report**: tickets found, migrated, skipped and flagged; totals for ticket count, net tonnage and charges **compared before and after**, with any difference itemised. The owner signs this off before go-live.

**FR-1815 (MUST)** — Migration never modifies the source data. It reads only.

**FR-1816 (MUST)** — Migration is **idempotent and rollback-safe**: it can be re-run after a correction, and the target can be reset to empty without touching the source.

**FR-1817 (SHOULD)** — Historical slips are also **archived as-is**, so the exact PDF a customer was originally given can still be produced even if the regenerated slip differs in some detail.

---

## 19. Non-functional requirements

### 19.1 Performance

| Ref | Requirement |
|---|---|
| **NFR-100 (MUST)** | Live weight display updates within **200 ms** of a reading arriving from the indicator. |
| **NFR-101 (MUST)** | Save a ticket, including photograph capture, within **2 seconds**. |
| **NFR-102 (MUST)** | Generate a slip and submit it to the printer within **3 seconds** of save. |
| **NFR-103 (MUST)** | Any report over **100,000 tickets** returns within **5 seconds**. The current design cannot manage a few hundred (D5). |
| **NFR-104 (MUST)** | Application start to usable form within **5 seconds**. |
| **NFR-105 (MUST)** | Type-ahead suggestions appear within **100 ms** on a master list of 10,000 entries. |

### 19.2 Reliability

| Ref | Requirement |
|---|---|
| **NFR-200 (MUST)** | The application runs unattended for **30 days** without restart, without leaking threads, handles or memory. Defect D1 makes the current build leak both a thread and a COM handle every six seconds. |
| **NFR-201 (MUST)** | A camera, printer, network or indicator failure must never crash the application or lose an in-progress ticket. |
| **NFR-202 (MUST)** | A power loss mid-save must leave the store consistent — either the ticket is saved completely or not at all. |
| **NFR-203 (MUST)** | No unhandled exception may reach the user as a stack trace. Errors are reported in business language with a reference the log can be searched by. |

### 19.3 Cabin ergonomics

The cabin is noisy, often poorly lit, the operator may be standing, and a queue of trucks is waiting. Keep what the current app gets right (AS-IS K9–K12).

| Ref | Requirement |
|---|---|
| **NFR-300 (MUST)** | Live weight displayed at approximately **60 pt**, readable across the cabin. Keep (AS-IS K10). |
| **NFR-301 (MUST)** | Weight entry fields at approximately **26 pt bold**. Keep. |
| **NFR-302 (MUST)** | **Enter advances to the next field** throughout. Keep. |
| **NFR-303 (MUST)** | **Keyboard shortcuts** for Capture First, Capture Second, Save, Clear, Reprint and Open Tickets. These are mouse-only today — a real throughput problem. Function keys, labelled on the buttons. |
| **NFR-304 (MUST)** | Works at 1366×768 and above, and at 125% and 150% Windows scaling. |
| **NFR-305 (MUST)** | The manual-override gesture must be **discoverable**. Today it is clicking the live weight display — undocumented and unguessable. |
| **NFR-306 (SHOULD)** | Touch-friendly targets — many cabins use a touch monitor. |
| **NFR-307 (SHOULD)** | High-contrast display suitable for a sunlit cabin. |

### 19.4 Security

| Ref | Requirement |
|---|---|
| **NFR-400 (MUST)** | No secret stored in cleartext (FR-1301). |
| **NFR-401 (MUST)** | Passwords via a salted KDF (FR-1401). |
| **NFR-402 (MUST)** | No hard-coded credential in the shipped binary, other than the licence **public** key. |
| **NFR-403 (MUST)** | The default Admin password must be changed on first run (FR-1403). |
| **NFR-404 (SHOULD)** | The database file is encrypted at rest, or the data directory is ACL-restricted to the application and Administrators. |

### 19.5 Platform and packaging

| Ref | Requirement |
|---|---|
| **NFR-500 (MUST)** | Windows 10 and 11, 64-bit. |
| **NFR-501 (MUST)** | A proper **installer** that places the program under Program Files and mutable data under ProgramData (FR-1300), registers an uninstaller, and creates shortcuts. The packaged build must be smoke-tested feature by feature: the current build omits a dependency from its bundle, so the Reports window can fail in the frozen build while the rest of the app works (D30). |
| **NFR-502 (MUST)** | Upgrading preserves all data, settings and the licence. Upgrade must be tested, not assumed. |
| **NFR-503 (MUST)** | No dependency whose licence prevents commercial redistribution. Record the full dependency list with licences. |
| **NFR-504 (SHOULD)** | Installed footprint under 300 MB. The current build ships both `opencv-python` and `opencv-contrib-python` — about 150 MB of pure waste (D22). |
| **NFR-505 (SHOULD)** | Signed installer and executable, so Windows SmartScreen does not warn a new customer on first install. |

### 19.6 Maintainability

| Ref | Requirement |
|---|---|
| **NFR-600 (MUST)** | **Source control from commit one.** The absence of it is the root cause of most of the defect register. |
| **NFR-601 (MUST)** | Business logic separated from UI, and from hardware I/O, so each is testable without the others. The current 125 KB `gui.py` mixes all three. |
| **NFR-602 (MUST)** | Automated tests for every calculation rule in §4.9 and §10.3, the serial parser against recorded indicator output, ticket numbering, and the migration. |
| **NFR-603 (MUST)** | No dead code in the shipped build, and no unreachable or duplicated definitions. The current build ships a module with a hard syntax error (D16), two competing definitions of the same reset function where the surviving one references an undefined name (D18), and an entry point nested inside itself (D28). |
| **NFR-604 (MUST)** | A single resolution of the data directory, used everywhere. The current code reimplements it four times with inconsistent results (AS-IS §A2.1). |
| **NFR-605 (SHOULD)** | Every log message reaches a configured handler. `bill_manager`'s logger has none, so every exception it raises — including index-write failures — goes nowhere (D21). |

### 19.7 Supportability

| Ref | Requirement |
|---|---|
| **NFR-700 (MUST)** | A **diagnostics bundle** action that collects logs, settings with secrets redacted, licence status, hardware state and version into one file the customer can email to support. |
| **NFR-701 (MUST)** | The version number is visible in the UI and recorded in the log on every start. |
| **NFR-702 (MUST)** | Rate-limited logging so a persistent fault does not bury everything else. The current log is 98.5% one repeated error (D1). |
| **NFR-703 (SHOULD)** | A hardware diagnostics screen: indicator status with raw byte view, camera status with preview, printer test page, database and backup status, licence status. One screen a support engineer can walk a customer through over the phone. |

---

## 20. Acceptance criteria

Each scenario must pass before release.

### 20.1 Weighment

| # | Scenario | Expected |
|---|---|---|
| A1 | Two-visit weighment, in and out | Ticket completes with one number, correct net, slip prints, pending record cleared |
| A2 | Second visit restores the first visit's details | **All** entered fields return, not just three (FR-400) |
| A3 | Vehicle with two pending tickets | Chooser lists both with material and age; selection restores the right one |
| A4 | Stored tare weighment | Net = gross − tare; slip states the stored tare was used and when it was captured |
| A5 | Stored tare past its validity date | Not offered; operator told why |
| A6 | Gross ≤ stored tare | Save rejected with a clear message |
| A7 | Single visit, both weights entered | Saves as COMPLETED (this is impossible today — D3) |
| A8 | Weigh-only ticket | Saves with a charge and no net weight; counted in revenue and vehicle count, excluded from tonnage |
| A9 | Equal first and second weight | Save rejected |
| A10 | Pending ticket older than the stale threshold | Flagged in Open Tickets; Supervisor can void it with a reason |
| A11 | Operator attempts to void a pending ticket | Refused; Supervisor authorisation offered |

### 20.2 Weight acquisition

| # | Scenario | Expected |
|---|---|---|
| B1 | Each of the four serial framings, replayed from recorded output | All parse correctly (FR-503) |
| B2 | Indicator sends `ST,GS,1234KG` | Parses to 1234 |
| B3 | Reading unstable | Capture buttons disabled; state shows IN MOTION |
| B4 | Reading stabilises | Capture enabled within the configured hold duration; state shows STABLE |
| B5 | Indicator cable unplugged | OFFLINE alarm visible within the configured timeout; capture disabled |
| B6 | Cable reconnected | Reconnects with backoff; alarm clears; no thread or handle leak (FR-525) |
| B7 | Reading above rated capacity | Overload warning shown |
| B8 | Operator attempts manual entry | Refused; Supervisor authorisation required |
| B9 | Supervisor authorises manual entry | Reason mandatory; audit records authoriser, reason, value and the live reading at that moment; slip marked |
| B10 | 30-day unattended soak with the simulator | No leak, no crash, log volume proportionate (NFR-200) |

### 20.3 Printing

| # | Scenario | Expected |
|---|---|---|
| C1 | All eight layouts, overlaid against the current output | Field positions within 2 pt; fonts and wrap points identical (FR-800) |
| C2 | Physical print on laser, 80 mm thermal and dot matrix | Matches the current slips |
| C3 | First reprint | Counter increments; audit record written |
| C4 | Second reprint | Slip marked REPRINT with sequence and timestamp |
| C5 | Reprint of a cancelled ticket | Slip marked CANCELLED with the reason |
| C6 | Reprint of a ticket whose original PDF is missing | Regenerates from stored data and prints (FR-814) |
| C7 | Camera capture fails | Operator is told; ticket still saves |

### 20.4 Money

| # | Scenario | Expected |
|---|---|---|
| D1 | Non-numeric weighment charge | Save rejected (FR-409) |
| D2 | GST exclusive, 18% on ₹200 | Taxable 200.00, GST 36.00, total 236.00; CGST 18.00 + SGST 18.00 shown separately |
| D3 | GST inclusive, 18% on ₹236 | Taxable 200.00, GST 36.00, total 236.00 |
| D4 | Credit ticket for a cash-terms party | Refused |
| D5 | Credit ticket exceeding the credit limit | Warned with the balance; Supervisor may authorise; authorisation audited |
| D6 | Payment recorded | Balance reduces; receipt prints; statement reconciles |
| D7 | Credit ticket cancelled | Balance reversal appears as a visible ledger entry |
| D8 | Tally export then re-export of the same range | Second attempt warns about double-posting |

### 20.5 Reports and audit

| # | Scenario | Expected |
|---|---|---|
| E1 | 100,000 tickets, any report | Returns within 5 seconds (NFR-103) |
| E2 | Combined filters: party + material + date range | All applied together (FR-1101) |
| E3 | Partial party name | Contains-match returns results (FR-1102) |
| E4 | Day-end summary against a hand-counted shift | Every figure agrees |
| E5 | Cancelled ticket | Visible and marked; excluded from every total |
| E6 | Party summary | Per-party subtotals and a grand total, on screen and in all three export formats |
| E7 | Totals in Excel | Correct column; charges total not in the Net Weight column (D7) |
| E8 | Time column | Shows an actual time (D8) |
| E9 | Audit report | Every event in FR-1211 is present with the user's name |
| E10 | Report PDF with a long party name | Wraps; no clipping; fits the page |

### 20.6 Platform

| # | Scenario | Expected |
|---|---|---|
| F1 | Install under Program Files as a standard user | Works; data under ProgramData (FR-1300) |
| F2 | Reinstall over an existing install | Data, settings and licence preserved (NFR-502) |
| F3 | Licence 20 days from expiry | Advance warning shown |
| F4 | Licence expired, within grace | Full function with escalating notice; no piracy accusation (FR-1508) |
| F5 | Windows reinstalled, HWID partially changed | Starts, or gives clear re-activation guidance with the Machine ID (FR-1504) |
| F6 | Replacement licence pasted in | Validates and activates immediately |
| F7 | Scheduled backup | Archive written to both targets, verified, retention applied |
| F8 | Restore from backup | Full data recovery verified against the reconciliation figures |
| F9 | Database file corrupted deliberately | Clear message naming the last good backup; no silent reset to defaults (D11) |
| F10 | Migration dry run on the customer's live data | Reconciliation report balances; no source data modified |

---

## 21. Out of scope

Recorded deliberately so nothing is assumed, and so a future roadmap has a starting point.

| Item | Why it is out | Revisit when |
|---|---|---|
| Cloud or multi-site consolidation | Deployment is a single offline PC by decision | The owner operates several sites, or customers ask for remote dashboards |
| Web or mobile access | Follows from the above | With cloud |
| RFID or smart-card vehicle identification | Hardware scope is unchanged | Customers want unattended lanes |
| ANPR / number-plate recognition | As above | As above |
| Boom barrier, traffic lights, unmanned kiosk | As above | As above |
| SMS or WhatsApp ticket delivery | Email only in this release | Customers ask, and a gateway cost is agreed |
| Public REST API or third-party integration | No external consumers | An ERP integration is sold |
| Multi-currency, multi-language | Single market, single language | Export markets |
| Full double-entry accounting | Tally export plus a party ledger is sufficient | The owner outgrows Tally |
| Weighbridge calibration management | Handled by the scale vendor | Customers ask for calibration-due reminders |
| Biometric login | Password accounts are sufficient | — |

---

## 22. Open questions and assumptions

Each carries an assumption so the developer is never blocked. Confirm with the owner and update this section as answers arrive.

| # | Question | Assumption taken |
|---|---|---|
| **OQ-1** | Exact GST treatment — is the weighment charge a service attracting 18% GST, and does the business issue tax invoices against its GSTIN? | 18% GST on the weighment charge, configurable; CGST+SGST for intra-state and IGST for inter-state; the slip is labelled Tax Invoice when GST is enabled. |
| **OQ-2** | Should goods value (rate × tonnes) appear on the customer's slip, or only in internal reports? Printing a goods value on a public weighbridge slip may be commercially sensitive. | Printed only when goods trading is enabled, and suppressible by a separate setting. |
| **OQ-3** | Zero / empty-platform check and capacity limits were not requested. Confirm they are genuinely unwanted. | Deferred, not dropped. Range and capacity limits are implemented (FR-511, FR-512); the empty-platform check and auto-zero are not. |
| **OQ-4** | Financial-year start month — April, for India? | April. Configurable. |
| **OQ-5** | Which Tally version and import format does the accountant use? | Tally XML. Confirm the flavour before building the exporter. |
| **OQ-6** | Should the second `A5_DOUBLE` slip be corrected to DUPLICATE COPY, given customers already receive two slips both saying ORIGINAL? | Correct it, subject to the owner's explicit sign-off (FR-809). |
| **OQ-7** | What happens to the existing `EMPTY` product convention — keep the product value, or move entirely to the new flag? | Keep the value for continuity, drive behaviour from the new `is_empty_movement` flag (FR-909). |
| **OQ-8** | Default weighment charge and the bounds within which an operator may vary it. | Both configurable with no shipped default; set during commissioning. |
| **OQ-9** | Is photograph retention subject to a policy — disk fills at roughly 2 images per ticket? | Configurable retention (default: keep indefinitely), with a disk-space warning. |
| **OQ-10** | Does any customer need more than two cameras? | Two, as today. The data model allows more. |
| **OQ-11** | Trial length and whether it should be time- or ticket-limited. | 30 days, time-limited. |
| **OQ-12** | Should past-grace behaviour be read-only or a hard stop? | Read-only (FR-1510) — easier to defend commercially. Confirm with the owner. |
| **OQ-13** | How many weighbridge sites are live today, and how much historical data exists at each? Migration effort and the reconciliation plan depend on it. | The sample data set is effectively empty (2 test tickets), so migration must be validated against a real customer extract before go-live. |

---

## Document control

| Version | Date | Change |
|---|---|---|
| 1.0 | 23 Dec 2026 | First issue. Derived from analysis of the existing software and decisions confirmed with the owner. |

**Next step:** technology-stack selection, to be agreed separately once this document is reviewed.
