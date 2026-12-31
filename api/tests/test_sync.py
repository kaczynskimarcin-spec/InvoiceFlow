import base64
import hashlib
import json
import os
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import app.examples as examples
import app.main as main
import httpx
import psycopg
import pytest
from app.ksef import KsefClient
from app.validation import valid_nip
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from samples import fa3

TEST_DB = "invoiceflow_test"
SELLER, BUYER = "1111111111", "2222222222"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def certificate() -> str:
    name, now = x509.Name([]), datetime.now(UTC)
    built = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(KEY.public_key()).serial_number(1)
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
        .sign(KEY, hashes.SHA256())
    )  # fmt: skip
    return base64.b64encode(built.public_bytes(serialization.Encoding.DER)).decode()


CERTIFICATE = certificate()


class FakeKsef:
    """Odpowiada jak API KSeF, z małymi stronami, żeby sprawdzić stronicowanie."""

    page_size = 2

    def __init__(self):
        self.invoices, self.queries, self.downloads = [], [], []
        self.token = "sekret"
        self.download_limit = None
        self.hwm = datetime.now(UTC)

    def add(self, number: int, xml: bytes | None = None, form="FA (3)", **changes):
        items = [("Usługi doradcze", "godz.", str(number), "100.00"), ("Licencja", "szt.", "1", "50.00")]
        xml = xml or fa3(SELLER, BUYER, f"FV/{number}", items, currency=changes.get("currency", "PLN"))
        net = Decimal(100 * number + 50)
        self.invoices.append(
            {
                "ksefNumber": f"{SELLER}-20261230-{number:012X}-AA",
                "invoiceNumber": f"FV/{number}",
                "issueDate": "2026-12-30",
                "permanentStorageDate": (self.hwm - timedelta(hours=1)).isoformat(),
                "seller": {"nip": SELLER, "name": "Żółta Łódź"},
                "buyer": {"identifier": {"type": "Nip", "value": BUYER}, "name": "Firma"},
                "netAmount": float(net), "vatAmount": float(net * Decimal("0.23")),
                "grossAmount": float(net * Decimal("1.23")), "currency": "PLN",
                "invoiceType": "Vat", "formCode": {"systemCode": form, "schemaVersion": "1-0E", "value": "FA"},
                "invoiceHash": base64.b64encode(hashlib.sha256(xml).digest()).decode(),
                "xml": xml,
            }
            | changes
        )  # fmt: skip

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v2")
        now = datetime.now(UTC)
        if path == "/security/public-key-certificates":
            item = {"certificate": CERTIFICATE, "publicKeyId": "key", "usage": ["KsefTokenEncryption"]}
            dates = {"validFrom": (now - timedelta(1)).isoformat(), "validTo": (now + timedelta(1)).isoformat()}
            return httpx.Response(200, json=[item | dates])
        if path == "/auth/challenge":
            return httpx.Response(200, json={"challenge": "c", "timestampMs": 123})
        if path == "/auth/ksef-token":
            oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
            secret = KEY.decrypt(base64.b64decode(json.loads(request.content)["encryptedToken"]), oaep).decode()
            self.login_ok = secret == f"{self.token}|123"
            return httpx.Response(202, json={"referenceNumber": "ref", "authenticationToken": {"token": "op"}})
        if path == "/auth/rev2/ref":
            ok = {"code": 200, "description": "OK"}
            bad = {"code": 450, "description": "Uwierzytelnianie zakończone niepowodzeniem", "details": ["Zły token."]}
            return httpx.Response(200, json={"status": ok if self.login_ok else bad})
        if path == "/auth/token/redeem":
            return httpx.Response(200, json={"accessToken": {"token": "access"}})

        assert request.headers["Authorization"] == "Bearer access"
        if path == "/invoices/query/metadata":
            body = json.loads(request.content)
            self.queries.append(body)
            assert body["subjectType"] == "Subject2"
            start = datetime.fromisoformat(body["dateRange"]["from"])
            end = datetime.fromisoformat(body["dateRange"].get("to", self.hwm.isoformat()))
            found = [i for i in self.invoices if start <= datetime.fromisoformat(i["permanentStorageDate"]) <= end]
            first = int(request.url.params["pageOffset"]) * self.page_size
            page = found[first : first + self.page_size]
            return httpx.Response(
                200,
                json={
                    "hasMore": first + self.page_size < len(found),
                    "isTruncated": False,
                    "permanentStorageHwmDate": min(end, self.hwm).isoformat(),
                    "invoices": [{k: v for k, v in i.items() if k != "xml"} for i in page],
                },
            )
        number = path.removeprefix("/invoices/ksef/")
        if self.download_limit is not None and len(self.downloads) >= self.download_limit:
            return httpx.Response(429, headers={"Retry-After": "1800"})
        self.downloads.append(number)
        return httpx.Response(200, content=next(i["xml"] for i in self.invoices if i["ksefNumber"] == number))


