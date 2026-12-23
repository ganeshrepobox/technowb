# Appendix A — As-Is Behaviour of the Current Weighbridge Software

**Status:** Reference document. Describes what the existing application *actually does* as of 23 December 2026.
**Purpose:** Baseline for data migration (§18 of REQUIREMENTS.md) and for print parity (PRINT-LAYOUTS.md). Also the defect register — nothing listed in §A9 below may be reproduced in the rebuild.

> This document is descriptive, not prescriptive. Where it describes a behaviour that should be **kept**, REQUIREMENTS.md says so explicitly. Where it describes a defect, REQUIREMENTS.md specifies the replacement. If the two documents disagree, **REQUIREMENTS.md wins**.

---

## A1. What the current system is

| Attribute | Value |
|---|---|
| Product name | Vishnu Weighbridge Software |
| Branded for | TECHNO SCALE WEIGHING SOLUTIONS, No 14 Jaya Nagar Annex, Korattur North, Chennai 600076 |
| Window title | `Vishnu Weighbridge Software` |
| Main banner | `PUBLIC WEIGHBRIDGE SOFTWARE` |
| Login banner | `VISHNU WEIGHBRIDGE SOFTWARE` |
| Language / runtime | Python 3.10, Tkinter / ttk |
| Packaging | PyInstaller one-folder, `console=False`, `upx=True`, icon `software-icon.ico` |
| Platform | Windows only (`winreg`, `os.startfile`, `ctypes.windll.shcore`) |
| Architecture | Single-process desktop app; `gui.py` is ~125 KB and holds the UI, business logic, settings, login, email and camera orchestration |
| Persistence | JSON config/index files + one `.xlsx` and one `.pdf` per bill + JPEG photos. **No database.** |
| Source control | None. Versioned by copying the whole folder — three different source roots appear in a single week of logs. |

### A1.1 Live module map

Only these are actually imported and executed:

| Module | Role |
|---|---|
| `main.py` | DPI awareness, licence gate, then hands off to `gui.main()` |
| `gui.py` | Everything: `SettingsManager`, `MastersManager`, `LoginWindow`, `AutoCompleteCombobox`, `AppGUI` |
| `reports_window.py` | `ReportWindow` — reporting and export |
| `utils/bill_manager.py` | Bill persistence, all PDF layouts, resets |
| `utils/first_weight_sessions.py` | Pending first-weight store |
| `utils/weight_reader.py` | Serial weight indicator reader |
| `utils/ip_camera.py` | OpenCV camera capture |
| `utils/logger.py` | Rotating file log |
| `utils/hwid.py`, `utils/license.py`, `utils/piracy.py` | Licensing gate |

**Dead code shipped in the build** (not imported by anything): `utils/settings.py`, `utils/login.py`, `utils/customers.py`, `utils/camera.py`, `utils/backup.py`, `utils/path_utils.py`, and `CameraHandler` inside `gui.py`.

---

## A2. Data storage

### A2.1 File layout

```
WB/
  main.py, gui.py, reports_window.py
  license.dat
  logs/app.log, app.log.1 ... app.log.5
  data/
    settings.json                 all configuration, including secrets
    masters.json                  seven dropdown lists
    bill_index.json               flat array, one entry per SAVE (not per ticket)
    first_weight_sessions.json    pending first weighments
    pending_emails.json           outbound email retry queue
    vehicle_last.json             last-used details per vehicle (written, never read)
    bills/                        Bill_<no>_<ts>.xlsx + .pdf
    photos/                       bill_<no>_cam<1|2>_<ts>.jpg
  factory_backup/factory_reset_<ts>/data/...
  partial_backup/reset_selected_<ts>/data/...
```

Base-directory resolution is reimplemented four times with inconsistent results: `gui.py` uses `dirname(abspath(__file__))` with no frozen check; `bill_manager.py` and the dead `path_utils.py` check `sys.frozen` first — and `path_utils.get_base_dir()` resolves to `WB/utils`, not `WB`, which is probably why it was abandoned.

**Critical packaging defect:** the PyInstaller spec declares `datas = [('utils','utils'), ('data','data')]`, so `settings.json`, `bill_index.json` and `pending_emails.json` ship *inside* `_internal\data`. Live mutable state is therefore written into the install directory — requiring write access under `Program Files`, and being destroyed on reinstall.

