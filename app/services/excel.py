from __future__ import annotations

from io import BytesIO
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter


def _auto_fit_columns(ws, max_col: int, min_width: int = 10, max_width: int = 46):
    for col in range(1, max_col + 1):
        letter = get_column_letter(col)
        best = 0
        for cell in ws[letter]:
            if cell.value is None:
                continue
            best = max(best, len(str(cell.value)))
        ws.column_dimensions[letter].width = max(min_width, min(max_width, best + 2))


def _as_float(x, default: float = 0.0) -> float:
    try:
        if x is None:
            return default
        return float(x)
    except Exception:
        return default


# ================
# Общий отчет (категория): только счета
# ================

def make_report_xlsx(rows: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Отчет"

    header_font = Font(bold=True)
    center = Alignment(vertical="center", wrap_text=True)

    fill_paid = PatternFill("solid", fgColor="E6F4EA")
    fill_unpaid = PatternFill("solid", fgColor="FCE8E6")

    # Summary
    total_unpaid = 0.0
    total_paid = 0.0
    for r in rows:
        total = _as_float(r.get("amount"))
        paid = _as_float(r.get("paid_amount"))
        remaining = _as_float(r.get("remaining"), total - paid)
        if remaining > 0:
            total_unpaid += remaining
        total_paid += paid

    ws["A1"] = "Сводка"
    ws["A1"].font = header_font
    ws["A2"] = "Количество счетов"
    ws["B2"] = len(rows)
    ws["A3"] = "Оплачено всего"
    ws["B3"] = total_paid
    ws["B3"].number_format = "0.00"
    ws["A4"] = "Текущий долг (непогашено)"
    ws["B4"] = total_unpaid
    ws["B4"].number_format = "0.00"
    ws["A5"] = "Сформировано"
    ws["B5"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    headers = [
        "ID счета",
        "Человек",
        "Категория",
        "Дата",
        "Цена",
        "Количество",
        "База (с учетом отката)",
        "Откат 5%",
        "Доп. услуги",
        "Итог",
        "Оплачено",
        "Остаток",
        "Статус",
        "Описание",
    ]

    start_row = 7
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=start_row, column=i, value=h)
        c.font = header_font
        c.alignment = center

    row_idx = start_row + 1
    for r in rows:
        invoice_id = r.get("invoice_id")
        person = r.get("person_name", "")
        category = r.get("category_name", "")
        issued_at = r.get("issued_at", "")

        unit_price = _as_float(r.get("unit_price"))
        quantity = _as_float(r.get("quantity"))
        extra = _as_float(r.get("extra_services"))
        cashback5 = int(_as_float(r.get("cashback5")))
        total = _as_float(r.get("amount"))
        paid = _as_float(r.get("paid_amount"))
        remaining = _as_float(r.get("remaining"), total - paid)

        base = unit_price * quantity
        if cashback5:
            base *= 0.95

        status = "Погашен" if remaining <= 0.0000001 else "Не погашен"
        desc = r.get("description") or ""

        values = [
            invoice_id, person, category, issued_at,
            unit_price, quantity, base,
            "Да" if cashback5 else "Нет",
            extra, total, paid, remaining,
            status, desc
        ]

        for col, v in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col, value=v)
            cell.alignment = center
            if col in (5, 6, 7, 9, 10, 11, 12):
                cell.number_format = "0.00"

        row_fill = fill_paid if status == "Погашен" else fill_unpaid
        for col in range(1, len(headers) + 1):
            ws.cell(row=row_idx, column=col).fill = row_fill

        row_idx += 1

    ws.freeze_panes = ws["A8"]
    _auto_fit_columns(ws, max_col=len(headers))

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================
# Отчет по человеку: 2 листа (Счета + Пополнения)
# ================

