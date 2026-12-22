# Configuration

AbuseBox runs with no configuration. To change anything, copy the full example and edit it:

```bash
cp backend/.env.example .env
```

Docker Compose reads `.env` from the project root automatically, and values in it override the compose defaults. The settings most installs touch:

```env
APP_CORS_ALLOWED_ORIGINS=http://localhost:3000   # the address you open AbuseBox at
DEFAULT_ADMIN_PASSWORD=                          # empty generates a random one
ABUSEIPDB_API_KEY=                               # optional, free key
SPAMHAUS_DQS_KEY=                                # required for commercial use, including ISPs
ABUSIX_API_KEY=                                  # optional: adds Abusix Guardian Mail
SMTP_HOST=                                       # optional, for email alerts
```

Everything available:

| Variable | Description | Default |
|---|---|---|
| `APP_SECRET_KEY` | JWT signing secret. If unset, a random one is generated and saved to `SECRET_KEY_FILE` | generated |
| `SECRET_KEY_FILE` | Where the generated secret is kept, with `initial_admin_password` beside it | next to the SQLite file, or in the data directory with PostgreSQL |
| `APP_DEBUG` | Show error tracebacks (development only) | `false` |
| `APP_CORS_ALLOWED_ORIGINS` | Comma-separated browser origins allowed to call the API | `http://localhost:3000` |
| `DATABASE_URL` | Database connection string: `sqlite:///` or `postgresql://`. Docker Compose sets it itself, see [PostgreSQL](installation.md#postgresql) | SQLite |
| `POSTGRES_PASSWORD` | Used only by `docker-compose.postgres.yml`. Letters and digits | unset |
| `DEFAULT_ADMIN_USERNAME` | Admin account created on the first start only | `admin` |
| `DEFAULT_ADMIN_PASSWORD` | Password for that account. If empty, a random one is generated and saved as `initial_admin_password` in the data directory, readable only by the backend's user | generated |
| `DEFAULT_ADMIN_EMAIL`, `DEFAULT_ADMIN_PHONE` | Contact details for that account. The email is where its alerts go, and each user can change their own in **Settings → Notifications** | `admin@abusebox.local` |
| `ABUSEIPDB_API_KEY` | Enables AbuseIPDB reputation checks ([free key](https://www.abuseipdb.com/account/api)) | unset |
| `SPAMHAUS_DQS_KEY` | Spamhaus [Data Query Service](https://www.spamhaus.com/data-access/free-data-query-service/) key. When set, Spamhaus lookups use your key instead of the public mirror. The free public mirror is for non-commercial use only; ISPs and commercial users need a paid key | unset |
| `ABUSIX_API_KEY` | Abusix Guardian Mail (formerly Mail Intelligence) key. When set, `combined.mail.abusix.zone` is queried as well. Free for low volume; sign up at [abusix.com](https://abusix.com/) | unset |
| `DNSBL_NAMESERVERS` | Comma-separated DNS resolvers for blacklist lookups. Docker Compose sets this to its bundled `unbound`. Spamhaus and some others refuse public resolvers; see [Blacklists that show "No answer"](troubleshooting.md#blacklists-that-show-no-answer) | bundled resolver |
| `SCHEDULER_ENABLED` | Run periodic background checks. Can also be changed in Settings | `true` |
| `SCHEDULER_INTERVAL_MINUTES` | How often the scheduler checks due assets | `360` |
| `WHOIS_TIMEOUT_SECONDS` | Total seconds for one WHOIS lookup, split evenly across IPv6 and IPv4. Some registries block a client on one family and answer it on the other | `30` |
| `WHOIS_CACHE_MINUTES` | How long a successful WHOIS answer is reused before asking again. `0` disables caching | `360` |
| `MAIL_CHECK_HELO` | The name the mail-server check gives in `EHLO`. The default, under the reserved `.invalid` domain, tells a server's operator who connected and can never resolve to anyone | `abusebox.invalid` |
| `SMTP_HOST` | SMTP server for email alerts. Alerts go to the email address of the asset's owner; each user sets theirs in **Settings → Notifications** | unset |
| `SMTP_PORT` | `587` uses STARTTLS, `465` uses TLS from the start | `587` |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS` | The rest of the SMTP settings | unset |
| `WEBHOOK_URL` | Webhook for alerts (Slack and Discord URLs get chat messages). A URL set in Settings → Notifications takes precedence | unset |
| `MAX_ASSETS_PER_USER` | How many assets each non-admin user can add | `1000` |
| `DISABLE_API_DOCS` | `true` hides the Swagger and ReDoc pages and the OpenAPI schema | `false` |

> DNS Records, SSL Checker, WHOIS, SPF/DKIM/DMARC, and Server Status work out of the box with no API keys.

## Risk score

**Settings → Risk score** chooses which score ranks your assets, for everyone on the install. The page shows both side by side, with the reason for each difference, before you change anything.

| | Score 1 (default) | Score 2 (preview, the default from 2.0) |
|---|---|---|
| Blacklists | 40 | 40. A listing that came back after removal counts for half as much again. For a web server or a domain, listings about the provider's range are left out |
| Reachability | 20, ports 80 and 443 | 18, port 25 for a mail server |
| Mail setup | 8, SPF/DKIM/DMARC grade | 14, the grade plus reverse DNS, greeting and STARTTLS |
| Certificate | 14, the web one | 12, the mail one for a mail server |
| Domain expiry | 12 | 10 |
| AbuseIPDB | 6 | 6, not for a domain |

Score 2 depends on each asset's **role**: mail server, web server or domain. AbuseBox works it out from what the checks see, and you can set it under **Edit**. A host that has answered mail once stays a mail server when port 25 stops answering, since that is when it matters. When nothing settles it the role is "not known" and nothing is left out.

Neither score is a probability. Both add up findings the checks made, so assets can be ranked, and both show every factor. What score 2 left out, and why, is listed under it.