### A2.2 `bill_index.json`

A JSON **array**. One entry is appended per `save_bill()` call — so a two-visit ticket produces **two entries sharing one bill number**.

| Field | Type | Notes |
|---|---|---|
| `id` | str | `"<bill_no>_<YYYYmmddHHMMSS%f>"`, e.g. `7_20261223120301123456`. The only genuinely unique key. |
| `bill_no` | str | Bare integer as a string |
| `date` | str | `"dd-MMM-yyyy hh:mm:ss AM/PM"` — date and time combined in one field |
| `customer` | str | UPPERCASE free text |
| `vehicle` | str | UPPERCASE free text |
| `product` | str | UPPERCASE free text |
| `material` | str | UPPERCASE free text |
| `movement` | str | Intended SALES/PURCHASE — **always `""`** |
| `load_unload` | str | **always `""`** |
| `first_weight` | float | kg |
| `second_weight` | float or `""` | `""` while PENDING |
| `net_weight` | number | Written by `gui.py` under the key `weight`, read by `bill_manager` as `bill.get("net_weight", bill.get("weight"))` — **both keys must be handled during migration** |
| `fare` | str | Weighment charge in rupees. **Free text, unvalidated** |
| `amount` | str | **always `"0"`** |
| `rate_per_ton` | str | **always `"0"`** |
| `payment_mode` | str | **always `""`** |
| `load_location` | str | **always `""`** |
| `unload_location` | str | **always `""`** |
| `container_no` | str | UPPERCASE free text |
| `status` | str | `PENDING` or `COMPLETED` |
| `pdf` | str or `null` | Absolute path. `null` when PDF generation failed — **such bills are invisible to all reports and cannot be reprinted** |

Photo paths are **not** recorded. The only durable link between a ticket and its camera images is the filename convention and the copies embedded in the PDF.

### A2.3 `first_weight_sessions.json`

`{"sessions": [ ... ]}`

| Field | Notes |
|---|---|
| `session_id` | `FW-YYYYmmdd-HHMMSS-<random 1000..9999>` |
| `vehicle_no` | `.strip().upper()` |
| `customer` | `.strip()` |
| `first_weight` | `int(x) if str(x).isdigit() else 0` — **a decimal or signed weight silently becomes 0** |
| `bill_no` | str or `null` |
| `captured_time` | `"YYYY-MM-DD HH:MM:SS"` (re-displayed as `"%d-%m-%Y %I:%M:%S %p"`) |
| `status` | `PENDING` or `CLOSED` |

Sessions **never expire**. Closed sessions accumulate forever.

### A2.4 `masters.json`

Seven parallel arrays of uppercase, de-duplicated strings: `customers`, `vehicles`, `products`, `materials`, `containers`, `loading_locations`, `unloading_locations`. No codes, no attributes, no addresses, no GST numbers, no per-vehicle tare, no per-product rate.

### A2.5 `pending_emails.json`

Array of `{status: "pending", bill: <full bill dict>, pdf_path: str|null, created_at: ISO8601}`.

### A2.6 `vehicle_last.json`

`{"<VEHICLE NO>": {customer, product, material, movement, load_location, unload_location, container_no, payment_mode, rate_per_ton}}` — written on every save, **never read back**. `_on_vehicle_change` states the policy deliberately: *"Deliberately does not auto-fill bill details from vehicle history. Each new transaction must use the details entered or selected by the operator."*

### A2.7 Per-bill Excel

Sheet name `Bill`. **Vertical key/value** — column A is the label, column B is the value. 17 rows in this exact order:

```
Bill No, Date, Customer, Vehicle, Transaction, Product, Material,
First Weight (kg), Second Weight (kg), Net Weight (kg),
Rate per Ton, Fare, Amount, Payment Mode,
Loading Location, Unloading Location, Container No
```

There is **no `Time` row**, which is why the report grid's `Time` column, the Excel export's `Time` column and the report PDF's `Date\nTime` second line are permanently blank.

### A2.8 File naming

`Bill_<bill_no>_<YYYYmmdd_HHMMSS>.xlsx` / `.pdf`, with `_1`, `_2`, … appended until both paths are free.

