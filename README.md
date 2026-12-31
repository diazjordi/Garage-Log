# GarageLog

A self-hosted tracker for cars, motorcycles and other vehicles: maintenance, fuel, costs, parts and
projects, and a searchable library of digital manuals. Built to run on a homelab as one small container.

> Status: early prototype. No GPS or ride tracking by design. No login yet (see Security).

## Features

- **Vehicles:** multiple vehicles with a type dropdown (Car: Sedan, SUV, Truck, Wagon, Coupe;
  Motorcycle: Street, ADV, Cruiser, Touring), free-form attributes, photos as avatars, make/model autocomplete
- **Purchase and sale:** purchase price, date and odometer; sold status with sale price and date.
  Sold vehicles move to their own dashboard section and drop out of reminders and notifications
- **Cost of ownership:** purchase price plus service, fuel, parts and expenses, net of any sale,
  with cost per mile or km
- **Service and fuel logs:** the odometer updates automatically; economy is computed between full fill-ups
- **Reminders:** by distance and/or days; "Done" logs a service entry and resets the reminder
- **Recurring costs:** insurance, registration, loans, storage and so on, with weekly, monthly,
  quarterly, semiannual, annual or every-N-months schedules, annual and monthly equivalents,
  and "Mark paid", which logs an expense and moves the due date forward. Costs can be tied to one vehicle or garage-wide
- **Expenses:** one-off costs such as tolls, tickets, detailing and accessories
- **Key dates:** warranty end, inspection, registration and insurance expiries
- **Parts and projects:** planned (future) and purchased parts with vendor links and dates, grouped by
  intended use (Suspension, Electrical, Interior and more) with totals. You enter a total cost and a
  quantity, and the unit cost is worked out for you
- **Tools and supplies:** a shop inventory for tools, equipment and consumables (crimpers, connectors,
  jack stands). Record which vehicle a purchase was for, where it is stored, and whether it should count
  toward that vehicle's cost of ownership. By default shared items stay garage-wide
- **Manuals:** upload PDFs, EPUBs or images and read them in the browser. PDFs and text files are
  indexed page by page, so you can search inside all your manuals, jump to the page, and clear the results
- **Inspiration:** a photo gallery for cool cars you want to remember. Upload one or many photos with titles,
  notes and a source link, browse them full screen, and filter or sort. The data model leaves room for video links later
- **Lists:** every table sorts by clicking a column header, has a quick text filter, and uses the full browser width;
  drop-down options are alphabetized
- **Dashboard and data:** large one-per-row vehicle tiles with photos, an attention list, CSV/JSON export, database backup
- **Notifications:** optional ntfy push for overdue and due-soon reminders, payments and key dates

## Quick start

    docker compose up -d --build

Then open http://localhost:8000. Data lives in `./data` (SQLite database, manuals and photos).

## Docker

Plain Docker:

    docker build -t garagelog .
    docker run -d --name garagelog --restart unless-stopped -p 8000:8000 -v "$PWD/data:/data" garagelog

Move the image to another machine without a registry:

    docker save garagelog | gzip > garagelog-image.tar.gz
    gunzip -c garagelog-image.tar.gz | docker load

Pushing to `main` or a `v*` tag runs `.github/workflows/docker.yml`, which builds `linux/amd64` and
`linux/arm64` images and pushes them to `ghcr.io/<owner>/<repo>`.
The container runs as root by default so a fresh `./data` bind mount just works; see the commented
`user:` line in `docker-compose.yml` to run unprivileged.

## Portainer

Ready-made stack files are included: `docker-compose.portainer.yml` (builds from your Git repo) and
`portainer-stack-image.yml` (runs a prebuilt image). Step by step instructions are in
[docs/PORTAINER.md](docs/PORTAINER.md).

## Updating without losing data

Everything lives in `./data` (or the `garagelog-data` volume under Portainer), not in the container.
Stop the app, copy that folder as a backup, update the code, then rebuild and restart.
The database upgrades itself on startup; upgrades only go forward, so keep the backup until you are happy.

## Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `DATA_DIR` | `data` (`/data` in Docker) | Database, manuals and photos location |
| `DISTANCE_UNIT` / `VOLUME_UNIT` | `mi` / `gal` | Display labels only |
| `CURRENCY_SYMBOL` | `$` | Display label only |
| `MAX_UPLOAD_MB` | `500` | Largest manual upload accepted |
| `INSPIRATION_MAX_MB` | `25` | Largest inspiration photo accepted |
| `NTFY_URL` | unset | Topic URL to POST notifications to |
| `NOTIFY_INTERVAL_HOURS` | `24` | How often to check and notify |

## Extending the make/model list

The bundled list is a starter set. To add more, create `data/catalog.json` next to the database.
It is merged with the bundled list on every request, so no rebuild is needed:

    {
      "car": { "Toyota": ["Starlet"], "Koenigsegg": ["Jesko"] },
      "motorcycle": { "Vespa": ["GTS 300"] }
    }

Only the categories `car` and `motorcycle` are used. Invalid files are ignored.

## Manual search notes

PDFs with a text layer and `.txt` files are indexed in the background after upload. Scanned PDFs show
"no text (scanned?)" because they would need OCR, and EPUBs and images are stored but not searchable.
Use **Reindex** on the Manuals page to rebuild a manual's index, for example for files uploaded before
search existed.

## Security

There is **no authentication yet**. Run it on your LAN or VPN, or put it behind a reverse proxy
that provides login (Authelia, Authentik, basic auth). If you proxy it, allow large request bodies
for manual uploads (for example `client_max_body_size` in nginx).

## Development

    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements-dev.txt
    uvicorn app.main:app --reload
    python -m unittest discover -s tests -t .

Layout: `app/db.py` (schema, migrations, validation, CRUD), `app/logic.py` (reminders, recurring costs,
cost of ownership, dashboard, export), `app/manuals.py` (text extraction and search),
`app/catalog.py` (make/model list), `app/main.py` (HTTP API), `app/static/index.html` (UI), `tests/`.

## Backups

Copy the whole data folder, or download `/api/backup` for the database alone. Manuals (`data/manuals`),
vehicle photos (`data/photos`) and inspiration photos (`data/inspiration`) are files and are not part of the database backup.

## Roadmap

AI features (ask your manuals, receipt entry), video links and videos in Inspiration, a stock-image lookup for vehicles, user accounts,
recall lookup by VIN, OCR for scanned manuals, installable offline PWA.

## License

Not chosen yet.
