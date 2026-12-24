import os
import sys
import json
import textwrap
from datetime import datetime
import shutil
import logging
logger = logging.getLogger(__name__)

def get_app_base_dir():
    """
    Returns correct base directory in both:
    - python run
    - PyInstaller one-folder EXE
    """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm


class BillManager:

    def __init__(self, data_dir, settings):
        self.data_dir = data_dir
        self.settings = settings

    def factory_reset(self, erase_password: str, confirm_text: str):
        """
        FULL FACTORY RESET.
        Clears ALL data so software behaves like fresh install.

        Password        : ERASE
        Confirmation    : ERASE EVERYTHING
        """

        # ---- strict validation ----
        if (erase_password or "").strip() != "ERASE":
            raise PermissionError("Invalid ERASE password")

        if (confirm_text or "").strip() != "ERASE EVERYTHING":
            raise PermissionError("Confirmation text mismatch")

        base_dir = get_app_base_dir()
        data_dir = os.path.join(base_dir, "data")


        # ---- backup first (MANDATORY) ----
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_root = os.path.join(base_dir, "factory_backup")
        backup_dir = os.path.join(backup_root, f"factory_reset_{ts}")

        try:
            os.makedirs(backup_dir, exist_ok=True)

            if os.path.exists(data_dir):
                shutil.copytree(
                    data_dir,
                    os.path.join(backup_dir, "data"),
                    dirs_exist_ok=True
                )
        except Exception as e:
            raise RuntimeError(f"Backup failed. Reset aborted.\n{e}")

        # ---- DELETE EVERYTHING ----
        try:
            if os.path.exists(data_dir):
                shutil.rmtree(data_dir)
        except Exception as e:
            raise RuntimeError(f"Failed to delete data directory.\n{e}")

        # ---- recreate empty data folder ----
        try:
            os.makedirs(data_dir, exist_ok=True)
        except Exception as e:
            raise RuntimeError(f"Failed to recreate data directory.\n{e}")

        # ---- recreate clean runtime files ----
        try:
            runtime_files = {
                "settings.json": {},
                "masters.json": {},
                "bill_index.json": [],
                "pending_emails.json": [],
                "vehicle_last.json": {},
                "first_weights.json": {},
                "first_weight_sessions.json": []
            }

            for fname, default_data in runtime_files.items():
                with open(
                    os.path.join(data_dir, fname),
                    "w",
                    encoding="utf-8"
                ) as f:
                    json.dump(default_data, f, indent=2)

            # recreate folders
            os.makedirs(os.path.join(data_dir, "bills"), exist_ok=True)
            os.makedirs(os.path.join(data_dir, "images"), exist_ok=True)

        except Exception as e:
            raise RuntimeError(f"Failed recreating clean runtime files.\n{e}")

        return True
    # ------------------------------------------------------------------
    # PUBLIC API
    # ------------------------------------------------------------------
    def save_bill(self, bill, photo_path=None, folder=None):

        if not bill or not str(bill.get("bill_no")).strip():
            raise ValueError("Invalid bill: Missing Bill Number.")
        """
        Save the bill as Excel and PDF into the correct folder.
        Folder selection priority:
            1. Explicit folder argument
            2. settings['bills_dir']
            3. fallback = ./data/bills
        Applies monthly/yearly subfolders if configured.
        """


        # Resolve base folder
        bills_dir_setting = ""
        try:
            bills_dir_setting = (self.settings.get("bills_dir") or "").strip()
        except Exception:
            pass

        if folder:
            resolved = folder
        elif bills_dir_setting:
            if os.path.isabs(bills_dir_setting):
                resolved = bills_dir_setting
            else:
                base = getattr(self, "data_dir", None) or os.getcwd()
                resolved = os.path.join(base, bills_dir_setting)
        else:
            base = getattr(self, "data_dir", None) or os.path.join(os.getcwd(), "data")
            resolved = os.path.join(base, "bills")

        # Apply subfolder mode
        mode = ""
        try:
            mode = (self.settings.get("bills_subfolder_mode") or "").strip().lower()
        except Exception:
            pass

        now = datetime.now()
        if mode == "monthly":
            resolved = os.path.join(resolved, now.strftime("%Y-%m"))
        elif mode == "yearly":
            resolved = os.path.join(resolved, now.strftime("%Y"))

        # Ensure folder exists
        try:
            os.makedirs(resolved, exist_ok=True)
        except Exception as e:
            raise RuntimeError(f"Bill save failed: {e}")

        # Final resolved folder

        # Build file names
        ts = now.strftime("%Y%m%d_%H%M%S")
        bill_no = str(bill.get("bill_no", "NA")).strip()
        base_name = f"Bill_{bill_no}_{ts}"

        excel_path = os.path.join(resolved, base_name + ".xlsx")
        pdf_path = os.path.join(resolved, base_name + ".pdf")
        counter = 1
        while os.path.exists(excel_path) or os.path.exists(pdf_path):
            base_name = f"Bill_{bill_no}_{ts}_{counter}"
            excel_path = os.path.join(resolved, base_name + ".xlsx")
            pdf_path = os.path.join(resolved, base_name + ".pdf")
            counter += 1

        # Save Excel
        tmp_excel = excel_path + ".tmp"
        tmp_pdf = pdf_path + ".tmp"

        # Save Excel safely
        try:
            self._save_excel(bill, tmp_excel)
            os.replace(tmp_excel, excel_path)
        except Exception as e:
            if os.path.exists(tmp_excel):
                os.remove(tmp_excel)
            logger.exception("Excel save failed")
            raise RuntimeError(f"Excel save failed: {e}")

        # Save PDF safely
        try:
            self._save_pdf(bill, tmp_pdf, photo_path)
            os.replace(tmp_pdf, pdf_path)
        except Exception as e:
            if os.path.exists(tmp_pdf):
                os.remove(tmp_pdf)
            logger.exception("PDF failed, continuing without PDF")

            # fallback: remove index reference if no PDF
            pdf_path = None

        # --- UPDATE BILL INDEX (CORE) ---
        try:
            index_file = os.path.join(self.data_dir, "bill_index.json")

            if os.path.exists(index_file):
                with open(index_file, "r", encoding="utf-8") as f:
                    try:
                        index = json.load(f)
                    except Exception:
                        index = []
            else:
                index = []

            entry = {
                "id": f"{str(bill.get('bill_no')).strip()}_{datetime.now().strftime('%Y%m%d%H%M%S%f')}",

                "bill_no": str(bill.get("bill_no")).strip(),
                "date": bill.get("date"),

                "customer": bill.get("customer"),
                "vehicle": bill.get("vehicle"),

                "product": bill.get("product"),
                "material": bill.get("material"),

                "movement": bill.get("movement"),
                "load_unload": bill.get("load_unload"),

                "first_weight": bill.get("first_weight"),
                "second_weight": bill.get("second_weight"),

                # Preserve compatibility with existing code.
                "net_weight": bill.get("net_weight", bill.get("weight")),

                "fare": bill.get("fare"),
                "amount": bill.get("amount"),
                "rate_per_ton": bill.get("rate_per_ton"),

                "payment_mode": bill.get("payment_mode"),

                "load_location": bill.get("load_location"),
                "unload_location": bill.get("unload_location"),

                "container_no": bill.get("container_no"),

                "status": bill.get("status"),

                "pdf": pdf_path if pdf_path else None
            }


            logger.info(
                f"BILLMANAGER INDEX WRITE | Bill={entry['bill_no']} | "
                f"Product={entry.get('product')} | PDF={entry.get('pdf')}"
            )

            index.append(entry)

            tmp = index_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(index, f, indent=2)

            os.replace(tmp, index_file)

        except Exception as e:
            logger.exception("Unexpected failure")
            raise

        logger.info(f"Bill saved: {excel_path} | PDF: {pdf_path}")

        return excel_path, pdf_path
        
    # ------------------------------------------------------------------
    # RESET SELECTED DATA  (ADMIN)
    # ------------------------------------------------------------------
    def reset_selected_data(self, options: dict):
        """
        Reset selected data without affecting full software settings.

        options = {
            "bills": True/False,
            "masters": True/False,
            "weights": True/False,
            "images": True/False
        }
        """
        if not isinstance(options, dict):
            raise ValueError("Invalid reset options.")

        base_dir = get_app_base_dir()
        data_dir = self.data_dir


        # ---- BACKUP (lightweight, mandatory) ----
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_root = os.path.join(base_dir, "partial_backup")
        backup_dir = os.path.join(backup_root, f"reset_selected_{ts}")

        try:
            os.makedirs(backup_dir, exist_ok=True)

            # backup data folder (if exists)
            if os.path.exists(data_dir):
                shutil.copytree(
                    data_dir,
                    os.path.join(backup_dir, "data"),
                    dirs_exist_ok=True
                )

            # backup root-level files if present
            for fname in [
                "masters.json",
                "vehicle_last.json",
                "first_weights.json",
                "pending_emails.json"
            ]:
                fpath = os.path.join(data_dir, fname)
                if os.path.exists(fpath):
                    shutil.copy2(fpath, backup_dir)


        except Exception as e:
            raise RuntimeError(f"Backup failed. Reset aborted.\n{e}")
        # --------------------------------------------------------------
        # APPLY SELECTED RESETS
        # --------------------------------------------------------------

        # Bills
        if options.get("bills"):
            bills_dir = os.path.join(data_dir, "bills")
            if os.path.exists(bills_dir):
                shutil.rmtree(bills_dir)
            os.makedirs(bills_dir, exist_ok=True)

            # reset bill number
            self.settings.set("next_bill_no", 1)

            # clear bill index
            try:
                bill_index_file = os.path.join(data_dir, "bill_index.json")

                with open(bill_index_file, "w", encoding="utf-8") as f:
                    json.dump([], f, indent=2)

                logger.info("Bill index cleared")

            except Exception:
                logger.exception("Failed clearing bill index")

        # Masters
        if options.get("masters"):
            masters_path = os.path.join(data_dir, "masters.json")
            if os.path.exists(masters_path):
                os.remove(masters_path)

        # Weight memory
        if options.get("weights"):
            for fname in [
                 "first_weights.json",
                 "vehicle_last.json",
                 "first_weight_sessions.json",
            ]:
                 fpath = os.path.join(data_dir, fname)
                 if os.path.exists(fpath):
                     os.remove(fpath)

        # Images
        if options.get("images"):
            photos_dir = os.path.join(data_dir, "photos")

            if os.path.exists(photos_dir):
                shutil.rmtree(photos_dir)

            os.makedirs(photos_dir, exist_ok=True)

            logger.info("Camera photos deleted")

    # ------------------------------------------------------------------
    # DELETE A SPECIFIC BILL NUMBER (ADMIN)
    # ------------------------------------------------------------------
    def delete_bill_by_number(self, bill_no: str):
        """
        Deletes a specific bill (Excel + PDF) by bill number.
        """

        data_dir = self.data_dir
        bills_dir = os.path.join(data_dir, "bills")


        if not bill_no:
            raise ValueError("Bill number is required.")

        if not os.path.exists(bills_dir):
            raise RuntimeError("Bills directory not found.")

        deleted = False

        for root, _, files in os.walk(bills_dir):
            for fname in files:
                if fname.startswith(f"Bill_{bill_no}_") and fname.lower().endswith((".xlsx", ".pdf")):
                    try:
                        os.remove(os.path.join(root, fname))
                        deleted = True
                    except Exception as e:
                        raise RuntimeError(f"Failed to delete bill file: {fname}\n{e}")

        # AFTER LOOP
        if not deleted:
            raise RuntimeError(f"No bill found with Bill No: {bill_no}")

        # --- REMOVE FROM BILL INDEX ---
        try:
            index_file = os.path.join(self.data_dir, "bill_index.json")
            if os.path.exists(index_file):
                with open(index_file, "r", encoding="utf-8") as f:
                    data = json.load(f)

                data = [e for e in data if str(e.get("bill_no")) != str(bill_no)]

                tmp = index_file + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)

                os.replace(tmp, index_file)
        except Exception:
            pass

        return True
    

    # ------------------------------------------------------------------
    # EXCEL
    # ------------------------------------------------------------------
    def _save_excel(self, bill, path):
        """Save bill data to a simple Excel file using openpyxl."""
        try:
            from openpyxl import Workbook
        except Exception as e:
            logger.exception("openpyxl not installed or Excel failed")
            raise RuntimeError(f"Excel dependency missing or failed: {e}")

        wb = Workbook()
        ws = wb.active
        ws.title = "Bill"

        data = [
            ("Bill No", bill.get("bill_no")),
            ("Date", bill.get("date")),
            ("Customer", bill.get("customer")),
            ("Vehicle", bill.get("vehicle")),

            # 🔥 IMPORTANT BUSINESS FIELDS
            ("Transaction", bill.get("movement")),          # SALES / PURCHASE
            ("Product", bill.get("product")),
            ("Material", bill.get("material")),

            ("First Weight (kg)", bill.get("first_weight")),
            ("Second Weight (kg)", bill.get("second_weight")),
            ("Net Weight (kg)", bill.get("net_weight") or bill.get("weight")),

            ("Rate per Ton", bill.get("rate_per_ton")),
            ("Fare", bill.get("fare")),                     # 👈 THIS WAS MISSING
            ("Amount", bill.get("amount")),

            ("Payment Mode", bill.get("payment_mode")),
            ("Loading Location", bill.get("load_location")),
            ("Unloading Location", bill.get("unload_location")),
            ("Container No", bill.get("container_no")),
        ]

        for r, row in enumerate(data, start=1):
            ws.cell(row=r, column=1).value = row[0]
            ws.cell(row=r, column=2).value = row[1]

        try:
            wb.save(path)
        except Exception as e:
            logger.exception("Excel file write failed")
            raise RuntimeError(f"Excel file could not be saved: {e}")


    # ------------------------------------------------------------------
    # PDF DISPATCH
    # ------------------------------------------------------------------
    def _save_pdf(self, bill, pdf_path, photo_path=None):
        """
        Dispatch PDF creation based on printer_type in settings.
        Any error here will just skip PDF but must not crash app.
        """
        ptype = str(self.settings.get("printer_type", "LASER")).upper()

        try:
            if ptype == "THERMAL":
                layout = self.settings.get("thermal_layout", "THERMAL_A")
                self._create_pdf_thermal(bill, pdf_path, layout)
            elif ptype == "DOT":
                layout = self.settings.get("dot_layout", "DOT_B")
                self._create_pdf_dot(bill, pdf_path, layout)
            else:
                # Default to LASER/A4 for anything else
                layout = str(self.settings.get("laser_layout", "A4_SINGLE")).upper()
                self._create_pdf_laser(bill, pdf_path, layout, photo_path)
        except Exception as e:
            raise RuntimeError(f"PDF generation failed: {e}")


    # ------------------------------------------------------------------
    # THERMAL LAYOUT  (80mm roll, with wrapped header)
    # ------------------------------------------------------------------
    def _create_pdf_thermal(self, bill, pdf_path, layout):
        """
        Thermal printout as PDF.

        - Page size: approx 80mm roll width.
        - Height: match driver size (e.g. 80x210mm) to avoid centering.
        - Company name/address wrapped so nothing is cut off.
        """
        # Match printer driver setting 80(76) x 210 mm
        width = 78 * mm
        height = 210 * mm

        c = canvas.Canvas(pdf_path, pagesize=(width, height))
        y = height - 8 * mm  # safe top margin (printer adds its own)

        company_name = self.settings.get("company_name", "") or ""
        company_addr = self.settings.get("company_address", "") or ""
        company_gst = self.settings.get("company_gst", "") or ""

        # ------- COMPANY HEADER WITH WRAP -------
        if company_name:
            name_lines = textwrap.wrap(company_name.upper(), 20)
            c.setFont("Helvetica-Bold", 16)
            for line in name_lines:
                c.drawCentredString(width / 2, y, line)
                y -= 6 * mm

        if company_addr:
            addr_lines = textwrap.wrap(company_addr, 26)
            c.setFont("Helvetica", 11)
            for line in addr_lines:
                c.drawCentredString(width / 2, y, line)
                y -= 5 * mm

        if company_gst:
            c.setFont("Helvetica", 11)
            c.drawCentredString(width / 2, y, f"GST: {company_gst}")
            y -= 5 * mm

        # Divider
        c.setFont("Helvetica-Bold", 10)
        c.drawString(2 * mm, y, "-" * 42)
        y -= 5 * mm

        # -------- BILL FIELDS --------
        
        c.setFont("Helvetica-Bold", 12)
        c.drawString(2 * mm, y, f"Bill No: {bill.get('bill_no', '')}")
        y -= 5 * mm

        c.setFont("Helvetica-Bold", 11)
        c.drawString(2 * mm, y, f"Date: {bill.get('date', '')}")
        y -= 5 * mm

        c.drawString(2 * mm, y, f"Customer: {bill.get('customer', '')}")
        y -= 5 * mm

        c.drawString(2 * mm, y, f"Vehicle: {bill.get('vehicle', '')}")
        y -= 5 * mm

        product = bill.get("product", "") or ""
        material = bill.get("material", "") or ""

        if product:
            c.drawString(2 * mm, y, f"Product: {product}")
            y -= 5 * mm

        if material:
            c.drawString(2 * mm, y, f"Material: {material}")
            y -= 5 * mm



        c.drawString(
            2 * mm,
            y,
            f"First Weight: {bill.get('first_weight', 0)} kg",
        )
        y -= 5 * mm

        c.drawString(
            2 * mm,
            y,
            f"Second Weight: {bill.get('second_weight', 0)} kg",
        )
        y -= 5 * mm

        c.setFont("Helvetica-Bold", 12)
        c.drawString(
            2 * mm,
            y,
            f"Net Weight: {bill.get('net_weight') or bill.get('weight', 0)} kg",
        )
        y -= 6 * mm

        charges = bill.get("fare", "") or ""

        c.setFont("Helvetica-Bold", 12)
        c.drawString(2 * mm, y, f"Weighment Charges: Rs {charges}")
        y -= 6 * mm


        load_location = bill.get("load_location") or ""
        unload_location = bill.get("unload_location") or ""
        container_no = bill.get("container_no") or ""

        if load_location:
            c.drawString(2 * mm, y, f"Load: {load_location}")
            y -= 5 * mm
        if unload_location:
            c.drawString(2 * mm, y, f"Unload: {unload_location}")
            y -= 5 * mm
        if container_no:
            c.drawString(2 * mm, y, f"Container: {container_no}")
            y -= 5 * mm

        # Footer
        c.setFont("Helvetica-Bold", 10)
        c.drawString(2 * mm, y, "-" * 42)
        y -= 5 * mm

        c.setFont("Helvetica", 10)
        c.drawRightString(
            width - (8 * mm),
            y,
            "Authorised Signature"
        )

        c.showPage()
        c.save()

    # ------------------------------------------------------------------
    # LASER / A4 LAYOUTS (SINGLE / 2-BILL / 3-BILL)
    # ------------------------------------------------------------------
        

    def _create_pdf_laser(self, bill, pdf_path, layout, photo_path=None):
        """
        A4 laser printing layouts:
        - A4_SINGLE : BIT-SOFT style full slip with photo (top half only)
        - A4_2      : two BIT-SOFT style slips (top/bottom), each with photo(s)
        - A4_3      : 2 small side-by-side + 1 big at bottom (no photos)
        """
        layout = layout.upper()
        c = canvas.Canvas(pdf_path, pagesize=A4)
        w, h = A4

        company_name = self.settings.get("company_name", "") or ""
        company_addr = self.settings.get("company_address", "") or ""
        company_gst  = self.settings.get("company_gst", "") or ""
        company_phone = self.settings.get("company_phone", "") or ""

        if layout == "A4_SINGLE_LARGE":
            self._draw_a4_single_large(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone,
                photo_path
            )

        elif layout == "A4_2":
            self._draw_a4_two_bills(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone,
                photo_path
            )

        elif layout == "A4_3":
            self._draw_a4_three_bills(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone
            )

        # 🔴 NEW: A5 SINGLE
        elif layout == "A5_SINGLE":
            # Same as A4 single (top half usage already exists)
            self._draw_a4_single(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone,
                photo_path
            )

        # 🔴 NEW: A5 DOUBLE (SIDE BY SIDE, NO CAMERA)
        elif layout == "A5_DOUBLE":
            self._draw_a5_double(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone
            )

        else:
            self._draw_a4_single(
                c, w, h,
                bill,
                company_name,
                company_addr,
                company_gst,
                company_phone,
                photo_path
            )



        c.save()
        return pdf_path
    # ---------- Common helper to draw header ----------
    def _draw_company_header_a4(
        self, c, x_left, x_right, y,
        company_name, company_addr, company_gst, company_phone,
        center=True
    ):


        """
        Draw company header between x_left and x_right at y.
        Returns new y.

        Used for all A4 layouts. Automatically wraps the company
        name when the available width is small (A4_3 top bills),
        but keeps a single line on wide layouts (A4_SINGLE, A4_2).
        """
        width = x_right - x_left
        mid_x = x_left + width / 2

        # ---------------- COMPANY NAME (WRAPPED FOR SMALL BOXES) ----------
        if company_name:
            c.setFont("Helvetica-Bold", 20)

            if width < 320:  # narrow header (A4_3 small bills)
                # Fewer characters so it does not overflow
                max_chars = 22 if width < 260 else 28
                lines = textwrap.wrap(company_name.upper(), max_chars)
                for line in lines:
                    if center:
                        c.drawCentredString(mid_x, y, line)
                    else:
                        c.drawString(x_left, y, line)
                    y -= 18
            else:
                # Full width – keep single line (like before)
                if center:
                    c.drawCentredString(mid_x, y, company_name.upper())
                else:
                    c.drawString(x_left, y, company_name.upper())
                y -= 22

        # ---------------- ADDRESS & GST (unchanged) -----------------------
        if company_addr:
            c.setFont("Helvetica", 11)
            lines = textwrap.wrap(company_addr, 80 if center else 40)
            for line in lines:
                if center:
                    c.drawCentredString(mid_x, y, line)
                else:
                    c.drawString(x_left, y, line)
                y -= 14

        if company_gst:
            c.setFont("Helvetica", 11)
            text = f"GST: {company_gst}"
            if center:
                c.drawCentredString(mid_x, y, text)
            else:
                c.drawString(x_left, y, text)
            y -= 16

        # ----------- PHONE NUMBER (NEW) ----------------
        if company_phone:
            c.setFont("Helvetica", 11)
            text = f"Phone: {company_phone}"
            if center:
                c.drawCentredString(mid_x, y, text)
            else:
                c.drawString(x_left, y, text)
            y -= 16

        return y

    # ---------- Common BIT-SOFT style body (3 vertical panels) ----------
    def _draw_bill_body_panels(self, c, x_left, x_right, y_top, y_bottom, bill):
        """
        Draws a BIT-SOFT style body with 3 vertical panels inside the
        rectangle [x_left, x_right] x [y_bottom, y_top].

        Returns: actual bottom used (slightly lower than y_bottom).
        """
        width = x_right - x_left

        # Column widths (approx): 38% + 30% + 32%
        col1_w = width * 0.38
        col2_w = width * 0.30
        col3_w = width - col1_w - col2_w

        col1_x = x_left
        col2_x = col1_x + col1_w
        col3_x = col2_x + col2_w

        # panel_bottom previously extended 10 points below y_bottom.
        # We now keep the border exactly down to y_bottom so it doesn't
        # stretch too far down on A4 layouts.
        panel_bottom = y_bottom

        # Outer rounded rectangle + vertical separators
        c.setLineWidth(1.3)
        c.roundRect(
            x_left, panel_bottom, width, y_top - panel_bottom, 8, stroke=1, fill=0
        )
        c.line(col2_x, panel_bottom, col2_x, y_top)
        c.line(col3_x, panel_bottom, col3_x, y_top)
        # ------------- LEFT PANEL: basic details -------------
        pad = 12
        y = y_top - pad - 4
        left_x = col1_x + pad

        # Bill No – big and bold
        c.setFont("Helvetica-Bold", 13)
        c.drawString(left_x, y, f"Bill No: {bill.get('bill_no', '')}")
        y -= 18

        # --- Date: reformat month as number + wrap so it stays in the box ---
        raw_date = bill.get("date", "") or ""
        formatted_date = raw_date
        if raw_date:
            # Typical source string: "06-Dec-2025 03:12:30 PM"
            try:
                dt = datetime.strptime(raw_date, "%d-%b-%Y %I:%M:%S %p")
                formatted_date = dt.strftime("%d-%m-%Y %I:%M:%S %p")
            except Exception:
                formatted_date = raw_date

        c.setFont("Helvetica-Bold", 11)
        if formatted_date:
            date_lines = textwrap.wrap(f"Date: {formatted_date}", 28)
            for line in date_lines:
                c.drawString(left_x, y, line)
                y -= 14
        else:
            c.drawString(left_x, y, "Date:")
            y -= 14

        # Remaining details – all bold.
        c.setFont("Helvetica-Bold", 11)
        for label, key in [
            ("Customer", "customer"),
            ("Vehicle", "vehicle"),
            ("Product", "product"),
            ("Material", "material"),
            ("Load Location", "load_location"),
            ("Unload Location", "unload_location"),
            ("Container No", "container_no"),
        ]:



            val = bill.get(key) or ""

            full_text = f"{label}: {val}"

            lines = textwrap.wrap(full_text, 28)

            for line in lines:
                c.drawString(left_x, y, line)
                y -= 11

        # ------------- MIDDLE PANEL: weights -------------
        mid_x = col2_x + pad
        y_mid = y_top - pad - 4

        first_w = bill.get("first_weight", 0)
        second_w = bill.get("second_weight", 0)
        net_w = bill.get("net_weight") or bill.get("weight") or 0

        c.setFont("Helvetica-Bold", 13)
        c.drawString(mid_x, y_mid, "WEIGHTS")
        y_mid -= 20

        c.setFont("Helvetica-Bold", 11)
        c.drawString(mid_x, y_mid, "First Weight:")
        y_mid -= 16
        c.setFont("Helvetica-Bold", 16)
        c.drawString(mid_x, y_mid, f"{first_w} kg")
        y_mid -= 22

        c.setFont("Helvetica-Bold", 11)
        c.drawString(mid_x, y_mid, "Second Weight:")
        y_mid -= 16
        c.setFont("Helvetica-Bold", 16)
        c.drawString(mid_x, y_mid, f"{second_w} kg")
        y_mid -= 24

        c.setFont("Helvetica-Bold", 11)
        c.drawString(mid_x, y_mid, "Net Weight:")
        y_mid -= 18
        c.setFont("Helvetica-Bold", 18)
        c.drawString(mid_x, y_mid, f"{net_w} kg")

        # ------------- RIGHT PANEL: rate / amount / payment -------------
        right_x = col3_x + pad
        y_right = y_top - pad - 4

        charges = bill.get("fare", "") or ""

        c.setFont("Helvetica-Bold", 13)
        c.drawString(right_x, y_right, "CHARGES")
        y_right -= 24

        c.setFont("Helvetica-Bold", 11)
        c.drawString(right_x, y_right, "Weighment Charges:")
        y_right -= 20

        c.setFont("Helvetica-Bold", 20)
        c.drawString(right_x, y_right, f"Rs {charges}")

        y_right -= 40

        c.setFont("Helvetica-Bold", 10)
        c.drawString(
            right_x,
            y_right,
            "Authorised Signature"
        )


        return panel_bottom

    # ---------- A4 SINGLE LARGE: TWO PHOTOS VERTICALLY ----------
    def _draw_a4_single_large(
        self,
        c,
        w,
        h,
        bill,
        company_name,
        company_addr,
        company_gst,
        company_phone,
        photo_path=None,
    ):
        """
        A4 full-page bill:
        - Same company header and bill details as A4_SINGLE.
        - Camera 1 below the bill details.
        - Camera 2 below Camera 1.
        - Both photos use the remaining page area.
        - Images retain their original aspect ratio.
        """

        margin_x = 40
        x_left = margin_x
        x_right = w - margin_x

        top_margin = 20
        y = h - top_margin

        # Company header: same as A4_SINGLE
        y = self._draw_company_header_a4(
            c,
            x_left,
            x_right,
            y,
            company_name,
            company_addr,
            company_gst,
            company_phone,
            center=True
        )

        # Same bill details panel geometry as A4_SINGLE
        panel_margin = 10
        body_top = y - panel_margin

        # Preserve the existing A4_SINGLE panel height
        TOP_HALF_BOTTOM = (h / 2.0) + 15
        photo_h_pts = 5.0 * 72.0 / 2.54
        photo_margin = 6

        body_bottom = TOP_HALF_BOTTOM + photo_h_pts + photo_margin

        self._draw_bill_body_panels(
            c,
            x_left,
            x_right,
            body_top,
            body_bottom,
            bill
        )

        # Extract camera paths
        cam1_path = None
        cam2_path = None

        if isinstance(photo_path, (list, tuple)):
            if len(photo_path) >= 1:
                cam1_path = photo_path[0]

            if len(photo_path) >= 2:
                cam2_path = photo_path[1]
        else:
            cam1_path = photo_path

        # Photo area below bill details
        photo_area_top = body_bottom - photo_margin
        bottom_margin = 20
        image_gap = 10

        photo_area_bottom = bottom_margin

        available_height = (
            photo_area_top
            - photo_area_bottom
            - image_gap
        )

        image_height = available_height / 2.0
        image_width = x_right - x_left

        # Camera 1: upper photo area
        cam1_bottom = photo_area_bottom + image_height + image_gap

        if cam1_path and os.path.exists(cam1_path):
            try:
                c.drawImage(
                    cam1_path,
                    x_left,
                    cam1_bottom,
                    width=image_width,
                    height=image_height,
                    preserveAspectRatio=True,
                    anchor="c"
                )
            except Exception:
                logger.exception("Camera 1 PDF image failed")

        # Camera 2: lower photo area
        cam2_bottom = photo_area_bottom

        if cam2_path and os.path.exists(cam2_path):
            try:
                c.drawImage(
                    cam2_path,
                    x_left,
                    cam2_bottom,
                    width=image_width,
                    height=image_height,
                    preserveAspectRatio=True,
                    anchor="c"
                )
            except Exception:
                logger.exception("Camera 2 PDF image failed")

        c.showPage()

    # ---------- A4_SINGLE: top half only, BIT-SOFT style + photo(s) ----------
    def _draw_a4_single(
        self,
        c,
        w,
        h,
        bill,
        company_name,
        company_addr,
        company_gst,
        company_phone,
        photo_path,
    ):

        """
        Draw the entire bill (header + panels + photo)
        only in the TOP HALF of the A4 sheet.
        Bottom half stays blank to save paper.
        Supports single or two photos side-by-side.
        """
        margin_x = 40
        x_left = margin_x
        x_right = w - margin_x

        # Move header a notch up but still safe from printer margin
        top_margin = 20
        y = h - top_margin

        # Company header (centered)
        y = self._draw_company_header_a4(
            c,
            x_left,
            x_right,
            y,
            company_name,
            company_addr,
            company_gst,
            company_phone,
            center=True
        )


        # Mid of page – everything for this layout must stay above this.
        mid_y = h / 2.0

        # HARD LIMIT: nothing below this for A4_SINGLE
        TOP_HALF_BOTTOM = (h / 2) + 15   # 15pt safety gap

        # --------------------------
        # Photo size (fixed) & layout
        # --------------------------
        def cm_to_pt(cm):
            return float(cm) * 72.0 / 2.54

        photo_h_pts = cm_to_pt(5.0)   # 5 cm
        photo_w_nom_pts = cm_to_pt(9.0)  # nominal per-image width 9 cm
        img_gap = 8  # gap between two images

        # initial panel & spacing values (tweak if necessary)
        panel_margin = 10
        panel_height = 150
        photo_margin = 6
        bottom_margin = 12

        # ---------------- FIXED TOP-HALF LAYOUT ----------------
        body_top = y - panel_margin

        # Panels must end ABOVE photo area and ABOVE half page
        body_bottom = TOP_HALF_BOTTOM + photo_h_pts + photo_margin

        # Absolute clamp: never allow panel below half page
        if body_bottom < TOP_HALF_BOTTOM:
            body_bottom = TOP_HALF_BOTTOM


        # Draw panels
        self._draw_bill_body_panels(c, x_left, x_right, body_top, body_bottom, bill)

        # Photos always sit JUST ABOVE the half-page boundary
        photo_bottom = TOP_HALF_BOTTOM
        photo_top = photo_bottom + photo_h_pts


        # Decide photo inputs (single path or sequence)
        top_img_path = None
        right_img_path = None
        if isinstance(photo_path, (list, tuple)):
            if len(photo_path) >= 1:
                top_img_path = photo_path[0]
            if len(photo_path) >= 2:
                right_img_path = photo_path[1]
        else:
            # single path provided: draw single centered image
            top_img_path = photo_path
            right_img_path = None

        # draw images: either single centered or two side-by-side
        avail_w = x_right - x_left

        if right_img_path is None:
            # single image: center it and cap width by available area
            img_w = min(photo_w_nom_pts, avail_w)
            img_h = photo_h_pts
            img_left = x_left + int((avail_w - img_w) / 2)
            if top_img_path and os.path.exists(top_img_path):
                try:
                    c.drawImage(top_img_path, img_left, photo_bottom,
                                width=img_w, height=img_h,
                                preserveAspectRatio=True, anchor="sw")
                except Exception:
                    pass
        else:
            # two images side-by-side: compute per-image width to fit nicely
            per_img_max = int((avail_w - img_gap) / 2)
            left_w = min(photo_w_nom_pts, per_img_max)
            right_w = left_w
            total_w = left_w + right_w + img_gap
            start_left = x_left + int((avail_w - total_w) / 2)
            left_x = start_left
            right_x = start_left + left_w + img_gap

            if top_img_path and os.path.exists(top_img_path):
                try:
                    c.drawImage(top_img_path, left_x, photo_bottom,
                                width=left_w, height=photo_h_pts,
                                preserveAspectRatio=True, anchor="sw")
                except Exception:
                    pass

            if right_img_path and os.path.exists(right_img_path):
                try:
                    c.drawImage(right_img_path, right_x, photo_bottom,
                                width=right_w, height=photo_h_pts,
                                preserveAspectRatio=True, anchor="sw")
                except Exception:
                    pass

        # No footer for A4 single (per user request)
        c.showPage()
    # ---------- A4_2: two BIT-SOFT style bills (top & bottom) + photos ----
    def _draw_a4_two_bills(
        self,
        c,
        w,
        h,
        bill,            # single bill dict used for both copies
        company_name,
        company_addr,
        company_gst,
        company_phone,
        photo_path=None,
    ):
        """
        Draw two bills on one A4; each bill occupies roughly half the page.
        Supports photo_path being:
          - None
          - single string path (same image used both places)
          - sequence of 2 (left,right) -> used for both copies
          - sequence of 4 (top_left, top_right, bottom_left, bottom_right)
        Photos are drawn side-by-side; each image is 9cm x 5cm (max).
        """
        def cm_to_pt(cm):
            return float(cm) * 72.0 / 2.54

        photo_h_pts = cm_to_pt(5.0)
        photo_w_nom_pts = cm_to_pt(9.0)
        img_gap = 8

        margin_x = 40
        x_left = margin_x
        x_right = w - margin_x

        # Move header slightly up (safe)
        top_margin = 20
        y_top = h - top_margin

        # We'll compute the center of the top half and bottom half separately.
        half_h = h / 2.0

        # layout tuning
        panel_height = 140
        panel_margin = 8
        photo_margin = 10

        # Interpret photo_path into four explicit slots
        top_left_path = None
        top_right_path = None
        bottom_left_path = None
        bottom_right_path = None

        if isinstance(photo_path, (list, tuple)):
            if len(photo_path) >= 4:
                top_left_path, top_right_path, bottom_left_path, bottom_right_path = photo_path[:4]
            elif len(photo_path) == 3:
                top_left_path, top_right_path, bottom_left_path = photo_path[:3]
                bottom_right_path = photo_path[1]
            elif len(photo_path) == 2:
                top_left_path, top_right_path = photo_path[:2]
                bottom_left_path, bottom_right_path = photo_path[:2]
            elif len(photo_path) == 1:
                top_left_path = top_right_path = bottom_left_path = bottom_right_path = photo_path[0]
        else:
            # single string path
            if photo_path:
                top_left_path = top_right_path = bottom_left_path = bottom_right_path = photo_path

        # --- TOP BILL (first page half) ---
        y_after_header = self._draw_company_header_a4(
            c, x_left, x_right, y_top,
            company_name, company_addr, company_gst, company_phone,
            center=True
        )


        # panels for top half
        top_body_top = y_after_header - panel_margin
        top_body_bottom = top_body_top - panel_height
        if top_body_bottom < half_h + 10:
            top_body_bottom = int(half_h + 10)
            top_body_top = top_body_bottom + panel_height

        self._draw_bill_body_panels(c, x_left, x_right, top_body_top, top_body_bottom, bill)

        # top photo area
        top_photo_top = top_body_bottom - photo_margin
        top_photo_bottom = top_photo_top - photo_h_pts

        avail_w = x_right - x_left
        per_img_max = int((avail_w - img_gap) / 2)
        left_w = min(photo_w_nom_pts, per_img_max)
        right_w = left_w
        total_w = left_w + right_w + img_gap
        start_left = x_left + int((avail_w - total_w) / 2)
        left_x = start_left
        right_x = start_left + left_w + img_gap

        if top_left_path and os.path.exists(top_left_path):
            try:
                c.drawImage(top_left_path, left_x, top_photo_bottom,
                            width=left_w, height=photo_h_pts, preserveAspectRatio=True, anchor='sw')
            except Exception:
                pass

        if top_right_path and os.path.exists(top_right_path):
            try:
                c.drawImage(top_right_path, right_x, top_photo_bottom,
                            width=right_w, height=photo_h_pts, preserveAspectRatio=True, anchor='sw')
            except Exception:
                pass

        # --- BOTTOM BILL (second half) ---
        bottom_header_y = half_h - 10
        y_after_header2 = self._draw_company_header_a4(
            c, x_left, x_right, bottom_header_y,
            company_name, company_addr, company_gst, company_phone,
            center=True
        )


        bottom_body_top = y_after_header2 - panel_margin
        bottom_body_bottom = bottom_body_top - panel_height
        # ensure it doesn't go below printable area
        if bottom_body_bottom < 20:
            bottom_body_bottom = 20
            bottom_body_top = bottom_body_bottom + panel_height

        self._draw_bill_body_panels(c, x_left, x_right, bottom_body_top, bottom_body_bottom, bill)

        # bottom photo area
        bottom_photo_top = bottom_body_bottom - photo_margin
        bottom_photo_bottom = bottom_photo_top - photo_h_pts

        # reuse same left_x/right_x layout since margins same
        if bottom_left_path and os.path.exists(bottom_left_path):
            try:
                c.drawImage(bottom_left_path, left_x, bottom_photo_bottom,
                            width=left_w, height=photo_h_pts, preserveAspectRatio=True, anchor='sw')
            except Exception:
                pass

        if bottom_right_path and os.path.exists(bottom_right_path):
            try:
                c.drawImage(bottom_right_path, right_x, bottom_photo_bottom,
                            width=right_w, height=photo_h_pts, preserveAspectRatio=True, anchor='sw')
            except Exception:
                pass

        # Do not draw footer/thankyou line on these copies
        c.showPage()
        
        
    # ---------- A4_3: 2 small side-by-side + 1 big at bottom (no photos) --
    def _draw_a4_three_bills(
        self, c, w, h,
        bill,
        company_name,
        company_addr,
        company_gst,
        company_phone
    ):

        margin_x = 30
        top_margin = 26
        bottom_margin = 42
        gap = 8

        usable_height = h - top_margin - bottom_margin - (gap * 2)

        # slightly shrink each section for printer-safe bottom margin
        section_h = (usable_height / 3) - 6

        x_left = margin_x
        x_right = w - margin_x

        def draw_copy(y_top, y_bottom, copy_label):

            # outer border
            c.rect(
            x_left,
            y_bottom,
            x_right - x_left,
            y_top - y_bottom
        )

            y = y_top - 18

            # company header
            y = self._draw_company_header_a4(
                c,
                x_left + 8,
                x_right - 8,
                y,
                company_name,
                company_addr,
                company_gst,
                company_phone,
                center=True
            )

            # copy label
            c.setFont("Helvetica-Bold", 9)
            c.drawCentredString(
                w / 2,
                y,
                copy_label
            )

            y -= 10

            # body panels
            panel_top = y - 4
            panel_bottom = y_bottom + 12

            self._draw_bill_body_panels(
                c,
                x_left + 8,
                x_right - 8,
                panel_top,
                panel_bottom,
                bill
            )

        # ---------------- COPY 1 ----------------
        top1 = h - top_margin
        bottom1 = top1 - section_h

        draw_copy(top1, bottom1, "ORIGINAL COPY")

        # ---------------- COPY 2 ----------------
        top2 = bottom1 - gap
        bottom2 = top2 - section_h

        draw_copy(top2, bottom2, "DUPLICATE COPY")

        # ---------------- COPY 3 ----------------
        top3 = bottom2 - gap
        bottom3 = bottom_margin

        draw_copy(top3, bottom3, "TRIPLICATE COPY")

        c.showPage()


    def _wrap_text(self, c, text, max_width, font="Helvetica-Bold", size=10):
        words = str(text).split()
        lines = []
        current = ""

        c.setFont(font, size)

        for word in words:
            test = current + (" " if current else "") + word
            if c.stringWidth(test, font, size) <= max_width:
                current = test
            else:
                lines.append(current)
                current = word

        if current:
            lines.append(current)

        return lines

    def _draw_a5_double(
        self, c, w, h, bill,
        company_name, company_addr, company_gst, company_phone
    ):

        top_y = h - 35

        margin = 16
        gap = 10

        usable_width = w - (2 * margin) - gap
        box_width = usable_width / 2

        left_x1 = margin
        left_x2 = left_x1 + box_width

        right_x1 = left_x2 + gap
        right_x2 = right_x1 + box_width

        def draw_bill(x1, x2):

            width = x2 - x1
            row_h = 18
            y = top_y

            center_x = (x1 + x2) / 2
            max_width = width - 10

            # =====================================================
            # HEADER
            # =====================================================

            c.setFont("Helvetica-Bold", 10)

            name_lines = self._wrap_text(
                c,
                company_name,
                max_width,
                "Helvetica-Bold",
                10
            )

            for line in name_lines:
                c.drawCentredString(center_x, y, line)
                y -= row_h

            c.setFont("Helvetica-Bold", 8)

            addr_lines = self._wrap_text(
                c,
                company_addr,
                max_width,
                "Helvetica-Bold",
                8
            )

            for line in addr_lines:
                c.drawCentredString(center_x, y, line)
                y -= row_h - 2

            c.drawCentredString(
                center_x,
                y,
                f"GST: {company_gst}   PH: {company_phone}"
            )

            y -= row_h + 2

            # =====================================================
            # COPY LABEL
            # =====================================================

            c.setFont("Helvetica-Bold", 8)
            c.drawCentredString(center_x, y, "ORIGINAL COPY")

            y -= row_h

            # =====================================================
            # BILL INFO BOX
            # =====================================================

            box_h = 36

            c.rect(x1, y - box_h, width, box_h)

            c.setFont("Helvetica-Bold", 7)

            c.drawString(
                x1 + 4,
                y - 10,
                f"Bill No : {bill.get('bill_no','')}"
            )

            c.drawRightString(
                x2 - 4,
                y - 10,
                f"Date : {bill.get('date','')}"
            )

            c.drawString(
                x1 + 4,
                y - 20,
                f"Vehicle : {bill.get('vehicle','')}"
            )

            c.drawString(
                x1 + 4,
                y - 32,
                f"Customer : {bill.get('customer','')}"
            )

            y -= box_h + 16

            # =====================================================
            # PRODUCT / MATERIAL BOX
            # =====================================================

            box_h = 36

            c.rect(x1, y - box_h, width, box_h)

            c.drawString(
                x1 + 4,
                y - 10,
                f"Product : {bill.get('product','')}"
            )

            c.drawString(
                x1 + 4,
                y - 20,
                f"Material : {bill.get('material','')}"
            )

            c.drawString(
                x1 + 4,
                y - 32,
                f"Container : {bill.get('container_no','')}"
            )

            y -= box_h + 5

            # =====================================================
            # WEIGHT TABLE
            # =====================================================

            table_h = 60

            c.rect(x1, y - table_h, width, table_h)

            col1 = x1 + (width / 3)
            col2 = x1 + ((width / 3) * 2)

            c.line(col1, y, col1, y - table_h)
            c.line(col2, y, col2, y - table_h)

            c.line(x1, y - 16, x2, y - 16)

            c.setFont("Helvetica-Bold", 7)

            c.drawCentredString(
                (x1 + col1) / 2,
                y - 11,
                "FIRST WT"
            )

            c.drawCentredString(
                (col1 + col2) / 2,
                y - 11,
                "SECOND WT"
            )

            c.drawCentredString(
                (col2 + x2) / 2,
                y - 11,
                "NET WT"
            )

            c.setFont("Helvetica-Bold", 9)

            c.drawCentredString(
                (x1 + col1) / 2,
                y - 31,
                str(bill.get("first_weight",""))
            )

            c.drawCentredString(
                (col1 + col2) / 2,
                y - 31,
                str(bill.get("second_weight",""))
            )

            c.drawCentredString(
                (col2 + x2) / 2,
                y - 31,
                str(bill.get("net_weight") or bill.get("weight",""))
            )

            y -= table_h + 5

            # =====================================================
            # CHARGES BOX
            # =====================================================

            box_h = 28

            c.rect(x1, y - box_h, width, box_h)

            c.setFont("Helvetica-Bold", 7)

            c.drawString(
                x1 + 4,
                y - 11,
                "Weighment Charges"
            )

            c.setFont("Helvetica-Bold", 10)

            c.drawRightString(
                x2 - 6,
                y - 11,
                f"Rs {bill.get('fare','')}"
            )

            c.setFont("Helvetica-Bold", 7)

            y -= box_h + 30

            # =====================================================
            # FOOTER
            # =====================================================

            c.setFont("Helvetica", 6)

            c.drawString(
                x1 + 4,
                y,
                "Driver Signature"
            )

            c.drawRightString(
                x2 - 4,
                y,
                "Authorised Signature"
            )

            y -= 10

            c.drawCentredString(
                center_x,
                y,
                "Thank You Visit Again"
            )

        draw_bill(left_x1, left_x2)
        draw_bill(right_x1, right_x2)

        c.showPage()

    # ------------------------------------------------------------------
    # DOT MATRIX STYLE
    # ------------------------------------------------------------------
    def _create_pdf_dot(self, bill, pdf_path, layout):
        """
        Industrial dot-matrix style (80 column, full width, compact).
        """

        from reportlab.pdfgen import canvas
        from reportlab.lib.pagesizes import A4

        from reportlab.lib.units import mm

        width = 210 * mm      # full width (dot matrix)
        height = 95 * mm     # ~5.5 inches

        c = canvas.Canvas(pdf_path, pagesize=(width, height))

        # --- MONOSPACE FONT (CRITICAL) ---
        c.setFont("Courier-Bold", 10)

        y = height - 15
        line_height = 11

        # ---------- HELPERS ----------
        def center(text):
            return str(text)[:80].center(80)

        def lr(left, right):
            left = str(left)
            right = str(right)

            # truncate if too long
            if len(left) > 38:
                left = left[:38]

            if len(right) > 38:
                right = right[:38]

            space = 80 - len(left) - len(right)
            if space < 2:
                space = 2

            return left + (" " * space) + right

        def line(text=""):
            nonlocal y
            c.drawCentredString(width / 2, y, text)
            y -= line_height

        # ---------- COMPANY ----------
        company_name = self.settings.get("company_name", "")
        company_addr = self.settings.get("company_address", "")
        company_gst = self.settings.get("company_gst", "")
        company_phone = self.settings.get("company_phone", "")

        line("=" * 80)
        line(center(company_name.upper()))
        for l in textwrap.wrap(company_addr, 80):
            line(center(l))
        line(center(f"GST: {company_gst}   PH: {company_phone}"))
        line("-" * 80)

        # ---------- BILL HEADER ----------
        line(lr(f"BILL NO : {bill.get('bill_no','')}",
                f"DATE : {bill.get('date','')}"))
        line("-" * 80)

        # ---------- PARTY ----------
        line(lr(f"VEHICLE : {bill.get('vehicle','')}",
                f"CUSTOMER : {bill.get('customer','')}"))

        line(lr(f"PRODUCT : {bill.get('product','')}",
                f"MATERIAL : {bill.get('material','')}"))

        line(f"CONTAINER : {bill.get('container_no','')}")
        line("-" * 80)

        # ---------- WEIGHTS ----------
        line(f"FIRST WT  : {bill.get('first_weight','')} KG")
        line(f"SECOND WT : {bill.get('second_weight','')} KG")
        line(f"NET WT    : {bill.get('net_weight') or bill.get('weight','')} KG")
        line("-" * 80)

        # ---------- FINANCIAL ----------
        charges = bill.get("fare", "") or bill.get("amount", "")

        line(f"AMOUNT    : Rs {charges}")
        line("-" * 80)

        # ---------- FOOTER ----------
        line(" " * 52 + "AUTHORISED SIGNATURE")
        line(center("THANK YOU VISIT AGAIN"))
        line("=" * 80)

        c.save()


    
