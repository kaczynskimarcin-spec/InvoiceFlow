# InvoiceFlow

System automatyzujący obieg faktur w firmie: od wiadomości e-mail, przez odczyt i weryfikację, po zapis danych.

## Uruchomienie

Wymagany jest Docker z Compose.

```bash
cp .env.example .env    # ustaw własne POSTGRES_PASSWORD
docker compose up -d
docker compose logs migrate
```

Baza działa pod `127.0.0.1:5433`. Port zmienisz przez `POSTGRES_PORT` w `.env`.

## Migracje

Pliki SQL z `db/migrations` nakładają się po kolei przy `docker compose up`, każdy tylko raz.
Zmiana schematu to nowy plik z kolejnym numerem, np. `002_nazwa.sql`. Nałożonych plików nie edytujemy.

## Etapy

- [x] 1. Fundament: struktura projektu, Docker, PostgreSQL
- [ ] 2. Integracja: n8n i Gmail, pobieranie faktur
- [ ] 3. Przetwarzanie: odczyt PDF i ekstrakcja danych
- [ ] 4. Walidacja: poprawność danych i duplikaty
- [ ] 5. Automatyzacja: jeden workflow
- [ ] 6. UX/UI: panel zarządzania fakturami
- [ ] 7. Raportowanie: statystyki, wydatki, terminy płatności
- [ ] 8. Testy całego procesu na przykładowych fakturach
- [ ] 9. Publikacja: GitHub, README, demonstracja
