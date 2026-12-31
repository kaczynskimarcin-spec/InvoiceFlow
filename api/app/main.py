import os
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import BaseModel

from .ksef import BASE_URLS, KsefClient, KsefError
from .sync import SyncConflict, SyncResult, SyncRunning, synchronize
from .watcher import watch

INVOICE_COLUMNS = """id, status, processing_note, issues, ksef_number, permanent_storage_date, form_code,
    invoice_type, invoice_number, issue_date, due_date, paid, bank_account, split_payment,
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
        newest = connection.execute("SELECT max(id) AS id FROM invoices").fetchone()["id"]
    return {
        "environment": os.environ.get("KSEF_ENV") or "test",
        "nip": os.environ.get("KSEF_NIP") or None,
        "last_sync": last_sync(),
        "sync_error": app.state.sync_error,
        "newest_invoice": newest,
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
    environment = os.environ.get("KSEF_ENV") or "test"
    nip, token = os.environ.get("KSEF_NIP"), os.environ.get("KSEF_TOKEN")
    if environment not in BASE_URLS:
        raise HTTPException(503, "KSEF_ENV musi mieć wartość test, demo albo prod")
    if not nip or not token:
        raise HTTPException(503, "Uzupełnij KSEF_NIP i KSEF_TOKEN w pliku .env")
    first_day = os.environ.get("KSEF_SYNC_FROM")
    sync_from = datetime.fromisoformat(first_day).replace(tzinfo=UTC) if first_day else None
    with connect(autocommit=True) as connection, KsefClient(environment) as client:
        return synchronize(connection, client, environment, nip, token, sync_from)


@app.get("/invoices")
def list_invoices():
    with connect() as connection:
        return connection.execute(
            f"SELECT {INVOICE_COLUMNS} FROM invoices ORDER BY issue_date DESC, id DESC"
        ).fetchall()


@app.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: int):
    with connect() as connection:
        invoice = connection.execute(
            f"SELECT {INVOICE_COLUMNS} FROM invoices WHERE id = %s", (invoice_id,)
        ).fetchone()
        if invoice is None:
            raise HTTPException(404, "Nie ma takiej faktury")
        invoice["items"] = connection.execute(
            """SELECT position, description, unit, quantity, unit_price, amount,
                      amounts_include_vat, vat_rate, before_correction
               FROM invoice_items WHERE invoice_id = %s ORDER BY position""",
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


class PaymentChange(BaseModel):
    paid: bool


@app.put("/invoices/{invoice_id}/paid", status_code=204)
def change_payment(invoice_id: int, change: PaymentChange) -> None:
    with connect() as connection:
        updated = connection.execute(
            "UPDATE invoices SET paid = %s WHERE id = %s", (change.paid, invoice_id)
        ).rowcount
    if not updated:
        raise HTTPException(404, "Nie ma takiej faktury")


# Na końcu, bo obsługuje wszystkie pozostałe adresy
app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