@pytest.fixture(scope="module")
def database():
    """Testy piszą do osobnej bazy, tworzonej i usuwanej na czas przebiegu."""
    source = os.environ["PGDATABASE"]
    with psycopg.connect(dbname=source, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
        with psycopg.connect(dbname=TEST_DB) as connection:
            for migration in sorted(Path("/db/migrations").glob("*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"))
        os.environ["PGDATABASE"] = TEST_DB
        yield
        os.environ["PGDATABASE"] = source
        admin.execute(f"DROP DATABASE {TEST_DB} WITH (FORCE)")


@pytest.fixture
def ksef(database, monkeypatch):
    with psycopg.connect() as connection:
        connection.execute("TRUNCATE invoices, invoice_items, payments, ksef_sync")
    fake = FakeKsef()
    for name, value in {"KSEF_NIP": BUYER, "KSEF_TOKEN": "sekret", "KSEF_SYNC_FROM": ""}.items():
        monkeypatch.setenv(name, value)
    main.app.state.sync_error = None
    monkeypatch.setattr(
        main, "KsefClient", lambda: KsefClient(transport=httpx.MockTransport(fake), sleep=lambda _: None)
    )
    return fake


@pytest.fixture
def client():
    return TestClient(main.app)


def test_downloads_only_new_invoices(ksef, client):
    for number in range(1, 6):
        ksef.add(number)
    assert client.post("/sync").json() == {"fetched": 5, "complete": True, "retry_after": None}

    invoices = client.get("/invoices").json()
    assert len(invoices) == 5
    invoice = client.get(f"/invoices/{invoices[-1]['id']}").json()
    assert (invoice["status"], invoice["invoice_number"], invoice["seller_name"]) == ("new", "FV/1", "Żółta Łódź")
    assert (invoice["net_amount"], invoice["gross_amount"]) == (150, 184.5)
    assert [item["description"] for item in invoice["items"]] == ["Usługi doradcze", "Licencja"]
    assert client.get(f"/invoices/{invoice['id']}/xml").content == ksef.invoices[0]["xml"]

    # Kolejna synchronizacja zaczyna tam, gdzie skończyła poprzednia
    previous_hwm, ksef.hwm = ksef.hwm, ksef.hwm + timedelta(hours=2)
    ksef.add(6)
    assert client.post("/sync").json()["fetched"] == 1
    assert datetime.fromisoformat(ksef.queries[-1]["dateRange"]["from"]) == previous_hwm
    assert len(ksef.downloads) == 6


def test_resumes_after_rate_limit(ksef, client):
    for number in range(1, 4):
        ksef.add(number)
    ksef.download_limit = 2
    assert client.post("/sync").json() == {"fetched": 2, "complete": False, "retry_after": 1800}
    ksef.download_limit = None
    assert client.post("/sync").json() == {"fetched": 1, "complete": True, "retry_after": None}
    assert len(ksef.downloads) == len(set(ksef.downloads)) == 3


def test_long_history_is_split_into_windows(ksef, client, monkeypatch):
    monkeypatch.setenv("KSEF_SYNC_FROM", f"{datetime.now(UTC) - timedelta(days=200):%Y-%m-%d}")
    ksef.add(1)
    assert client.post("/sync").json()["fetched"] == 1
    ranges = [query["dateRange"] for query in ksef.queries]
    assert len(ranges) == 3
    assert [r["from"] for r in ranges[1:]] == [r["to"] for r in ranges[:-1]]


def test_unknown_schema_goes_to_review(ksef, client):
    ksef.add(1, xml=b"<Invoice/>", form="PEF (3)")
    assert client.post("/sync").json()["fetched"] == 1
    invoice = client.get("/invoices").json()[0]
    assert (invoice["status"], invoice["gross_amount"]) == ("needs_review", 184.5)


def test_reports_problems(ksef, client, monkeypatch):
    ksef.add(1)
    ksef.invoices[0]["invoiceHash"] = "inny"
    response = client.post("/sync")
    assert (response.status_code, client.get("/invoices").json()) == (502, [])
    assert "Skrót" in response.json()["detail"]

    ksef.token = "nowy"
    response = client.post("/sync")
    assert response.status_code == 502
    assert "Zły token" in response.json()["detail"]
    assert "Zły token" in client.get("/status").json()["sync_error"]

    monkeypatch.setenv("KSEF_NIP", "3333333333")
    assert client.post("/sync").status_code == 409
    monkeypatch.setenv("KSEF_TOKEN", "")
    assert client.post("/sync").status_code == 503
    assert client.get("/invoices/999999").status_code == 404


def test_panel_and_status_change(ksef, client):
    assert client.get("/status").json() == {
        "nip": BUYER, "company": None, "connected": True, "sample": False,
        "last_sync": None, "sync_error": None, "newest_invoice": None,
    }  # fmt: skip
    ksef.add(1)
    client.post("/sync")
    current = client.get("/status").json()
    assert current["last_sync"] and current["newest_invoice"] == client.get("/invoices").json()[0]["id"]
    path = f"/invoices/{client.get('/invoices').json()[0]['id']}"
    for status in ("approved", "needs_review"):
        assert client.put(f"{path}/status", json={"status": status}).status_code == 204
        assert client.get(path).json()["status"] == status
    assert client.put(f"{path}/status", json={"status": "inny"}).status_code == 422
    assert client.put("/invoices/999999/status", json={"status": "approved"}).status_code == 404
    assert "InvoiceFlow" in client.get("/").text


def by_number(client):
    return {invoice["invoice_number"]: invoice for invoice in client.get("/invoices").json()}


def test_flags_wrong_totals_and_dates(ksef, client):
    ksef.add(1)
    ksef.add(2, grossAmount=999.99)
    ksef.add(3, netAmount=400.00, grossAmount=480.50)
    ksef.add(4, issueDate="2099-01-01")
    ksef.add(5, seller={"nip": "1111111112", "name": "X"})
    ksef.add(6, invoiceType="Roz", grossAmount=1)
    client.post("/sync")
    found = {n: (i["status"], [issue["code"] for issue in i["issues"]]) for n, i in by_number(client).items()}
    assert found == {
        "FV/1": ("new", []),
        "FV/2": ("needs_review", ["total"]),
        "FV/3": ("needs_review", ["items"]),
        "FV/4": ("needs_review", ["due_date"]),
        "FV/5": ("needs_review", ["nip"]),
        "FV/6": ("new", []),
    }
    assert "307,50 PLN, a na fakturze jest 999,99 PLN" in by_number(client)["FV/2"]["issues"][0]["message"]


def test_flags_later_duplicate_only(ksef, client):
    ksef.add(1)
    ksef.add(2, invoiceNumber="fv 01")  # ten sam numer w innym zapisie
    ksef.add(3)
    same = ksef.invoices[2]
    ksef.add(3, ksefNumber=f"{SELLER}-20261230-0000000000FF-AA", invoiceNumber="A/77")  # ta sama treść, inny numer
    ksef.add(4, invoiceNumber="FV/1", issueDate="2025-12-30")  # numeracja z poprzedniego roku
    ksef.add(5, invoiceNumber="FV/1", invoiceType="Kor")
    client.post("/sync")
    invoices = client.get("/invoices").json()
    duplicates = {i["invoice_number"]: i["issues"][0]["invoice_id"] for i in invoices if i["issues"]}
    first = next(i for i in invoices if i["ksef_number"] == ksef.invoices[0]["ksefNumber"])
    third = next(i for i in invoices if i["ksef_number"] == same["ksefNumber"])
    assert duplicates == {"fv 01": first["id"], "A/77": third["id"]}


def test_existing_invoices_are_checked_without_undoing_decisions(ksef, client):
    ksef.add(1, grossAmount=1)
    ksef.add(2, grossAmount=2)
    client.post("/sync")
    with psycopg.connect() as connection:
        connection.execute("UPDATE invoices SET checked_at = NULL, issues = '[]', status = 'new'")
        connection.execute("UPDATE invoices SET status = 'approved' WHERE invoice_number = 'FV/2'")
    client.post("/sync")
    invoices = by_number(client)
    assert [invoices[n]["status"] for n in ("FV/1", "FV/2")] == ["needs_review", "approved"]
    assert all(len(invoice["issues"]) == 1 for invoice in invoices.values())


def test_foreign_currency_uses_vat_from_invoice(ksef, client):
    ksef.add(1, currency="EUR", vatAmount=146.63)  # metadane podają VAT w PLN
    ksef.add(2, xml=b"<Invoice/>", form="PEF (3)", currency="EUR")
    client.post("/sync")
    invoices = by_number(client)
    assert (invoices["FV/1"]["vat_amount"], invoices["FV/1"]["issues"]) == (34.5, [])
    assert invoices["FV/2"]["vat_amount"] is None


def test_new_invoice_arrives_without_a_click(ksef):
    ksef.add(1, grossAmount=1)
    with TestClient(main.app) as running:  # z uruchomioną usługą, bez wywołania /sync
        for _ in range(100):
            if invoices := running.get("/invoices").json():
                break
            time.sleep(0.05)
    assert [(i["invoice_number"], i["status"]) for i in invoices] == [("FV/1", "needs_review")]


def test_category_is_automatic_and_learns_from_the_user(ksef, client):
    ksef.add(1)
    client.post("/sync")
    first = by_number(client)["FV/1"]
    assert (first["category"], first["category_manual"]) == ("services", False)
    assert client.put(f"/invoices/{first['id']}/category", json={"category": "inna"}).status_code == 422
    assert client.put("/invoices/999999/category", json={"category": "fuel"}).status_code == 404
    assert client.put(f"/invoices/{first['id']}/category", json={"category": "materials"}).status_code == 204

    ksef.add(2)
    ksef.add(3, seller={"nip": BUYER, "name": "Inny sprzedawca"})
    for invoice in ksef.invoices[1:]:
        invoice["permanentStorageDate"] = (ksef.hwm + timedelta(minutes=1)).isoformat()
    ksef.hwm += timedelta(hours=1)
    client.post("/sync")
    invoices = by_number(client)
    assert [invoices[f"FV/{n}"]["category"] for n in (1, 2, 3)] == ["materials", "materials", "services"]


def test_paid_amount_and_history(ksef, client):
    ksef.add(1)  # 184,50 brutto
    client.post("/sync")
    path = f"/invoices/{by_number(client)['FV/1']['id']}"

    def pay(total, paid_on="2026-12-30"):
        return client.put(f"{path}/paid-amount", json={"amount": total, "paid_on": paid_on}).status_code

    def state():
        invoice = client.get(path).json()
        return invoice["paid_amount"], invoice["remaining_amount"], [p["amount"] for p in invoice["payments"]]

    assert state() == (0, 184.5, [])
    assert pay("100.10") == 204
    assert pay("150.10") == 204
    assert pay("150.10") == 204  # ta sama kwota niczego nie dopisuje
    assert state() == (150.1, 34.4, [100.1, 50])
    assert [pay(total) for total in ("184.51", "-1", "1.001", "x")] == [409, 409, 422, 422]
    assert pay("160", "2999-01-01") == 409

    assert pay("184.50") == 204
    assert by_number(client)["FV/1"]["paid"] is True
    assert pay("120.10") == 204  # cofa ostatnią wpłatę i część poprzedniej
    assert state() == (120.1, 64.4, [100.1, 20])
    first = client.get(path).json()["payments"][0]["id"]
    assert client.delete(f"{path}/payments/{first}").status_code == 204
    assert client.delete(f"{path}/payments/{first}").status_code == 404
    assert state() == (20, 164.5, [20])
    assert pay("0") == 204
    assert state() == (0, 184.5, [])
    assert client.put("/invoices/999999/paid-amount", json={"amount": 1, "paid_on": "2026-12-30"}).status_code == 404


def test_payments_from_invoice_and_refunds(ksef, client):
    items = [("Usługa", "szt.", "1", "150.00")]
    ksef.add(1, xml=fa3(SELLER, BUYER, "FV/1", items, prepaid="80.00", deduction="4.50"))
    ksef.add(2, xml=fa3(SELLER, BUYER, "FV/2", items, paid=True))
    ksef.add(3, invoiceType="Kor", xml=b"<Faktura><Fa><P_15>-50.00</P_15></Fa></Faktura>", grossAmount=-50)
    client.post("/sync")
    invoices = by_number(client)
    found = [[invoices[f"FV/{n}"][key] for key in ("amount_due", "paid_amount", "remaining_amount")] for n in (1, 2, 3)]
    assert found == [[180, 80, 100], [184.5, 184.5, 0], [-50, 0, -50]]
    path = f"/invoices/{invoices['FV/1']['id']}"
    prepaid = client.get(path).json()["payments"][0]
    assert prepaid["from_invoice"] is True
    assert client.delete(f"{path}/payments/{prepaid['id']}").status_code == 404

    def pay(number, total):
        body = {"amount": total, "paid_on": "2026-12-30"}
        return client.put(f"/invoices/{invoices[number]['id']}/paid-amount", json=body).status_code

    assert pay("FV/1", 79) == 409  # mniej, niż wykazał sprzedawca
    assert pay("FV/2", 0) == 409
    assert [pay("FV/3", total) for total in (10, -51, -20, -50, -10, -50)] == [409, 409, 204, 204, 204, 204]
    assert by_number(client)["FV/3"]["paid"] is True


def test_examples_load_once_and_can_be_removed(ksef, client):
    with psycopg.connect(row_factory=dict_row) as connection:
        assert examples.load(connection, date.today()) == len(examples.EXAMPLES)
    with psycopg.connect(row_factory=dict_row) as connection, pytest.raises(SystemExit):
        examples.load(connection, date.today())
    invoices = client.get("/invoices").json()
    problems = sorted(issue["code"] for invoice in invoices for issue in invoice["issues"])
    assert problems == ["duplicate", "total"]
    assert {invoice["category"] for invoice in invoices} == {"fuel", "equipment", "services", "materials", "other"}
    assert all(valid_nip(invoice["seller_nip"]) and invoice["processing_note"] is None for invoice in invoices)
    assert client.get("/status").json()["sample"] is True

    blocked = client.post("/sync")  # przykłady nie mieszają się z prawdziwymi fakturami
    assert (blocked.status_code, len(client.get("/invoices").json())) == (409, len(invoices))
    with psycopg.connect(row_factory=dict_row) as connection:
        examples.clear(connection)
    assert client.get("/invoices").json() == []
    client.post("/sync")
    with psycopg.connect(row_factory=dict_row) as connection, pytest.raises(SystemExit):
        examples.clear(connection)  # prawdziwej bazy nie czyści
