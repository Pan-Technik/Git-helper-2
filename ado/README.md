# Panel sprintu

Panel w przeglądarce do codziennej pracy w Azure DevOps, bez lagów strony Azure. Działa tylko na twoim komputerze.

- **Mój sprint:** story z bieżącego sprintu i ich taski. Stan i zrobione godziny zmieniasz w wierszu (są też przyciski +0,5 / +1), task dodajesz w jednej linii, story w panelu bocznym. Przy każdej story postęp: zrobione godziny tasków względem SP.
- **Klonowanie:** w panelu story przycisk "Sklonuj do następnego sprintu" - kopia story z niezamkniętymi taskami, oryginał bez zmian.
- **Capacity:** obciążenie zespołu i przycisk "Wygeneruj raport capacity" (raport HTML dla menadżera).
- Zmiany widać od razu, zapisują się w tle. Kropka przy wierszu: szara = czeka, niebieska = zapisuję, czerwona = błąd (na górze strony jest "Ponów").

## Start

Wymagania: Azure CLI z rozszerzeniem azure-devops i zalogowane `az login --allow-no-subscriptions`, plik `.env` (patrz niżej). Osobny Python nie jest potrzebny - panel działa na Pythonie wbudowanym w Azure CLI.

1. Dwuklik w `panel.cmd`. Otworzy się okno terminala i przeglądarka z panelem.
2. Zamknięcie: Ctrl+C w oknie terminala. Panel dokończy zapisy (do 30 s) i wypisze, jeśli coś się nie zapisało.

Jeśli pliki `.cmd` są blokowane: zrób skrót Windows (`.lnk`) do `C:\Program Files\Microsoft SDKs\Azure\CLI2\python.exe` z argumentem `panel.py --child` i folderem startowym ustawionym na ten folder. Ścieżkę do `python.exe` sprawdzisz przez `where.exe az` (jest piętro wyżej niż `wbin\az.cmd`).

Opcje: `python panel.py --mode subprocess` (gdy szybki tryb sprawia problemy), `--no-browser`, `--port 8080`, `--verbose`.

Klawiatura: Enter zapisuje pole godzin, Escape cofa zmianę w polu i zamyka panel boczny, R odświeża dane z Azure.

# sprint_stories.py

Story z bieżącego sprintu zespołu w Azure DevOps plus suma godzin z tasków pod nimi (Original Estimate, Remaining, Completed).

- Tylko Python 3 i biblioteka standardowa, bez `pip install`.
- Wszystko idzie przez `az boards` i `az devops invoke`, czyli przez zwykłe `az login`. Bez PAT.
- Tylko czyta dane, niczego nie zmienia.

## Jednorazowa konfiguracja

```powershell
az login --allow-no-subscriptions
az extension add --name azure-devops
copy .env.example .env
```

Uzupełnij `.env` (organizacja, projekt, zespół). Skrypty szukają `.env` w bieżącym folderze i obok siebie. Zmienne systemowe i parametry `--org`, `--project`, `--team` mają pierwszeństwo.

`.env` jest w `.gitignore`, więc nazwy firmowe nie trafią do repo.

Nazwę zespołu znajdziesz w Azure DevOps: Boards > Sprints, lista w lewym górnym rogu (albo w adresie strony, `%20` to spacja).

Jeśli nie ma sesji `az`, skrypt zapyta, czy zalogować (`az login` w tym samym terminalu).

## Użycie

```powershell
python sprint_stories.py                  # cały zespół, bieżący sprint
python sprint_stories.py --mine           # tylko twoje story
python sprint_stories.py --tasks          # z rozpiską tasków
python sprint_stories.py --csv sprint.csv # do Excela (średniki, przecinek dziesiętny)
python sprint_stories.py --team "Nazwa"   # gdy jesteś w kilku zespołach
python sprint_stories.py --verbose        # pokaż wywoływane komendy az
```

# create_stories.py

Zakłada User Story i Taski z pliku tekstowego, przez `az boards`. Najpierw pokazuje podgląd i pyta o potwierdzenie.

Domyślnie: bieżący sprint i domyślny obszar zespołu, przypisane do ciebie. W `.env` możesz ustawić też `ADO_PARENT` (wspólny rodzic) i `ADO_REMAINING=true`.

Format pliku: zobacz `plan-przyklad.txt`.

| W pliku | Pole w Azure DevOps |
|---|---|
| `Story: tytuł` | User Story |
| `- Task: tytuł` | Task, podpięty pod story |
| `[3sp]` | Story Points |
| `[4h]` | Original Estimate taska |
| `[tag: a, b]` | Tags |
| `[parent: 123]` | rodzic story (np. Feature) |
| `Opis: ...` | Description (story albo taska, kolejne linie się dopisują) |
| `AC: ...` | Acceptance Criteria story (lista) |

```powershell
python create_stories.py plan.txt --dry-run    # tylko podgląd
python create_stories.py plan.txt              # podgląd + pytanie [t/N]
python create_stories.py plan.txt --remaining  # godziny także do Remaining Work (burndown)
python create_stories.py plan.txt --parent 123 # wspólny rodzic dla wszystkich story
```

Inne opcje: `--iteration`, `--area`, `--no-assign`, `--yes`, `--verbose`.

Jeśli coś się wywali w połowie, skrypt wypisze, co już zdążył utworzyć. Sprawdź to przed ponownym uruchomieniem, żeby nie było duplikatów.

# capacity.py

Capacity zespołu w bieżącym sprincie: ile godzin ma każda osoba, a ile Story Points ma zaplanowane. Wynik jako tabela w terminalu i raport HTML do wysłania.

- **Capacity** = godziny dziennie z ustawień Capacity sprintu x dni robocze, bez urlopów osoby i dni wolnych zespołu.
- **Zaplanowane** = suma Story Points story przypisanych do osoby w sprincie. Taski nie są liczone.
- **Obciążenie** = SP x `ADO_SP_HOURS` / capacity. `ADO_SP_HOURS` to ile godzin to 1 SP (domyślnie 1).
- Pokazuje przeciążonych, osoby ze story bez ustawionego capacity, nieprzypisane story i story bez SP.

```powershell
python capacity.py                     # terminal + capacity-<sprint>.html
python capacity.py --no-html           # tylko terminal
python capacity.py --html raport.html  # własna nazwa pliku
python capacity.py --sp-hours 6        # jednorazowo inny przelicznik niż w .env
```

Wymaga `ADO_TEAM` w `.env` (albo `--team`). Wygenerowane raporty są w `.gitignore`, bo zawierają dane z firmy.
