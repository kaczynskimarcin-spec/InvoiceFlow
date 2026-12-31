"""Wpłaty do faktur. Pozostała kwota zawsze wynika z historii wpłat."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg

# Faktury z wyliczoną zapłatą. Korekta na minus ma ujemną kwotę, czyli zwrot od sprzedawcy.
INVOICES = """(
    SELECT invoices.*,
           CASE WHEN paid_at_issue THEN amount_due ELSE coalesce(total, 0) END AS paid_amount,
           CASE WHEN paid_at_issue THEN 0 ELSE amount_due - coalesce(total, 0) END AS remaining_amount,
           paid_at_issue OR amount_due = coalesce(total, 0) AS paid
    FROM invoices
    LEFT JOIN (SELECT invoice_id, sum(amount) AS total FROM payments GROUP BY invoice_id) AS sums
      ON sums.invoice_id = invoices.id
) AS invoices"""


class PaymentError(Exception):
    pass


def add_payment(connection: psycopg.Connection, invoice_id: int, amount: Decimal, paid_on: date) -> int | None:
    """Zwraca numer wpłaty albo None, gdy nie ma takiej faktury."""
    # Blokada, żeby dwie równoczesne wpłaty nie przekroczyły należności
    if not connection.execute("SELECT 1 FROM invoices WHERE id = %s FOR UPDATE", (invoice_id,)).fetchone():
        return None
    remaining = connection.execute(
        f"SELECT remaining_amount FROM {INVOICES} WHERE id = %s", (invoice_id,)
    ).fetchone()["remaining_amount"]
    if remaining == 0:
        raise PaymentError("Ta faktura jest już w całości zapłacona")
    if amount == 0 or (amount > 0) != (remaining > 0):
        raise PaymentError("Kwota wpłaty musi być większa od zera")
    if abs(amount) > abs(remaining):
        raise PaymentError(f"Do zapłaty zostało tylko {remaining:.2f}".replace(".", ","))
    # Serwer liczy czas w UTC, a w Polsce nowy dzień zaczyna się wcześniej
    if paid_on > datetime.now(UTC).date() + timedelta(days=1):
        raise PaymentError("Data wpłaty nie może być z przyszłości")
    return connection.execute(
        "INSERT INTO payments (invoice_id, amount, paid_on) VALUES (%s, %s, %s) RETURNING id",
        (invoice_id, amount, paid_on),
    ).fetchone()["id"]
