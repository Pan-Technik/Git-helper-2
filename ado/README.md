# sprint_stories.py

Story z bieżącego sprintu zespołu w Azure DevOps plus suma godzin z tasków pod nimi (Original Estimate, Remaining, Completed).

- Tylko Python 3 i biblioteka standardowa, bez `pip install`.
- Wszystko idzie przez `az boards` i `az devops invoke`, czyli przez zwykłe `az login`. Bez PAT.
- Tylko czyta dane, niczego nie zmienia.

## Jednorazowa konfiguracja

```powershell
az login --allow-no-subscriptions
az extension add --name azure-devops
setx ADO_ORG nazwa-organizacji
setx ADO_PROJECT nazwa-projektu
setx ADO_TEAM "Nazwa zespołu"
```

Po `setx` otwórz nowy terminal. Zamiast zmiennych możesz podawać `--org`, `--project` i `--team`.

Nazwę zespołu znajdziesz w Azure DevOps: Boards > Sprints, lista w lewym górnym rogu (albo w adresie strony, `%20` to spacja). Bez `ADO_TEAM` skrypt próbuje sam wykryć zespół, ale przy wielu zespołach to wolne i nie zawsze się udaje.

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

Domyślnie: bieżący sprint i domyślny obszar zespołu (`ADO_TEAM` albo `--team`), przypisane do ciebie.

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
