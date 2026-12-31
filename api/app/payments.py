"""Wpłaty do faktur. Pozostała kwota zawsze wynika z historii wpłat."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg

# Faktury z wyliczoną zapłatą. Korekta na minus ma ujemną kwotę, czyli zwrot od sprzedawcy.
INVOICES = """(
    SELECT invoices.*,
           CASE WHEN paid_at_issue THEN amount_due ELSE coalesce(total, 0) END AS paid_amount,
           CASE WHEN paid_at_issue THEN amount_due ELSE coalesce(declared, 0) END AS declared_amount,
           CASE WHEN paid_at_issue THEN 0 ELSE amount_due - coalesce(total, 0) END AS remaining_amount,
           paid_at_issue OR amount_due = coalesce(total, 0) AS paid
    FROM invoices
    LEFT JOIN (
        SELECT invoice_id, sum(amount) AS total, sum(amount) FILTER (WHERE from_invoice) AS declared
        FROM payments GROUP BY invoice_id
    ) AS sums ON sums.invoice_id = invoices.id
) AS invoices"""


class PaymentError(Exception):
    pass


def set_paid_amount(connection: psycopg.Connection, invoice_id: int, amount: Decimal, paid_on: date) -> bool:
    """Ustawia, ile łącznie zapłacono. Zwraca False, gdy nie ma takiej faktury.

    Zwiększenie dopisuje do historii wpłatę na różnicę, a zmniejszenie cofa ostatnio dodane wpłaty.
    """
    # Blokada, żeby dwie równoczesne zmiany nie policzyły różnicy od tej samej kwoty
    if not connection.execute("SELECT 1 FROM invoices WHERE id = %s FOR UPDATE", (invoice_id,)).fetchone():
        return False
    invoice = connection.execute(
        f"SELECT amount_due, paid_amount, declared_amount, paid_at_issue FROM {INVOICES} WHERE id = %s", (invoice_id,)
    ).fetchone()
    due, declared = invoice["amount_due"], invoice["declared_amount"]
    if invoice["paid_at_issue"]:
        raise PaymentError("Sprzedawca wykazał tę fakturę jako zapłaconą")
    if not min(0, due) <= amount <= max(0, due):
        raise PaymentError(f"Zapłacona kwota musi mieścić się między 0 a {due:.2f}".replace(".", ","))
    if abs(amount) < abs(declared):
        raise PaymentError(f"Sprzedawca wykazał na fakturze wpłatę {declared:.2f}".replace(".", ","))
    # Serwer liczy czas w UTC, a w Polsce nowy dzień zaczyna się wcześniej
    if paid_on > datetime.now(UTC).date() + timedelta(days=1):
        raise PaymentError("Data wpłaty nie może być z przyszłości")

    change = amount - invoice["paid_amount"]
    if change and (change > 0) == (due > 0):
        connection.execute(
            "INSERT INTO payments (invoice_id, amount, paid_on) VALUES (%s, %s, %s)", (invoice_id, change, paid_on)
        )
    elif change:
        _take_back(connection, invoice_id, -change)
    return True


def _take_back(connection: psycopg.Connection, invoice_id: int, excess: Decimal) -> None:
    payments = connection.execute(
        "SELECT id, amount FROM payments WHERE invoice_id = %s AND NOT from_invoice ORDER BY id DESC", (invoice_id,)
    ).fetchall()
    for payment in payments:
        if abs(payment["amount"]) > abs(excess):
            connection.execute("UPDATE payments SET amount = amount - %s WHERE id = %s", (excess, payment["id"]))
            return
        connection.execute("DELETE FROM payments WHERE id = %s", (payment["id"],))
        excess -= payment["amount"]
        if not excess:
            return