Folder resolution priority: explicit argument → `settings["bills_dir"]` (absolute used verbatim, relative joined to `data_dir`) → `<data_dir>/bills`. Subfolder mode from `settings["bills_subfolder_mode"]`: `monthly` → `%Y-%m`, `yearly` → `%Y`, anything else → flat.

### A2.9 Write and corruption handling

All JSON writes go to a `.tmp` file then `os.replace` — genuinely atomic, **keep this**. `gui.py`'s `save_json` skips `fsync` ("for speed"); `first_weight_sessions.py` does fsync.

On read, a corrupt JSON file is renamed `<path>.corrupt` and the default returned — **silent data loss, with no warning to the operator**.

---

## A3. Weighment behaviour

### A3.1 The two-visit model

1. **Capture 1st** requires a vehicle number (`"Enter vehicle number first."`). It sets First Weight to `str(int(current_weight))` — truncated, not rounded. If a PENDING session already exists for that vehicle it asks *"First weight already exists for this vehicle.\n\nCreate another first-weight transaction?"*; No aborts. **Capture 1st persists nothing.**
2. **Save Bill** writes the XLSX + PDF with `status: "PENDING"` and empty second/net weight, creates the first-weight session, and **increments `next_bill_no`**.
3. **Capture 2nd** is disabled unless the entered vehicle has ≥1 pending session. It restores three things from the chosen session: the first weight, the customer (if non-blank), and **the original bill number**. It sets `_selected_session_id`.
4. **Save Bill** again writes a second XLSX + PDF with `status: "COMPLETED"` reusing the same bill number, closes the session, and **does not** increment the counter.

### A3.2 Matching

Exact `strip().upper()` equality on vehicle number, AND `status == "PENDING"`. No fuzzy match, no partial plate, no time window, no customer/product corroboration, no shift or site scoping.

Multiple concurrent pending first weights per vehicle are **explicitly permitted** and disambiguated by an operator popup with columns `Customer | Bill No. | Captured Time | First Weight (kg)`.

### A3.3 Calculations

```python
net = abs(second_weight - first_weight)     # always positive
net = int(net)                              # truncated
amount = int(round((net_kg / 1000.0) * rate_per_ton))
```

- Unit is **kilograms** throughout; printed as `kg` / `KG`.
- Net is an absolute difference, so the system has **no gross/tare semantics** — nothing records which visit was the loaded one.
- Truncation (`int()`), not rounding, on first, second, net and the live display.
- Any parse failure silently yields net `"0"`.
- `amount` is always 0 because `rate_per_ton` has no input widget.

### A3.4 Save-time validation, in order

1. Vehicle blank → `"Vehicle number required"`
2. First weight blank → `"First weight required"` (**first weight is the only mandatory weight**)
3. If a second weight is present and `_selected_session_id` is absent → `"First weight not available.\nPlease select a valid pending first weight."` — **this is what blocks single-visit weighment**
4. If final and `net <= 0` → `"Invalid net weight"` (equal first and second weights are rejected)
5. If final and net is non-numeric → `"Invalid weight values"`
6. All seven master lists are auto-appended from whatever the operator typed

Pending (first-weight-only) tickets skip net validation entirely.

### A3.5 Stored tare

**Does not exist.** `_use_stored_first_weight_if_any()` is a bare `return`.

---

## A4. Weight acquisition

`WeightReader(com_port, baud, callback)`, a daemon `threading.Thread`.

### A4.1 Serial configuration

```python
serial.Serial(port, baud, timeout=0.05, bytesize=8, parity="N", stopbits=1)
```

8-N-1 is hard-coded; only port and baud are configurable (defaults `COM1` @ **2400**). No flow control, no DTR/RTS handling, and **no request string is ever sent** — listen-only, for continuous-transmit indicators.

### A4.2 Framing — keep all four

Tried in this order per iteration:

1. **STX/ETX** — `\x02 … \x03`. If STX is seen but ETX has not arrived, leading junk is discarded and it waits.
2. **CR / LF / CRLF** — frame ends at the first `\r` or `\n`; a trailing second terminator is consumed.
3. **Unframed burst** — if neither framing appears, the buffer is parsed as one message once **≥ 25 ms** have passed since the last byte. This exists specifically to stop `1234` being read as four separate readings of 1, 2, 3 and 4. The code is explicit that *"This is NOT weight stabilization."*

