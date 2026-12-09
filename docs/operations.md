# Operations

## First admin and members

1. `python manage.py createsuperuser` creates the first admin (with Docker prefix it with
   `docker compose exec web …`).
2. Log in and enter the alliance name and tag under **Einstellungen**.
3. Create one link per member under **Einladungen**. The link is shown only once, is valid for
   7 days by default and for a single registration. Partner alliances get the role **Gast**
   (read-only).
4. Paste the alliance overview page (Allianzen → Übersicht) to take over the in-game ranks
   HP, HC and Mitglied. It also fills in the alliance name and tag if they are still empty.
5. Deactivate members who leave the alliance under **Mitglieder → bearbeiten**. Their data is
   kept.

### Roles and ranks

iudb keeps two separate things per user:

- **Role (Zugang)** – what the account may do technically: **Admin** (everything, including
  settings, re-parsing, deleting texts, audit log and the Django admin), **Mitglied** (paste and
  read) and **Gast** (read only).
- **Rank (Rang im Spiel)** – HP, HC or Mitglied, as in the game. Members with rank **HP** or
  **HC** may additionally invite people and manage members: create and revoke invites (not for
  the admin role), deactivate accounts, switch between Mitglied and Gast, and set ranks below
  their own. An HP can manage HCs and members, an HC only members. Nobody but an admin can edit
  admins. Guests never get management rights, whatever their rank.

Universe data follows the same split: every member may paste galaxy views and rankings, but only
admins, HP and HC may apply the diplomacy page or change an alliance's diplomacy status by hand.
Members may reserve free planets for themselves and extend or release their own reservations;
admins, HP and HC may reserve for others and release any reservation. How long a reservation
lasts is set under Einstellungen ("Planetenreservierung gilt", default 14 days).

The thresholds of the geo scan rating and the points for a moon and for special properties are
also set under Einstellungen; see [rating.md](rating.md). `python manage.py rating_stats` shows
the distribution of the scores to help choose the thresholds.

## Updates

```bash
git pull
docker compose up -d --build      # migrations run automatically on startup
```

After an update that changes parsers, re-parse the stored texts (see below).

## Re-parsing texts (`reparse`)

Every pasted text is stored raw. When a parser changes, for example because the game changed a
format, everything can be parsed again:

```bash
docker compose exec web python manage.py reparse              # unrecognized and failed texts
docker compose exec web python manage.py reparse --outdated   # all with an older parser version
docker compose exec web python manage.py reparse --parser geo_report
docker compose exec web python manage.py reparse --all --dry-run
```

Admins can also re-parse or delete single texts on a text's detail page. Deleting a text also
deletes the scans created from it.

## Backup

**SQLite (Docker):**

```bash
docker compose exec web python -c "import sqlite3; s=sqlite3.connect('/data/iudb.sqlite3'); d=sqlite3.connect('/data/backup.sqlite3'); s.backup(d)"
docker compose cp web:/data/backup.sqlite3 ./iudb-$(date +%F).sqlite3
```

**PostgreSQL:**

```bash
docker compose -f compose.yaml -f compose.postgres.yaml exec db pg_dump -U iudb iudb > iudb-$(date +%F).sql
```

**MariaDB:**

```bash
docker compose -f compose.yaml -f compose.mariadb.yaml exec db sh -c 'mariadb-dump -u iudb -p"$MARIADB_PASSWORD" iudb' > iudb-$(date +%F).sql
```

**Database-independent** (also suitable for switching databases):

```bash
docker compose exec web python manage.py dumpdata --natural-foreign --exclude contenttypes \
  --exclude auth.permission --exclude axes --exclude sessions --indent 1 > iudb-$(date +%F).json
```

## Switching databases (e.g. SQLite → PostgreSQL)

1. Export with `dumpdata` as above while the old database is still running.
2. Switch to the new database (`compose.postgres.yaml` or `DATABASE_URL`) and start. The
   migrations create the empty tables.
3. Import:
   ```bash
   docker compose cp iudb-DATE.json web:/data/import.json
   docker compose exec web python manage.py loaddata /data/import.json
   ```
4. Spot-check members, scans and the tech tree.

## Security

- Always serve over HTTPS (`IUDB_HTTPS=true`).
- `python manage.py check --deploy` lists missing security settings.
- After 5 wrong passwords, login is locked for that name + IP for one hour. To unlock:
  `python manage.py axes_reset_username <name>`.
- The **Protokoll** (admin menu) shows logins, invites, role changes and pasted texts.
