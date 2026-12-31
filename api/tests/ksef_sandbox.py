"""Zakłada w środowisku TESTOWYM KSeF fikcyjną firmę i wystawia jej faktury.

Uruchomienie: docker compose run --rm test python tests/ksef_sandbox.py
Wypisuje wartości KSEF_NIP i KSEF_TOKEN do pliku .env. Z numerem NIP jako argumentem
nie zakłada firmy, tylko wystawia kolejne faktury już istniejącej.
"""

import base64
import hashlib
import os
import random
import sys
import time
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509.oid import NameOID
from lxml import etree
from samples import CONSULTING, fa3
from signxml.xades import XAdESSigner

from app.ksef import KsefClient, KsefError, encrypt


def random_nip() -> str:
    while True:
        digits = [random.randint(1, 9) for _ in range(9)]
        checksum = sum(a * b for a, b in zip(digits, (6, 5, 7, 2, 3, 4, 5, 6, 7), strict=True)) % 11
        if checksum < 10:
            return "".join(map(str, [*digits, checksum]))


def login_as_company(client: KsefClient, nip: str) -> None:
    """Pieczęć z samopodpisanego certyfikatu, dozwolona tylko w środowisku testowym."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "PL"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "InvoiceFlow Test"),
            x509.NameAttribute(NameOID.ORGANIZATION_IDENTIFIER, f"VATPL-{nip}"),
            x509.NameAttribute(NameOID.COMMON_NAME, "InvoiceFlow Test"),
        ]
    )
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    challenge = client.json("POST", "/auth/challenge")["challenge"]
    document = etree.fromstring(
        f'<AuthTokenRequest xmlns="http://ksef.mf.gov.pl/auth/token/2.0"><Challenge>{challenge}</Challenge>'
        f"<ContextIdentifier><Nip>{nip}</Nip></ContextIdentifier>"
        "<SubjectIdentifierType>certificateSubject</SubjectIdentifierType></AuthTokenRequest>"
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM).decode()
    signed = etree.tostring(XAdESSigner().sign(document, key=key, cert=pem), xml_declaration=True, encoding="UTF-8")
    client.finish_login(
        client.json("POST", "/auth/xades-signature", content=signed, headers={"Content-Type": "application/xml"})
    )


def create_token(client: KsefClient) -> str:
    created = client.json(
        "POST", "/tokens/rev2", json={"permissions": ["InvoiceRead"], "description": "InvoiceFlow odczyt faktur"}
    )
    for _ in range(30):
        status = client.json("GET", f"/tokens/rev2/{created['referenceNumber']}")["status"]["code"]
        if status == "Active":
            return created["token"]
        time.sleep(1)
    raise KsefError(f"Token nie został aktywowany (status {status})")


def digest(content: bytes) -> str:
    return base64.b64encode(hashlib.sha256(content).digest()).decode()


def send(client: KsefClient, documents: list[bytes]) -> list[str]:
    certificate, key_id = client.public_key("SymmetricKeyEncryption")
    key, iv = os.urandom(32), os.urandom(16)
    session = client.json(
        "POST",
        "/sessions/online",
        json={
            "formCode": {"systemCode": "FA (3)", "schemaVersion": "1-0E", "value": "FA"},
            "encryption": {
                "encryptedSymmetricKey": encrypt(certificate, key),
                "initializationVector": base64.b64encode(iv).decode(),
                "publicKeyId": key_id,
            },
        },
    )["referenceNumber"]
    references = []
    for document in documents:
        padder = padding.PKCS7(128).padder()
        encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        encrypted = encryptor.update(padder.update(document) + padder.finalize()) + encryptor.finalize()
        body = {
            "invoiceHash": digest(document),
            "invoiceSize": len(document),
            "encryptedInvoiceHash": digest(encrypted),
            "encryptedInvoiceSize": len(encrypted),
            "encryptedInvoiceContent": base64.b64encode(encrypted).decode(),
        }
        references.append(client.json("POST", f"/sessions/online/{session}/invoices", json=body)["referenceNumber"])
    client.request("POST", f"/sessions/online/{session}/close")

    numbers = []
    for reference in references:
        for _ in range(60):
            invoice = client.json("GET", f"/sessions/{session}/invoices/{reference}")
            if invoice["status"]["code"] >= 200:
                break
            time.sleep(1)
        if invoice["status"]["code"] != 200:
            raise KsefError(f"Faktura odrzucona: {invoice['status']}")
        numbers.append(invoice["ksefNumber"])
    return numbers


def main() -> None:
    seller, token = random_nip(), None
    if len(sys.argv) > 1:
        buyer = sys.argv[1]
    else:
        buyer = random_nip()
        with KsefClient("test") as client:
            login_as_company(client, buyer)
            token = create_token(client)
    with KsefClient("test") as client:
        login_as_company(client, seller)
        month = f"{datetime.now():%m/%Y}"
        numbers = send(
            client,
            [
                fa3(seller, buyer, f"FV/1/{month}", CONSULTING),
                fa3(seller, buyer, f"FV/2/{month}", [("Hosting i domena", "mies.", "12", "49.99")], due_in_days=3),
                fa3(seller, buyer, f"FV/3/{month}", [("Szkolenie zespołu", "szt.", "1", "2400.00")], paid=True),
                fa3(seller, buyer, f"FV/4/{month}", [("Audyt bezpieczeństwa", "szt.", "1", "300.00")], currency="EUR"),
                fa3(seller, buyer, f"FV/6/{month}", [("Paliwo Pb95", "l", "52.4", "5.12")], due_in_days=1),
                fa3(seller, buyer, f"FV/7/{month}", [("Laptop 15 cali", "szt.", "4", "3900.00")], split_payment=True),
                fa3(seller, buyer, f"FV/8/{month}", [("Papier ksero A4", "ryza", "20", "18.90")], due_in_days=30),
                fa3(seller, buyer, f"FV/9/{month}", [("Najem biura", "mies.", "1", "4000.00")], prepaid="1500.00", deduction="420.00"),
                # Celowe błędy dla walidacji: inny zapis numeru FV/1 i zawyżona suma
                fa3(seller, buyer, f"FV-01-{datetime.now():%m-%Y}", CONSULTING),
                fa3(seller, buyer, f"FV/5/{month}", [("Serwis drukarek", "szt.", "2", "120.00")], gross_error="100"),
            ],
        )
    print("Wystawiono:", ", ".join(numbers), file=sys.stderr)
    if token:
        print(f"KSEF_ENV=test\nKSEF_NIP={buyer}\nKSEF_TOKEN={token}")


if __name__ == "__main__":
    main()