Buffer guard: above 500 bytes, keep only the last 200.

### A4.3 Parsing

Decode ASCII with `errors="ignore"`, strip, then `re.findall(r"[-+]?\d+(?:\.\d+)?", text)` and take **the last match**. This handles `1234`, `1234 kg`, `ST,GS,1234KG`, `+1234`, `-20`, `1234.5`.

Validity: **reject if `weight < 0` or `weight > 200000`** (kg). Out-of-range frames are dropped silently, so the display simply freezes at the last good value.

### A4.4 Stability, zero, capacity

**None of these exist.** No ST/US status-word interpretation (the regex skips the letters), no motion detection, no averaging, no N-identical-readings gate, no zero command, no zero-band check, no empty-platform verification, no minimum load, and no capacity ceiling beyond the hard-coded 200 t.

### A4.5 Reconnect and watchdog

Port open failure → retry every 1.0 s. Read exception → close, clear buffer, retry after 0.5 s. The Windows `PermissionError(13)` on hot-unplug is deliberately silenced.

The GUI watchdog polls every 2 s and restarts the whole reader if no weight callback has arrived for **> 5 s**. There is **no on-screen offline warning** — the operator sees a stale number.

### A4.6 Manual override

Clicking the large live-weight label prompts `"Enter override password:"`. On a SHA-256 match against `override_pass` (default `override`) the serial reader is **stopped entirely** and the First/Second Weight entries become editable. Net stays read-only. Override is auto-cancelled after every save.

Manually typed weights get **no numeric validation** and bypass the 0–200,000 range rule. Override is **not role-restricted** and **writes no audit record**.

### A4.7 Simulator

**Does not exist.** The app cannot be demonstrated or tested without a physical indicator, except via manual override.

---

## A5. Cameras

Two cameras, OpenCV-based, via `IPCamera(main_source, preview_source=None, connect_timeout=5.0)`.

Source resolution: an all-digit string → `cv2.VideoCapture(int(source))` (USB by index); `rtsp://`/`http://`/`https://` → `cap.open(source, cv2.CAP_FFMPEG, [OPEN_TIMEOUT 5000, READ_TIMEOUT 5000])`; otherwise plain `VideoCapture(source)`.

RTSP auto-build: if `cameraN_source` is not already a URL and `cameraN_ip` is set, the URL is composed as `rtsp://<user>:<pass>@<ip>`. The live settings hold full Dahua paths — `rtsp://admin:Techno@2025@192.168.1.108:554/cam/realmonitor?channel=1&subtype=0` — note the **unescaped `@` in the password**, a latent URL-parsing hazard.

Runtime: a background preview thread keeping only the latest frame; `CAP_PROP_BUFFERSIZE 1`; a ≤640×360 downscale refreshed every 0.12 s for the Tk canvas; preview stale > 5 s triggers reconnect with a 5 s backoff. Frames are RGB uint8.

**Capture:** automatic on Save Bill when both `camera_enabled` and `auto_capture_on_save` are true. It grabs the cached **preview** frame (not the high-resolution `capture_main_to_file()` path, which exists but is never called) and writes JPEG quality 95 to `data/photos/` as `bill_<bill_no>_cam<1|2>_<YYYYmmdd_HHMMSS>.jpg`.

Failure is non-fatal and **silent to the operator** — only a log line. There is no manual capture button; `Test Cam 1` / `Test Cam 2` only probe connectivity.

---

## A6. Settings — all 42 keys

Loaded by `SettingsManager`. **Missing keys are not back-filled from defaults** — the default dict is used only when `settings.json` does not exist at all, so a partial file (such as the `{}` written by factory reset) leaves `get()` returning whatever inline default the caller happened to pass.

