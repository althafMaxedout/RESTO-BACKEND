# Restaurant backend

## Local environment

Install dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. On a fresh checkout, copy `.env.example` to `.env` in this directory. Django reads it for management commands and the web app. Existing shell variables take priority. Restart Django after editing the file.

The development defaults keep the local SQLite database and reuse the ignored `.django-secret`. Set `DJANGO_DEBUG=1` to enable local Swagger. Leave `MENU_BASE_URL` empty for the local customer app, or set it to the customer HTTPS origin before downloading QR codes for phones.

Keep real credentials out of Git. The React apps use their own shared `.env.local` in the frontend workspace.

## Deployment settings

Set `DJANGO_ENV=production` in the deployment environment to skip the local file. Supply a unique, randomly generated `DJANGO_SECRET_KEY` of at least 50 characters and explicit `DJANGO_ALLOWED_HOSTS`. Use the customer HTTPS origin for `MENU_BASE_URL`. Leave out the QR code and any path.

Set `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and the database host and port. The production default for `POSTGRES_SSLMODE` is `verify-full`. Configure the database provider's CA and matching server hostname. Development still supports SQLite.

Run `python manage.py check --deploy` with production settings before deployment. HSTS applies to the configured host. Review warnings W005 and W021 with the domain owner before enabling HSTS across all subdomains or opting into browser preloading.

See [Architecture and startup](ARCHITECTURE.md#local-startup) for setup and roles.
