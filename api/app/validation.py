"""Kontrola faktur, której KSeF nie robi za nas.

KSeF odrzuca fakturę o tym samym numerze, ale nie porównuje kwot ani nie zauważy
tej samej faktury wystawionej ponownie pod inaczej zapisanym numerem.
"""

import re
from datetime import timedelta
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

CENT = Decimal("0.01")
# Numeracja często zaczyna się od nowa co rok, więc podobny numer sprzed roku to nie duplikat
DUPLICATE_RANGE = timedelta(days=180)


def valid_nip(nip: str) -> bool:
    if not re.fullmatch(r"\d{10}", nip):
        return False
    weighted = sum(weight * int(digit) for weight, digit in zip((6, 5, 7, 2, 3, 4, 5, 6, 7), nip, strict=False))
    return weighted % 11 == int(nip[9])


def number_key(number: str) -> list[str]:
    """FV/01/2026, fv 1-2026 i FV1/2026 to ten sam numer."""
    return [part.lstrip("0") or "0" for part in re.findall(r"\d+|[^\W\d_]+", number.upper())]


def _money(value: Decimal, currency: str) -> str:
    return f"{value:,.2f} {currency}".replace(",", " ").replace(".", ",")


def find_issues(invoice: dict, items: list[dict]) -> list[dict]:
    issues = []

    def report(code: str, message: str, *fields: str) -> None:
        issues.append({"code": code, "message": message, "fields": fields})

    if not valid_nip(invoice["seller_nip"]):
        report("nip", "NIP sprzedawcy ma błędną sumę kontrolną.", "seller_id")
    if invoice["due_date"] and not invoice["paid_at_issue"] and invoice["due_date"] < invoice["issue_date"]:
        report("due_date", "Termin płatności jest wcześniejszy niż data wystawienia.", "due", "issue")

    # Zaliczki, rozliczenia i korekty mają inne zasady sumowania
    if invoice["invoice_type"] == "Vat":
        currency, net, vat, gross = (invoice[name] for name in ("currency", "net_amount", "vat_amount", "gross_amount"))
        if vat is not None and abs(net + vat - gross) > 2 * CENT:
            report(
                "total",
                f"Netto i VAT dają razem {_money(net + vat, currency)}, a na fakturze jest {_money(gross, currency)}.",
                "gross",
            )
        for include_vat, field, name, expected in ((False, "net", "netto", net), (True, "gross", "brutto", gross)):
            comparable = items and all(
                item["amounts_include_vat"] == include_vat and item["amount"] is not None for item in items
            )
            if comparable:
                total = sum(item["amount"] for item in items)
                if abs(total - expected) > CENT * max(2, len(items)):
                    report(
                        "items",
                        f"Suma pozycji {name} to {_money(total, currency)}, a na fakturze jest {_money(expected, currency)}.",
                        field,
                    )
    return issues


def _items(connection: psycopg.Connection, invoice_id: int) -> list[dict]:
    return connection.execute(
        """SELECT description, quantity, amount, amounts_include_vat
           FROM invoice_items WHERE invoice_id = %s ORDER BY position""",
        (invoice_id,),
    ).fetchall()


def find_duplicate(connection: psycopg.Connection, invoice: dict, items: list[dict]) -> dict | None:
    """Uwagę dostaje faktura późniejsza, wcześniejsza pozostaje bez zmian."""
    if invoice["invoice_type"].startswith("Kor"):
        return None
    earlier = connection.execute(
        """SELECT id, invoice_number, issue_date, currency, gross_amount FROM invoices
           WHERE seller_nip = %(seller_nip)s AND invoice_type NOT LIKE 'Kor%%'
             AND (permanent_storage_date, id) < (%(permanent_storage_date)s, %(id)s)
             AND issue_date BETWEEN %(first)s AND %(last)s
           ORDER BY permanent_storage_date, id""",
        invoice | {"first": invoice["issue_date"] - DUPLICATE_RANGE, "last": invoice["issue_date"] + DUPLICATE_RANGE},
    ).fetchall()
    key = number_key(invoice["invoice_number"])
    for other in earlier:
        if number_key(other["invoice_number"]) == key:
            reason, fields = "ma ten sam numer w innym zapisie", ["number"]
        elif (
            items
            and all(other[name] == invoice[name] for name in ("issue_date", "currency", "gross_amount"))
            and _items(connection, other["id"]) == items
        ):
            reason, fields = "ma tę samą datę, kwotę i pozycje", ["number", "gross"]
        else:
            continue
        return {
            "code": "duplicate",
            "message": f"Możliwy duplikat: faktura {other['invoice_number']} od tego sprzedawcy {reason}.",
            "fields": fields,
            "invoice_id": other["id"],
        }
    return None


def check_new_invoices(connection: psycopg.Connection) -> None:
    """Sprawdza faktury, które nie były jeszcze sprawdzane. Decyzji użytkownika nie zmienia."""
    waiting = connection.execute(
        "SELECT * FROM invoices WHERE checked_at IS NULL ORDER BY permanent_storage_date, id"
    ).fetchall()
    for invoice in waiting:
        items = _items(connection, invoice["id"])
        issues = find_issues(invoice, items)
        if duplicate := find_duplicate(connection, invoice, items):
            issues.append(duplicate)
        connection.execute(
            """UPDATE invoices SET issues = %s, checked_at = now(),
                 status = CASE WHEN status = 'new' AND %s THEN 'needs_review' ELSE status END
               WHERE id = %s""",
            (Jsonb(issues), bool(issues), invoice["id"]),
        )
