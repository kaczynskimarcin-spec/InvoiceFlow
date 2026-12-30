"""Klient API KSeF 2.0: logowanie tokenem KSeF i odczyt faktur.

Dokumentacja: https://github.com/CIRFMF/ksef-docs
"""

import base64
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

BASE_URLS = {
    "test": "https://api-test.ksef.mf.gov.pl/v2",
    "demo": "https://api-demo.ksef.mf.gov.pl/v2",
    "prod": "https://api.ksef.mf.gov.pl/v2",
}
MAX_WAIT = 10  # dłuższe oczekiwanie na limit zostawiamy kolejnej synchronizacji


class KsefError(Exception):
    def __init__(self, message: str, codes: frozenset[int] = frozenset()):
        super().__init__(message)
        self.codes = codes


class RateLimited(KsefError):
    def __init__(self, retry_after: int):
        super().__init__(f"Limit zapytań KSeF, ponów za {retry_after} s")
        self.retry_after = retry_after


def encrypt(certificate: bytes, content: bytes) -> str:
    """RSA-OAEP z SHA-256, certyfikat w DER."""
    key = x509.load_der_x509_certificate(certificate).public_key()
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    return base64.b64encode(key.encrypt(content, oaep)).decode()


class KsefClient:
    def __init__(
        self,
        environment: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.http = httpx.Client(base_url=BASE_URLS[environment], timeout=30, transport=transport)
        self.sleep = sleep
        self.access_token: str | None = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.http.close()

    def request(self, method: str, path: str, *, bearer: str | None = None, **options) -> httpx.Response:
        token = bearer or self.access_token
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        headers |= options.pop("headers", {})
        while True:
            try:
                response = self.http.request(method, path, headers=headers, **options)
            except httpx.HTTPError as error:
                raise KsefError(f"Brak połączenia z KSeF ({type(error).__name__})") from error
            if response.status_code != 429:
                break
            retry_after = int(response.headers.get("Retry-After", "60"))
            if retry_after > MAX_WAIT:
                raise RateLimited(retry_after)
            self.sleep(max(retry_after, 1))
        if response.is_error:
            raise _error(response)
        return response

    def json(self, method: str, path: str, **options) -> Any:
        # Kwoty jako Decimal, żeby nie przechodziły przez float
        return json.loads(self.request(method, path, **options).content, parse_float=Decimal)

    def public_key(self, usage: str) -> tuple[bytes, str]:
        """Certyfikat (DER) i identyfikator klucza publicznego ministerstwa."""
        now = datetime.now(UTC)
        valid = [
            item
            for item in self.json("GET", "/security/public-key-certificates")
            if usage in item["usage"]
            and datetime.fromisoformat(item["validFrom"]) <= now < datetime.fromisoformat(item["validTo"])
        ]
        if not valid:
            raise KsefError("KSeF nie zwrócił ważnego klucza publicznego")
        newest = max(valid, key=lambda item: datetime.fromisoformat(item["validFrom"]))
        return base64.b64decode(newest["certificate"]), newest["publicKeyId"]

    def login(self, nip: str, ksef_token: str) -> None:
        certificate, key_id = self.public_key("KsefTokenEncryption")
        challenge = self.json("POST", "/auth/challenge")
        started = self.json(
            "POST",
            "/auth/ksef-token",
            json={
                "challenge": challenge["challenge"],
                "contextIdentifier": {"type": "Nip", "value": nip},
                "encryptedToken": encrypt(certificate, f"{ksef_token}|{challenge['timestampMs']}".encode()),
                "publicKeyId": key_id,
            },
        )
        self.finish_login(started)

    def finish_login(self, started: dict) -> None:
        bearer = started["authenticationToken"]["token"]
        for _ in range(30):
            status = self.json("GET", f"/auth/rev2/{started['referenceNumber']}", bearer=bearer)["status"]
            if status["code"] != 100:
                break
            self.sleep(1)
        if status["code"] != 200:
            details = " ".join(status.get("details") or [])
            raise KsefError(f"Logowanie do KSeF: {status['description']}. {details}".strip())
        self.access_token = self.json("POST", "/auth/token/redeem", bearer=bearer)["accessToken"]["token"]

    def purchase_invoices(self, start: datetime, end: datetime | None, page: int) -> dict:
        """Metadane faktur, na których firma jest nabywcą, w kolejności zapisu w KSeF."""
        dates: dict[str, Any] = {
            "dateType": "PermanentStorage",
            "from": start.isoformat(),
            "restrictToPermanentStorageHwmDate": True,
        }
        if end:
            dates["to"] = end.isoformat()
        return self.json(
            "POST",
            "/invoices/query/metadata",
            params={"sortOrder": "Asc", "pageOffset": page, "pageSize": 250},
            json={"subjectType": "Subject2", "dateRange": dates},
        )

    def invoice_xml(self, ksef_number: str) -> bytes:
        return self.request("GET", f"/invoices/ksef/{ksef_number}", headers={"Accept": "application/xml"}).content


def _error(response: httpx.Response) -> KsefError:
    codes, messages = set(), []
    try:
        for item in response.json()["exception"]["exceptionDetailList"]:
            codes.add(item["exceptionCode"])
            messages.append(" ".join([item["exceptionDescription"], *(item.get("details") or [])]))
    except (ValueError, KeyError, TypeError):
        pass
    return KsefError(f"KSeF {response.status_code}: {'; '.join(messages) or 'błąd bez opisu'}", frozenset(codes))
