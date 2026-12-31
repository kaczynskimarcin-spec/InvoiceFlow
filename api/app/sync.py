"""Przyrostowe pobieranie faktur zakupowych z KSeF do bazy.

Punkt `synced_to` przesuwa się dopiero po zapisaniu całego okna. Każda faktura
to osobna transakcja, więc przerwana synchronizacja wznawia się bez strat.
"""

import base64
import hashlib
from dataclasses import astuple, dataclass
from datetime import UTC, datetime, timedelta

import psycopg

from .categories import categorize_new_invoices
from .fa import Details, UnsupportedInvoice, parse
from .ksef import KsefClient, KsefError, RateLimited
from .validation import check_new_invoices

FIRST_SYNC = timedelta(days=30)
WINDOW = timedelta(days=90)
LOCK_ID = 7_305_001
RANGE_NOT_AVAILABLE_YET = 21183


class SyncConflict(Exception):
    pass


class SyncRunning(SyncConflict):
    pass


@dataclass
class SyncResult:
    fetched: int = 0
    complete: bool = True
    retry_after: int | None = None


def synchronize(
    connection: psycopg.Connection,
    client: KsefClient,
    environment: str,
    nip: str,
    token: str,
    sync_from: datetime | None = None,
) -> SyncResult:
    """Wymaga połączenia w trybie autocommit."""
    if not connection.execute("SELECT pg_try_advisory_lock(%s) AS locked", (LOCK_ID,)).fetchone()["locked"]:
        raise SyncRunning("Synchronizacja już trwa")
    try:
        start = _start(connection, environment, nip, sync_from)
        result = SyncResult()
        check_new_invoices(connection)
        categorize_new_invoices(connection)
        try:
            client.login(nip, token)
            while True:
                now = datetime.now(UTC)
                end = start + WINDOW if start + WINDOW < now else None
                start = _window(connection, client, start, end, result)
                connection.execute("UPDATE ksef_sync SET synced_to = %s", (start,))
                if end is None:
                    break
            connection.execute("UPDATE ksef_sync SET finished_at = now()")
        except RateLimited as limit:
            result.complete, result.retry_after = False, limit.retry_after
        return result
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))


def _start(connection, environment: str, nip: str, sync_from: datetime | None) -> datetime:
    connection.execute(
        "INSERT INTO ksef_sync (environment, nip, synced_to) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        (environment, nip, sync_from or datetime.now(UTC) - FIRST_SYNC),
    )
    state = connection.execute("SELECT environment, nip, synced_to FROM ksef_sync").fetchone()
    if (state["environment"], state["nip"]) != (environment, nip):
        raise SyncConflict(
            f"Baza zawiera faktury NIP {state['nip']} ze środowiska {state['environment']}. "
            "Dla innej firmy lub środowiska użyj osobnej bazy."
        )
    return state["synced_to"]


def _window(connection, client: KsefClient, start: datetime, end: datetime | None, result: SyncResult) -> datetime:
    """Zapisuje faktury z okna i zwraca moment, od którego zaczyna się następne."""
    page = 0
    while True:
        try:
            found = client.purchase_invoices(start, end, page)
        except KsefError as error:
            if RANGE_NOT_AVAILABLE_YET in error.codes:
                return start
            raise
        for metadata in found["invoices"]:
            result.fetched += _save(connection, client, metadata)
        if not found["hasMore"]:
            complete_to = datetime.fromisoformat(found["permanentStorageHwmDate"])
            return max(start, min(complete_to, end) if end else complete_to)
        if found["isTruncated"]:
            last = datetime.fromisoformat(found["invoices"][-1]["permanentStorageDate"])
            if last <= start:
                raise KsefError("KSeF zwrócił zbyt wiele faktur z jednej chwili")
            start, page = last, 0
        else:
            page += 1


def _save(connection, client: KsefClient, metadata: dict) -> bool:
    number = metadata["ksefNumber"]
    if connection.execute("SELECT 1 FROM invoices WHERE ksef_number = %s", (number,)).fetchone():
        return False
    xml = client.invoice_xml(number)
    if base64.b64encode(hashlib.sha256(xml).digest()).decode() != metadata["invoiceHash"]:
        raise KsefError(f"Skrót faktury {number} nie zgadza się z metadanymi")

    status, note = "new", None
    try:
        details = parse(xml)
    except UnsupportedInvoice as error:
        status, note, details = "needs_review", f"Nie odczytano szczegółów: {error}", Details()
        details.vat_amount = metadata["vatAmount"] if metadata["currency"] == "PLN" else None

    row = {
        "status": status,
        "processing_note": note,
        "ksef_number": number,
        "permanent_storage_date": metadata["permanentStorageDate"],
        "form_code": metadata["formCode"]["systemCode"],
        "xml": xml,
        "invoice_type": metadata["invoiceType"],
        "invoice_number": metadata["invoiceNumber"],
        "issue_date": metadata["issueDate"],
        "due_date": details.due_date,
        "paid_at_issue": details.paid_at_issue,
        "amount_due": metadata["grossAmount"] if details.amount_due is None else details.amount_due,
        "bank_account": details.bank_account,
        "split_payment": details.split_payment,
        "seller_nip": metadata["seller"]["nip"],
        "seller_name": metadata["seller"].get("name"),
        "seller_address": details.seller_address,
        "buyer_id": metadata["buyer"]["identifier"].get("value"),
        "buyer_name": metadata["buyer"].get("name"),
        "buyer_address": details.buyer_address,
        "currency": metadata["currency"],
        "net_amount": metadata["netAmount"],
        "vat_amount": details.vat_amount,
        "gross_amount": metadata["grossAmount"],
    }
    with connection.transaction():
        invoice_id = connection.execute(
            f"""INSERT INTO invoices ({", ".join(row)})
                VALUES ({", ".join(f"%({name})s" for name in row)}) RETURNING id""",
            row,
        ).fetchone()["id"]
        with connection.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO invoice_items
                     (invoice_id, position, description, unit, quantity, unit_price, amount,
                      amounts_include_vat, vat_rate, before_correction)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(invoice_id, position, *astuple(item)) for position, item in enumerate(details.items, start=1)],
            )
            cursor.executemany(
                "INSERT INTO payments (invoice_id, amount, paid_on, from_invoice) VALUES (%s, %s, %s, true)",
                [(invoice_id, amount, paid_on) for amount, paid_on in details.partial_payments],
            )
        check_new_invoices(connection)
        categorize_new_invoices(connection)
    return True