| Key | Default | Live value | Meaning |
|---|---|---|---|
| `company_name` | `TECHNO SCALE WEIGHING SOLUTIONS` | same | Ticket header line 1, printed uppercased |
| `company_address` | `""` | Chennai address | Header line 2, word-wrapped |
| `company_owner` | `""` | `D VISHNU VARMAN` | Settings dialog only — **never printed** |
| `company_phone` | `""` | `9176220471` | Header `Phone: …` |
| `company_gst` | `""` | `GSTIN : 12345678901029` | Header `GST: …`. **Display only — no tax math anywhere** |
| `indicator_com` | `COM1` | `COM1` | Serial port |
| `indicator_baud` | `2400` | `2400` | Baud rate (8N1 fixed) |
| `camera_enabled` | `True` | `true` | Master camera switch |
| `auto_capture_on_save` | `True` | `true` | Capture both cameras on save |
| `camera1_source` | `"0"` | RTSP URL | Index or URL |
| `camera2_source` | `"1"` | same URL as cam1 | Index or URL |
| `camera1_ip` / `_user` / `_pass` | `""` | `192.168.1.108` / `admin` / `Techno@2025` | **Password in cleartext** |
| `camera2_ip` / `_user` / `_pass` | `""` | same | **Password in cleartext** |
| `preview_width_inch` | `3.0` | `3.0` | **never read** |
| `preview_height_inch` | `3.0` | `3.0` | **never read** |
| `printer_type` | `LASER` | `LASER` | `LASER` / `THERMAL` / `DOT` |
| `laser_layout` | `A4_SINGLE` | `A4_SINGLE` | Six values — see PRINT-LAYOUTS.md |
| `thermal_layout` | `THERMAL_A` | `THERMAL_A` | **Value ignored by the renderer** |
| `dot_layout` | `DOT_B` | `DOT_B` | **Value ignored by the renderer** |
| `font_size` | `18` | `18` | **never read** — all PDF font sizes are hard-coded |
| `manual_weight_enabled` | `False` | `false` | Legacy, "not used in UI" |
| `next_bill_no` | `1` | `1` | Next ticket number |
| `email_enabled` | `False` | `false` | Gate for queue + send |
| `smtp_server` | `""` | `smtp.gmail.com` | |
| `smtp_port` | `587` | `587` | **465 ⇒ SMTP_SSL, else SMTP + optional STARTTLS** |
| `smtp_use_tls` | `True` | `true` | STARTTLS on the non-465 path |
| `sender_email` | `""` | `""` | From address and SMTP username |
| `sender_password` | `""` | `""` | **Cleartext in JSON** |
| `receiver_email` | `""` | `""` | **One fixed recipient for every bill** — not the customer's address |
| `admin_user` | `ADMIN` | `ADMIN` | Compared uppercased |
| `admin_pass` | sha256(`LinkinPark`) | hash | **Unsalted SHA-256** |
| `customer_user` | `CUSTOMER` | `CUSTOMER` | |
| `customer_pass` | sha256(`customer123`) | hash | **Unsalted SHA-256** |
| `override_pass` | sha256(`override`) | hash | Manual-weight override |
| `bills_dir` | *(absent from defaults)* | `D:/vishnu weighbridge code base/.../data/bills` | Output folder |
| `bills_subfolder_mode` | *(absent from defaults)* | `none` | `none` / `monthly` / `yearly` |

The Settings dialog is ADMIN-only, with tabs **Company / Ports / Camera / Printing / Email**. It **cannot** edit `next_bill_no`, any password, `preview_*_inch`, `font_size` or `manual_weight_enabled`.

---

## A7. Users, licensing and security

### A7.1 Authentication

Exactly **two shared accounts**, stored in `settings.json`: `ADMIN` (default password `LinkinPark`) and `CUSTOMER` (default `customer123`). No user table, no account management, no named operators.

Passwords are **bare unsalted `hashlib.sha256(password).hexdigest()`** — no salt, no KDF, no iteration count. A "migration" routine silently **resets the password back to the factory default** whenever the stored hash is not exactly 64 characters.

Login: a readonly `Login Type` combobox that auto-fills the username and always clears the password; usernames compared `.strip().upper()`; Enter submits; a `Show` checkbox unmasks. Failure gives a generic `"Invalid username or password."`. **No lockout, no attempt counter, no audit of failed logins.**

### A7.2 Permissions — only three checks exist

ADMIN-only: the Settings dialog, Factory Reset, and one UI branch. **Everything else is available to CUSTOMER**, including Reports, Reprint, Masters maintenance, Reset Selected Data, deleting a bill by number, and manual weight override. This is almost certainly not the intended policy.

### A7.3 Licensing

Enforced in `main.py` **before any GUI appears**.

