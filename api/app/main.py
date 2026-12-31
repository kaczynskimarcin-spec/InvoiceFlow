import os
import threading
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from .ksef import KsefClient, KsefError
from .payments import INVOICES, PaymentError, set_paid_amount
from .sync import SyncConflict, SyncResult, SyncRunning, synchronize
from .watcher import watch

INVOICE_COLUMNS = """id, status, processing_note, issues, ksef_number, permanent_storage_date, form_code,
    invoice_type, invoice_number, issue_date, due_date, bank_account, split_payment,
    paid, paid_at_issue, amount_due, paid_amount, declared_amount, remaining_amount,
    category, category_manual,
    seller_nip, seller_name, seller_address, buyer_id, buyer_name, buyer_address,
    currency, net_amount, vat_amount, gross_amount, created_at"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = threading.Event()
    if os.environ.get("KSEF_NIP") and os.environ.get("KSEF_TOKEN"):
        threading.Thread(target=watch, args=(stop, last_sync, sync), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="InvoiceFlow", lifespan=lifespan)
app.state.sync_error = None


def connect(**options) -> psycopg.Connection:
    # Adres i dane logowania pochodzą ze zmiennych PGHOST, PGUSER itd.
    return psycopg.connect(row_factory=dict_row, **options)


def last_sync() -> datetime | None:
    with connect() as connection:
        row = connection.execute("SELECT finished_at FROM ksef_sync").fetchone()
    return row["finished_at"] if row else None


@app.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/status")
def status():
    """Połączenie z KSeF widoczne w panelu."""
    with connect() as connection:
        source = connection.execute("SELECT nip, sample FROM ksef_sync").fetchone() or {"nip": None, "sample": False}
        newest = connection.execute("SELECT id, buyer_name FROM invoices ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "nip": source["nip"] or os.environ.get("KSEF_NIP") or None,
        "company": newest["buyer_name"] if newest else None,
        "connected": bool(os.environ.get("KSEF_NIP") and os.environ.get("KSEF_TOKEN")),
        "sample": source["sample"],
        "last_sync": last_sync(),
        "sync_error": app.state.sync_error,
        "newest_invoice": newest["id"] if newest else None,
    }


@app.post("/sync")
def sync() -> SyncResult:
    """Pobiera nowe faktury zakupowe z KSeF. Usługa robi to też sama co 15 minut."""
    try:
        result = _sync()
    except SyncRunning as error:
        raise HTTPException(409, str(error)) from error
    except SyncConflict as error:
        app.state.sync_error = str(error)
        raise HTTPException(409, str(error)) from error
    except KsefError as error:
        app.state.sync_error = str(error)
        raise HTTPException(502, str(error)) from error
    app.state.sync_error = None
    return result


def _sync() -> SyncResult:
    nip, token = os.environ.get("KSEF_NIP"), os.environ.get("KSEF_TOKEN")
    if not nip or not token:
        raise HTTPException(503, "Uzupełnij KSEF_NIP i KSEF_TOKEN w pliku .env")
    first_day = os.environ.get("KSEF_SYNC_FROM")
    sync_from = datetime.fromisoformat(first_day).replace(tzinfo=UTC) if first_day else None
    with connect(autocommit=True) as connection, KsefClient() as client:
        return synchronize(connection, client, nip, token, sync_from)


@app.get("/invoices")
def list_invoices():
    with connect() as connection:
        return connection.execute(
            f"SELECT {INVOICE_COLUMNS} FROM {INVOICES} ORDER BY issue_date DESC, id DESC"
        ).fetchall()


@app.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: int):
    with connect() as connection:
        invoice = connection.execute(
            f"SELECT {INVOICE_COLUMNS} FROM {INVOICES} WHERE id = %s", (invoice_id,)
        ).fetchone()
        if invoice is None:
            raise HTTPException(404, "Nie ma takiej faktury")
        invoice["items"] = connection.execute(
            """SELECT position, description, unit, quantity, unit_price, amount,
                      amounts_include_vat, vat_rate, before_correction
               FROM invoice_items WHERE invoice_id = %s ORDER BY position""",
            (invoice_id,),
        ).fetchall()
        invoice["payments"] = connection.execute(
            """SELECT id, amount, paid_on, from_invoice FROM payments
               WHERE invoice_id = %s ORDER BY paid_on, id""",
            (invoice_id,),
        ).fetchall()
    return invoice


@app.get("/invoices/{invoice_id}/xml")
def get_invoice_xml(invoice_id: int):
    with connect() as connection:
        invoice = connection.execute("SELECT xml FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    if invoice is None:
        raise HTTPException(404, "Nie ma takiej faktury")
    return Response(invoice["xml"], media_type="application/xml")


class StatusChange(BaseModel):
    status: Literal["needs_review", "approved"]


@app.put("/invoices/{invoice_id}/status", status_code=204)
def change_status(invoice_id: int, change: StatusChange) -> None:
    with connect() as connection:
        updated = connection.execute(
            "UPDATE invoices SET status = %s WHERE id = %s", (change.status, invoice_id)
        ).rowcount
    if not updated:
        raise HTTPException(404, "Nie ma takiej faktury")


class CategoryChange(BaseModel):
    category: Literal["fuel", "equipment", "services", "materials", "other"]


@app.put("/invoices/{invoice_id}/category", status_code=204)
def change_category(invoice_id: int, change: CategoryChange) -> None:
    """Następne faktury tego sprzedawcy dostaną tę samą kategorię."""
    with connect() as connection:
        updated = connection.execute(
            "UPDATE invoices SET category = %s, category_manual = true WHERE id = %s", (change.category, invoice_id)
        ).rowcount
    if not updated:
        raise HTTPException(404, "Nie ma takiej faktury")


class PaidAmount(BaseModel):
    amount: Decimal = Field(max_digits=18, decimal_places=2)
    paid_on: date


@app.put("/invoices/{invoice_id}/paid-amount", status_code=204)
def change_paid_amount(invoice_id: int, paid: PaidAmount) -> None:
    """Ustawia, ile łącznie zapłacono. Różnica trafia do historii wpłat."""
    try:
        with connect() as connection:
            found = set_paid_amount(connection, invoice_id, paid.amount, paid.paid_on)
    except PaymentError as error:
        raise HTTPException(409, str(error)) from error
    if not found:
        raise HTTPException(404, "Nie ma takiej faktury")


@app.delete("/invoices/{invoice_id}/payments/{payment_id}", status_code=204)
def delete_payment(invoice_id: int, payment_id: int) -> None:
    """Usuwa wpłatę dodaną w panelu. Zapłaty wykazane na fakturze zostają."""
    with connect() as connection:
        deleted = connection.execute(
            "DELETE FROM payments WHERE id = %s AND invoice_id = %s AND NOT from_invoice", (payment_id, invoice_id)
        ).rowcount
    if not deleted:
        raise HTTPException(404, "Nie ma takiej wpłaty")


# Na końcu, bo obsługuje wszystkie pozostałe adresy
app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
