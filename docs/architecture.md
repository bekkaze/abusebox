# Architecture

## Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11, FastAPI, SQLAlchemy 2 + Alembic, PyJWT, dnspython |
| Frontend | React 18, React Router 7, Vite 6, Tailwind CSS 3, Headless UI, Recharts; served by nginx |
| Database | SQLite by default, PostgreSQL as an option (`DATABASE_URL`) |
| Deployment | Docker Compose, or the Helm chart in `charts/abusebox`; multi-arch images (amd64, arm64) on GHCR: `:latest` = newest stable release, `:edge` = main |
| CI | GitHub Actions: backend tests on SQLite and PostgreSQL, frontend lint and build, chart lint |

## Layout

```
abusebox/
├── backend/
│   ├── app/
│   │   ├── api/routers/       # auth, blacklist, dmarc, events, hostname, outcomes, settings, tools
│   │   ├── core/              # config, JWT security, SSRF guards, client IP, UTC helpers
│   │   ├── db/                # SQLAlchemy session, Alembic migrations, seed data, SQLite to PostgreSQL copy
│   │   ├── models/            # users, assets, check history, events, DMARC, settings
│   │   ├── schemas/           # Pydantic schemas
│   │   └── services/          # checks: dnsbl, abuseipdb, dns, ssl, whois, email security,
│   │                          #   server status, subnet, DMARC parser, export
│   │                          # monitoring: monitoring (save + events + alerts), health,
│   │                          #   events, scheduler, notifications, causes, removals
│   │                          # scoring: risk, risk2, roles, risk_history, outcomes
│   └── tests/                 # pytest (offline suite + live DNSBL cross-checks)
├── frontend/
│   └── src/
│       ├── pages/             # Landing, Login, Dashboard, Assets, Asset detail, Activity,
│       │                      # Outcomes, Settings, Check & Lookup tools
│       ├── components/        # shared UI (forms, alerts, activity feed, command palette),
│       │                      # dashboard, blacklist tables, dialogs
│       ├── services/          # API clients, auth, theme, current user
│       └── routes/            # React Router config
│   ├── nginx/                 # production web server config (serves the UI, proxies /api)
├── charts/abusebox/           # Helm chart
├── unbound/                   # settings for the bundled DNS resolver
├── templates/                 # install templates: unraid/, portainer/, casaos/
├── site/                      # project website (GitHub Pages)
├── files/                     # logo, demo GIF and screenshots
├── docker-compose.yml
├── docker-compose.postgres.yml  # PostgreSQL, on top of the file above
└── .env                       # your configuration (not committed)
```

## One backend, one scheduler

The scheduler runs inside the API process, so AbuseBox is one backend at a time whichever database it uses. Two would each run every check and send every alert. Migrations take a lock on PostgreSQL, so an overlap during an update is safe, but it is not a way to scale out.
