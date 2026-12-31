# InvoiceFlow

InvoiceFlow automatyzuje obieg faktur zakupowych w małej firmie. Pobiera faktury z KSeF, sprawdza ich dane, przypisuje kategorie kosztów i pomaga kontrolować płatności.

![Lista faktur](docs/screenshots/lista.png)

## Funkcje

- Automatyczna synchronizacja z KSeF co 15 minut, z możliwością ręcznego pobrania faktur.
- Odczyt danych z XML FA(2) i FA(3), podgląd faktury oraz pobieranie oryginalnego dokumentu.
- Walidacja danych, wykrywanie potencjalnych duplikatów i zatwierdzanie faktur.
- Automatyczna kategoryzacja kosztów na podstawie pozycji faktury, z zapamiętywaniem ręcznego wyboru dla sprzedawcy.
- Terminarz płatności z podsumowaniem zaległości i nadchodzących terminów w poszczególnych walutach.
- Rejestrowanie płatności częściowych za pomocą suwaka lub dokładnej kwoty, z historią wpłat i pozostałą kwotą do zapłaty.
- Kopiowanie danych do przelewu, z informacją o mechanizmie podzielonej płatności (MPP).

| Płatności częściowe | Terminarz płatności |
| --- | --- |
| ![Suwak płatności](docs/screenshots/platnosc.png) | ![Terminarz płatności](docs/screenshots/terminarz.png) |

![Podgląd faktury](docs/screenshots/faktura.png)

<p>
  <img src="docs/screenshots/telefon-lista.png" width="240" alt="Lista faktur na telefonie">
  <img src="docs/screenshots/telefon-kategorie.png" width="240" alt="Wybór kategorii na telefonie">
  <img src="docs/screenshots/telefon-platnosc.png" width="240" alt="Płatności na telefonie">
</p>

## Technologie

Python · FastAPI · PostgreSQL · JavaScript · HTML/CSS · Docker Compose · KSeF API 2.0

## Uruchomienie

Wymagany jest Docker z Compose. Skopiuj plik konfiguracyjny i ustaw własne hasło bazy danych w `.env`.

```bash
cp .env.example .env
docker compose up -d --build
```

[Panel InvoiceFlow](http://localhost:8010) · [Dokumentacja API (Swagger)](http://localhost:8010/docs)

### Przykładowe dane

Aplikację można wypróbować bez własnego konta w KSeF. Zestaw 14 fikcyjnych faktur pokazuje między innymi płatności częściowe, zaległości, różne waluty i błędy walidacji.

```bash
docker compose run --rm api python -m app.examples load
```

Aby usunąć przykładowe dane wraz ze zmianami wprowadzonymi w panelu:

```bash
docker compose run --rm api python -m app.examples clear
```

### Integracja z KSeF

Przed połączeniem z produkcyjnym KSeF usuń przykładowe dane i uzupełnij `KSEF_NIP` oraz `KSEF_TOKEN` w pliku `.env`. Token powinien mieć uprawnienia do przeglądania faktur. Nie udostępniaj pliku `.env`.

Opcjonalna zmienna `KSEF_SYNC_FROM` określa datę rozpoczęcia pierwszej synchronizacji. Domyślnie pobierane są faktury z ostatnich 30 dni.

```bash
docker compose up -d
```

Synchronizacja jest przyrostowa i wznawia się po przerwaniu lub przekroczeniu limitu zapytań. InvoiceFlow rozpoznaje ponowny import tego samego numeru KSeF oraz podobne faktury, niezależnie od [weryfikacji unikalności w KSeF](https://github.com/CIRFMF/ksef-api/blob/main/faktury/weryfikacja-faktury.md).

Od 2027 roku nowe tokeny KSeF mają domyślną ważność 90 dni i maksymalną 365 dni, zgodnie z [rozporządzeniem z 21 grudnia 2026 r.](https://dziennikustaw.gov.pl/D2026000177101.pdf).

## Ograniczenia

- Jedna instalacja obsługuje jedną firmę.
- Panel działa lokalnie i nie ma logowania. Nie należy wystawiać go do sieci bez zabezpieczenia dostępu.
- Aplikacja nie łączy się z bankiem. Wpłaty niewykazane na fakturze użytkownik rejestruje samodzielnie.
- W przypadku kilku terminów płatności wyświetlany jest najbliższy termin, bez osobnego harmonogramu rat.

## Testy

```bash
docker compose run --rm --build test
```
