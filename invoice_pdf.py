"""Order invoices as PDF, without extra dependencies.

A small PDF writer using the built-in Helvetica fonts (so no font files
are embedded). Helvetica only covers Latin-1: other characters, such as
Devanagari names, are replaced with "?" in the PDF; the website itself
still shows them correctly.
"""

from datetime import timedelta

from currency import format_paisa

NPT = timedelta(hours=5, minutes=45)

PAGE_W, PAGE_H = 595, 842  # A4 in points
MARGIN = 50
ROWS_PER_PAGE = 24

SELLER = ["StickerNest", "Kathmandu, Nepal", "stickernest.com.np"]

# Helvetica glyph widths (per 1000 units) for right-aligning amounts
_NARROW = set("iljI.,:;'|!() []")
_WIDE = set("mwMW@")


def text_width(text, size):
    units = 0
    for char in text:
        if char in _NARROW:
            units += 278
        elif char in _WIDE:
            units += 833
        elif char.isupper():
            units += 667
        else:
            units += 556
    return units * size / 1000


def pdf_text(value):
    """Escape for a PDF string; characters outside Latin-1 become '?'."""
    value = str(value).encode("latin-1", "replace").decode("latin-1")
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class Page:
    def __init__(self):
        self.ops = []

    def text(self, x, y, value, size=10, bold=False, align="left", gray=0):
        if align == "right":
            x -= text_width(str(value), size)
        font = "F2" if bold else "F1"
        self.ops.append(f"{gray:.2f} g BT /{font} {size} Tf {x:.1f} {y:.1f} Td ({pdf_text(value)}) Tj ET")

    def line(self, x1, y1, x2, y2, width=0.5, gray=0.8):
        self.ops.append(f"{gray:.2f} G {width} w {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S")

    def box(self, x, y, w, h, gray=0.95):
        self.ops.append(f"{gray:.2f} g {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")

    def content(self):
        return "\n".join(self.ops).encode("latin-1")


def build_pdf(pages):
    objects = []

    def add(body):
        objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return len(objects)

    catalog = add("")  # filled in below
    pages_id = add("")
    font1 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font2 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    page_ids = []
    for page in pages:
        stream = page.content()
        content = add(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        page_ids.append(add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            f"/Resources << /Font << /F1 {font1} 0 R /F2 {font2} 0 R >> >> /Contents {content} 0 R >>"
        ))

    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def local(when, with_time=True):
    if not when:
        return "-"
    return (when + NPT).strftime("%d %b %Y, %I:%M %p" if with_time else "%d %b %Y")


def render(order):
    """The invoice for an order, as PDF bytes."""
    method = order.method_label
    status_line = {
        "paid": "PAID",
        "refunded": "REFUNDED",
        "failed": "PAYMENT FAILED",
        "pending": "UNPAID",
    }.get(order.status, order.status.upper())

    items = list(order.items)
    chunks = [items[i:i + ROWS_PER_PAGE] for i in range(0, len(items), ROWS_PER_PAGE)] or [[]]
    pages = []
    right = PAGE_W - MARGIN
    columns = {"qty": 360, "unit": 450, "total": right}

    for number, chunk in enumerate(chunks, start=1):
        page = Page()
        y = PAGE_H - MARGIN

        page.text(MARGIN, y - 6, "INVOICE", 22, bold=True)
        page.text(right, y - 6, status_line, 12, bold=True, align="right",
                  gray=0 if order.status == "paid" else 0.35)
        y -= 34
        page.text(MARGIN, y, f"Invoice SN-{order.id}", 10, bold=True)
        page.text(right, y, f"Order date: {local(order.created_at, False)}", 9, align="right", gray=0.3)
        y -= 14
        page.text(right, y, f"Paid: {local(order.paid_at)}" if order.paid_at else "Not paid", 9, align="right", gray=0.3)
        y -= 30

        if number == 1:
            # Seller, customer and delivery address side by side
            block_top = y
            page.text(MARGIN, y, "FROM", 8, bold=True, gray=0.45)
            for i, line in enumerate(SELLER):
                page.text(MARGIN, y - 14 - i * 13, line, 10, bold=i == 0)

            page.text(220, y, "BILL TO", 8, bold=True, gray=0.45)
            for i, line in enumerate([order.user.name, order.user.email]):
                page.text(220, y - 14 - i * 13, line, 10, bold=i == 0)

            page.text(390, y, "DELIVER TO", 8, bold=True, gray=0.45)
            address_lines = order.address.lines if order.address else ["Digital order: no delivery" if not order.needs_shipping else "No address recorded"]
            for i, line in enumerate(address_lines[:6]):
                page.text(390, y - 14 - i * 13, line[:34], 10, bold=i == 0 and bool(order.address))
            y = block_top - 14 - max(3, len(address_lines[:6])) * 13 - 24

        # Item table
        page.box(MARGIN, y - 6, right - MARGIN, 20, gray=0.94)
        page.text(MARGIN + 8, y, "ITEM", 8, bold=True, gray=0.35)
        page.text(columns["qty"], y, "QTY", 8, bold=True, gray=0.35, align="right")
        page.text(columns["unit"], y, "UNIT PRICE", 8, bold=True, gray=0.35, align="right")
        page.text(columns["total"] - 8, y, "AMOUNT", 8, bold=True, gray=0.35, align="right")
        y -= 26
        for item in chunk:
            page.text(MARGIN + 8, y, item.sticker_name[:48], 10)
            page.text(columns["qty"], y, str(item.quantity), 10, align="right")
            page.text(columns["unit"], y, format_paisa(item.unit_price_paisa), 10, align="right")
            page.text(columns["total"] - 8, y, format_paisa(item.unit_price_paisa * item.quantity), 10, align="right")
            y -= 8
            page.line(MARGIN, y, right, y)
            y -= 14

        if number == len(chunks):
            y -= 6
            page.text(columns["unit"], y, "Subtotal", 10, align="right", gray=0.3)
            page.text(columns["total"] - 8, y, format_paisa(order.total_paisa), 10, align="right")
            y -= 16
            page.text(columns["unit"], y, "Delivery", 10, align="right", gray=0.3)
            page.text(columns["total"] - 8, y, "Included", 10, align="right")
            y -= 8
            page.line(330, y, right, y, width=1, gray=0)
            y -= 18
            page.text(columns["unit"], y, "Total (NPR)", 12, bold=True, align="right")
            page.text(columns["total"] - 8, y, format_paisa(order.total_paisa), 12, bold=True, align="right")

            if order.refund:
                y -= 18
                page.text(columns["unit"], y, "Refunded", 10, align="right", gray=0.3)
                page.text(columns["total"] - 8, y, "-" + format_paisa(order.refund.amount_paisa), 10, align="right")

            y -= 40
            page.text(MARGIN, y, "PAYMENT", 8, bold=True, gray=0.45)
            y -= 14
            details = [f"Method: {method}"]
            if order.transaction_id:
                details.append(f"Transaction ID: {order.transaction_id}")
            if order.payment_reference:
                details.append(f"Payment reference: {order.payment_reference}")
            if order.refund:
                details.append(f"Refunded {local(order.refund.created_at, False)}"
                               + (f" (ref {order.refund.reference})" if order.refund.reference else ""))
            for line in details:
                page.text(MARGIN, y, line, 9)
                y -= 13

        page.line(MARGIN, 60, right, 60)
        page.text(MARGIN, 44, "Thank you for supporting independent artists on StickerNest.", 8, gray=0.45)
        page.text(right, 44, f"Page {number} of {len(chunks)}", 8, gray=0.45, align="right")
        pages.append(page)

    return build_pdf(pages)