- **HWID** = SHA-256 of `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid` via `winreg`. Windows-only.
- **`license.dat`** = `{hwid, expiry, customer, signature}`. The signature is base64 RSA-2048 PKCS#1 v1.5 + SHA-256 over `json.dumps(payload, sort_keys=True)`, verified against a public key hard-coded in `license.py`. The live file reads `{"hwid": "bba33d9c…", "expiry": "2026-12-31", "customer": "VISHNU MASTER COPY"}`.
- Checks, in order: signature valid → `hwid` matches → `today <= expiry` (inclusive).
- Any failure shows a modal **"🚫 PIRATED COPY DETECTED 🚫"** window with the developer's name, phone and email, then `sys.exit(1)` **when the window is closed** — so the modal can be ignored indefinitely.
- Hidden support path: **Ctrl+Shift+H** on that popup opens a read-only "Machine ID" window with a Copy button, so the customer can send their HWID for licence issuance.

**No trial mode, no grace period, no advance expiry warning, no online activation, no feature tiers, no seat count, and no re-activation path.** `MachineGuid` changes on OS reinstall, which silently bricks a paying customer's installation. A lapsed AMC produces an accusation of piracy.

### A7.4 Secrets at rest

`data/settings.json` is world-readable plain text containing the SMTP password, both camera passwords, and all three credential hashes.

---

## A8. Reports, printing, email

### A8.1 Reports

One `ReportWindow` (1600×900, zoomed), opened from **File → Reports**, **not role-restricted**. There is exactly one grid; the eight "report types" are single-field equality filters over the same row set:

`All Bills`, `Product-wise`, `Material-wise`, `Customer-wise`, `Vehicle-wise`, `Loading Location-wise`, `Unloading Location-wise`, `Load/Empty`.

`Load/Empty` filters the `Transaction` field (which holds `movement`), not the `load_unload` flag — and since `movement` is always blank, **this report can never return a row**.

Grid columns: `BillNo | Date | Time | Customer | Vehicle | Material | Product | FirstWeight | SecondWeight | NetWeight | Fare | Container`.

Filtering is **exact, case-insensitive, whitespace-trimmed equality**. No substring, wildcard, multi-criteria, status or bill-number filter. The date filter is **off by default**; when on it accepts `%d-%b-%Y %I:%M:%S %p`, `%d-%b-%Y` and `%d-%m-%Y`, and **bills whose date will not parse are silently dropped**.

**No grouping, no subtotals, no record count, no on-screen totals, no column sorting, no horizontal scrollbar, no double-click to open a bill.**

**How the data is sourced — the main scalability defect:** `_load_all_bills` walks `bill_index.json`, derives each Excel path by `pdf_path.replace(".pdf", ".xlsx")`, and opens every per-bill workbook with `pd.read_excel(..., header=None)`, parsing it as a vertical key/value sheet. `_on_generate` calls `_load_all_bills()` **twice**, and `_populate_value_dropdown` calls it again — so a report over 5,000 bills opens 10,000+ workbooks. `self.data` is loaded once in `__init__` and never refreshed, so bills saved while the window is open do not appear. A dead `_normalise_columns` helper exists but is never called.

### A8.2 Export

**Excel** (pandas + openpyxl, sheet `Report`): Save-As dialog, suggested name `Report_<Type>_<YYYYmmdd_HHMMSS>.xlsx`. Headers renamed to `Bill No, Date, Time, Customer, Vehicle, Material, Product, First Weight, Second Weight, Net Weight, Weighment Charges, Container No`. Two totals rows are appended after two blank rows — but the column indices are hard-coded, so **the weighment-charges total is written into the Net Weight column**. No formatting, no widths, no company header.

**PDF** (ReportLab, landscape A4): title `<type> Report`, subtitle `Date Range: …` or `Date Range: All Dates`. **No company header, no GST, no page numbers, no printed-on stamp, no footer, and no totals row at all.** Body cells are plain strings rather than `Paragraph`s, so long customer names overflow rather than wrap. The summed column widths (~835 pt) slightly exceed the usable landscape-A4 width (~802 pt).

**No CSV export. No Print button on the report window.**

### A8.3 Reprint

