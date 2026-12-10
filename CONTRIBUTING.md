# Contributing to iudb

Thanks for helping! iudb is a small hobby project for IceUniverse alliances. Contributions of all
kinds are welcome: bug reports, game page copies for new or changed formats, code, and docs.

Please read [AGENTS.md](AGENTS.md) first. It describes the architecture, the language rule
(English code and docs, German UI) and the design rules every change has to follow.

## Reporting a problem with a game page

The game is in alpha, so pages change. If iudb does not recognize a page or parses it wrongly:

1. Open an issue describing which page you copied (menu path in the game) and what went wrong.
2. Attach the copied text **after anonymizing it**: replace other players' and alliances' names
   with `SpielerA`, `AllyB`, etc., and remove your own coordinates if you do not want to share
   them. Do not post anything you would not want public.
3. Mention the date of the copy; formats are tracked by date.

## Development setup

```bash
git clone <repo-url> iudb && cd iudb
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
export IUDB_DEBUG=1                      # Windows PowerShell: $env:IUDB_DEBUG = "1"
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Making a change

1. Create a branch from `main`.
2. Keep changes focused; one topic per pull request.
3. Add or update tests. Parser changes need a test against a real, anonymized fixture in
   `tests/fixtures/` and a bumped parser `version`.
4. Run the checks:
   ```bash
   pytest
   ruff check . && ruff format --check .
   python manage.py makemigrations --check --dry-run
   ```
   If the change touches database queries, also run the suite on PostgreSQL and MariaDB:
   `docker compose -f compose.test.yaml run --rm --build test-postgres` (or `test-mariadb`).
5. Update the docs in `docs/` if setup, operations or parser behaviour changed.
6. Open a pull request in English. Describe what changed and why, and how you tested it. CI runs
   the tests on SQLite, PostgreSQL and MariaDB.

## Style

- Formatting and linting: ruff (line length 120). `ruff format .` fixes formatting.
- Comments explain *why*, not *what*. Write them in English.
- Everything users see stays German: templates, messages, form labels, `verbose_name`.
- Django ORM only, no raw SQL (all three databases must keep working).
- No new runtime dependency or front-end build step without discussing it in an issue first.

## Ground rules

- iudb processes data that members bring in: pasted text, uploaded files, or what the game
  itself offers or allows, such as official share links. Contributions that scrape the game,
  automate game actions or store game passwords will not be accepted.
- Do not include game graphics or code from the old iwdb.
- By contributing you agree that your contribution is licensed under the [MIT License](LICENSE).