def make_person_report_xlsx(person_name: str, invoices: list[dict], payments: list[dict]) -> bytes:
    wb = Workbook()

    # --- Sheet 1: Счета ---
    ws = wb.active
    ws.title = "Счета"

    header_font = Font(bold=True)
    center = Alignment(vertical="center", wrap_text=True)

    fill_paid = PatternFill("solid", fgColor="E6F4EA")
    fill_unpaid = PatternFill("solid", fgColor="FCE8E6")

    total_unpaid = 0.0
    total_paid = 0.0
    for r in invoices:
        total = _as_float(r.get("amount"))
        paid = _as_float(r.get("paid_amount"))
        remaining = _as_float(r.get("remaining"), total - paid)
        if remaining > 0:
            total_unpaid += remaining
        total_paid += paid

    ws["A1"] = "Отчет по человеку"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "Человек"
    ws["B2"] = person_name
    ws["A3"] = "Количество счетов"
    ws["B3"] = len(invoices)
    ws["A4"] = "Оплачено всего"
    ws["B4"] = total_paid
    ws["B4"].number_format = "0.00"
    ws["A5"] = "Текущий долг (непогашено)"
    ws["B5"] = total_unpaid
    ws["B5"].number_format = "0.00"
    ws["A6"] = "Сформировано"
    ws["B6"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    headers = [
        "ID счета",
        "Категория",
        "Дата",
        "Цена",
        "Количество",
        "База (с учетом отката)",
        "Откат 5%",
        "Доп. услуги",
        "Итог",
        "Оплачено",
        "Остаток",
        "Статус",
        "Описание",
    ]

    start_row = 8
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=start_row, column=i, value=h)
        c.font = header_font
        c.alignment = center

    row_idx = start_row + 1
    for r in invoices:
        category = r.get("category_name", "")
        issued_at = r.get("issued_at", "")

        unit_price = _as_float(r.get("unit_price"))
        quantity = _as_float(r.get("quantity"))
        extra = _as_float(r.get("extra_services"))
        cashback5 = int(_as_float(r.get("cashback5")))
        total = _as_float(r.get("amount"))
        paid = _as_float(r.get("paid_amount"))
        remaining = _as_float(r.get("remaining"), total - paid)

        base = unit_price * quantity
        if cashback5:
            base *= 0.95

        status = "Погашен" if remaining <= 0.0000001 else "Не погашен"
        desc = r.get("description") or ""

        values = [
            r.get("invoice_id"),
            category,
            issued_at,
            unit_price,
            quantity,
            base,
            "Да" if cashback5 else "Нет",
            extra,
            total,
            paid,
            remaining,
            status,
            desc,
        ]

        for col, v in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col, value=v)
            cell.alignment = center
            if col in (4, 5, 6, 8, 9, 10, 11):
                cell.number_format = "0.00"

        row_fill = fill_paid if status == "Погашен" else fill_unpaid
        for col in range(1, len(headers) + 1):
            ws.cell(row=row_idx, column=col).fill = row_fill

        row_idx += 1

    ws.freeze_panes = ws["A9"]
    _auto_fit_columns(ws, max_col=len(headers))

    # --- Sheet 2: Пополнения ---
    ws2 = wb.create_sheet(title="Пополнения")

    ws2["A1"] = "Пополнения"
    ws2["A1"].font = Font(bold=True, size=14)
    ws2["A2"] = "Человек"
    ws2["B2"] = person_name
    ws2["A3"] = "Количество пополнений"
    ws2["B3"] = len(payments)
    ws2["A4"] = "Сформировано"
    ws2["B4"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    pay_headers = ["ID", "Дата", "Сумма", "Админ", "Комментарий"]
    start_row2 = 6
    for i, h in enumerate(pay_headers, start=1):
        c = ws2.cell(row=start_row2, column=i, value=h)
        c.font = header_font
        c.alignment = center

    row_idx2 = start_row2 + 1
    total_topups = 0.0
    for p in payments:
        amt = _as_float(p.get("amount"))
        total_topups += amt
        vals = [
            p.get("payment_id"),
            p.get("created_at", ""),
            amt,
            p.get("admin_username") or "",
            p.get("note") or "",
        ]
        for col, v in enumerate(vals, start=1):
            cell = ws2.cell(row=row_idx2, column=col, value=v)
            cell.alignment = center
            if col == 3:
                cell.number_format = "0.00"
        row_idx2 += 1

    ws2["A5"] = "Пополнено всего"
    ws2["B5"] = total_topups
    ws2["B5"].number_format = "0.00"

    ws2.freeze_panes = ws2["A7"]
    _auto_fit_columns(ws2, max_col=len(pay_headers))

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