A modal with a single Bill Number entry. The index is reloaded from disk and matched by exact string equality. A single hit opens the PDF then asks `"Do you want to print this bill?"`. Multiple hits — the normal case for a completed two-visit ticket — show a chooser with columns `L/E | Saved Time | File`, where the L/E flag follows the rule **product == `"EMPTY"` → `E`, everything else → `L`**.

**No reprint restrictions whatsoever:** any role, unlimited times, no duplicate watermark, no reprint counter, no audit entry. A reprint is byte-identical to the original.

### A8.4 Printing mechanism

`os.startfile(pdf_path, "print")` — the Windows default PDF handler and default printer. **No printer selection, no copy count, no spooler feedback.** Every save writes both an `.xlsx` and a `.pdf`; Excel failure aborts the save, **PDF failure is swallowed** and leaves `pdf: null`.

### A8.5 Email

The only external messaging integration. **No SMS, no WhatsApp, no webhooks, no REST API, no cloud sync, no accounting/ERP export.**

Store-and-forward: on save, the bill is queued to `pending_emails.json` under a lock and a one-shot thread attempts delivery, so a save never blocks on the network — **keep this shape**. A daemon retry worker re-attempts the whole queue **every 300 s, forever** with no max attempts, no backoff and no dead-letter.

Subject `Weighment Bill <bill_no>`; a plain-text body listing Bill No, Date, Vehicle, Customer, Product, Material, First/Second/Net weight in kg and `Weighment Charges: ₹<fare>`; the PDF attached. Recipient is the single global `receiver_email` — **not the customer's address**. Port 465 → `SMTP_SSL`, otherwise `SMTP` + conditional STARTTLS, 20 s timeout.

Two dead senders exist: `_send_email_direct` expects keys `subject`/`to`/`body`/`file` that nothing ever writes, and `_send_bill_email_async`/`_send_bill_email` are legacy wrappers.

---

## A9. Defect register — must not be reproduced

| # | Defect | Location | Impact |
|---|---|---|---|
| D1 | `self._stop = threading.Event()` shadows `threading.Thread._stop()`, so every `join()` raises `TypeError: 'Event' object is not callable` | `weight_reader.py:32`; callers `gui.py:2190, 2232, 3817` | **98.5% of all log volume.** The watchdog restarts the reader every ~6 s and never reaps the old thread — thread and COM-handle leak, 1,533 occurrences in one log file |
| D2 | Seven business fields have no input widget | `gui.py:983-1024` | A third of the data model, the ticket body and three report types are permanently blank; `amount` is always 0 |
| D3 | Single-visit weighment is impossible | `gui.py:3543-3552` | Operator must save a pending ticket and re-select it even when both weights are in hand |
| D4 | No stability / zero / capacity checks | `weight_reader.py` | Weights can be captured while the vehicle is still moving — disputed tickets |
| D5 | Reports re-read every bill's Excel, twice per generate | `reports_window.py:326-345, 464, 471` | Collapses past a few hundred bills |
| D6 | Bills with `pdf: null` are skipped by all reports | `reports_window.py:331-332` | Silent data invisibility |
| D7 | Excel totals written to hard-coded column indices | `reports_window.py:624-653` | Charges total lands in the Net Weight column |
| D8 | `Time` is parsed but never written | `bill_manager.py:451-474` vs `reports_window.py:306` | Permanently blank in grid, Excel and PDF |
| D9 | `delete_bill_by_number` searches `<data_dir>/bills`, not `settings["bills_dir"]` | `bill_manager.py:392` | Deletion silently fails when the bills folder is relocated |
| D10 | Absolute paths stored in `bill_index.json` | `bill_manager.py:206-272` | Moving the data folder breaks reprint and all reporting |
| D11 | Corrupt JSON renamed `.corrupt` and replaced with defaults, silently | `gui.py:81-89` | Silent data loss |
| D12 | `settings.get()` does not back-fill missing keys from defaults | `gui.py:126-214` | A partial file degrades invisibly |
| D13 | Live mutable state shipped inside the install directory | `Vishnu_Weighbridge_Software.spec` | Needs admin rights under Program Files; wiped on reinstall |
| D14 | Secrets in cleartext; unsalted SHA-256 password hashes | `data/settings.json`, `gui.py:33-34` | |
| D15 | Password silently reset to the factory default if the hash is not 64 chars | `gui.py:192-204` | |
| D16 | `utils/settings.py` has a hard `IndentationError` | `utils/settings.py:20-29` | Would crash if ever imported; also contradicts the real defaults |
| D17 | `utils/backup.py` uses `timedelta` without importing it; the loop swallows all exceptions | `utils/backup.py:4, 34` | **There is no working automatic backup** |
| D18 | Two `_reset_bill_only` definitions; the surviving one references undefined `FIRST_WEIGHTS_FILE` | `gui.py:1392, 3484, 3492, 3509` | `NameError` if ever reached |
| D19 | Report Type combobox has no selection binding | `reports_window.py:77-84` | Choosing a type from the dropdown leaves the Value list stale |
| D20 | Factory reset writes `first_weight_sessions.json` as `[]`; everything else expects `{"sessions": []}` | `bill_manager.py:83-99` | Schema inconsistency |
| D21 | `bill_manager` logs to an unconfigured logger | `bill_manager.py:8` | Every BillManager exception, including index-write failures, goes nowhere |
| D22 | Both `opencv-python` and `opencv-contrib-python` 4.12.0.88 bundled | `_internal/` | ~150 MB of avoidable bloat and a known conflict risk |
| D23 | Email retry has no max attempts, no backoff, no dead-letter | `gui.py:3176-3191` | A permanently-failing message is retried every 5 minutes forever |
| D24 | Manual weight override writes no audit record and is not role-gated | `gui.py:2406-2443` | |
| D25 | Camera photo capture failure is invisible to the operator | `gui.py:3719-3805` | A ticket prints without its evidence photo, silently |
| D26 | Bill number is operator-editable and not uniqueness-checked | `gui.py:1671` | |
| D27 | On increment-write failure, `next_bill_no` falls back to `1` | `gui.py:3688-3689` | Silent reset of the ticket series |
| D28 | `main()` nests `if __name__ == "__main__"` inside itself | `gui.py:3848-3852` | Dead code |
| D29 | Camera RTSP password contains an unescaped `@` | `data/settings.json` | Latent URL-parsing failure |
| D30 | `tkcalendar` is absent from PyInstaller `hiddenimports` | `Vishnu_Weighbridge_Software.spec:5` | Reports may fail with `"Reports Error"` in the frozen build while the rest of the app works |

---

## A10. Behaviours worth keeping

Not everything here is broken. The rebuild should **preserve** these, not redesign them:

| # | Behaviour | Why |
|---|---|---|
| K1 | Four-way serial framing (STX/ETX, CR, LF, CRLF, unframed burst with a 25 ms quiet gap) | Genuinely well designed; works across indicator brands without per-brand configuration |
| K2 | "Last numeric token in the frame wins" parsing | Handles `ST,GS,1234KG`-style prefixes without a per-brand parser |
| K3 | Atomic writes via `.tmp` + `os.replace` | Correct; apply the same discipline to whatever store replaces JSON |
| K4 | Mandatory backup before any destructive reset, and **abort the reset if the backup fails** | Exactly the right policy |
| K5 | Two-step factory reset confirmation (password + typing `ERASE EVERYTHING` verbatim) | Appropriate friction for an irreversible action |
| K6 | Store-and-forward email queue — a save never blocks on the network | Correct architecture for a weighbridge cabin |
| K7 | Offline RSA-signed node-locked licence | Right shape for an offline product; only the UX around it needs fixing |
| K8 | Ctrl+Shift+H HWID reveal for support | Pragmatic; keep it, but make it discoverable to support staff |
| K9 | Enter advances to the next field across the whole bill form | Essential cabin ergonomics |
| K10 | Large fonts: 60 pt live weight, 26 pt bold weight entries, 130 px fixed label column | Readable from across a weighbridge cabin |
| K11 | Forced UPPERCASE on vehicle, party, product, material, container and locations | Prevents duplicate masters differing only by case |
| K12 | `A4_SINGLE` confining output to the top half of the sheet to save paper | A deliberate cost decision by the business |
| K13 | The three-panel ticket body and all nine print layouts | Customers and auditors recognise these — see PRINT-LAYOUTS.md |
| K14 | Camera preview decoupled from capture, latest-frame-only, with bounded FFmpeg timeouts | Keeps a dead camera from freezing the UI |
