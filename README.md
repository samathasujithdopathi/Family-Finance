# Family Finance Vault

Private, two-member household finance Progressive Web Application built with Django and PostgreSQL (`INR`, `Asia/Kolkata`).

## Local Setup

1. Install Python 3.12, Docker Desktop, and PowerShell.
2. Create `.env` from `.env.example`:
   ```powershell
   Copy-Item .env.example .env
   ```
3. Set local secrets in `.env` (`DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, etc.).
4. Start PostgreSQL:
   ```powershell
   docker compose up -d postgres
   ```
   Compose publishes PostgreSQL on `127.0.0.1:5433`.
5. Install dependencies and apply migrations:
   ```powershell
   python -m pip install -r requirements-dev.txt
   python manage.py check
   python manage.py migrate
   python manage.py runserver
   ```
6. Open `http://127.0.0.1:8000/health/ready/` to confirm app and PostgreSQL health.

## Household Provisioning & MFA

Initialize the household and first owner interactively (no default passwords, no public sign-up):
```powershell
python manage.py bootstrap_household --household-name "Our Household" --username "owner"
```
Add the second household member:
```powershell
python manage.py add_household_member --household-name "Our Household" --owner-username "owner" --username "member"
```
Open `http://127.0.0.1:8000/login/`. Provisioned users must change their initial password before accessing household pages and should enable TOTP two-factor authentication under **Security**.

## Documentation

- [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md) — product specification and calculation rules.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Django apps, models, and documented formulas.
- [docs/SECURITY.md](docs/SECURITY.md) — access isolation, MFA, throttling, PWA cache policy, and threat model.
- [docs/OPERATIONS.md](docs/OPERATIONS.md) — Ubuntu VPS Docker/Caddy deployment, backups, and restore procedures.
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md) — automated test, security check, and backup restore verification results.

## License

This project is licensed under the [MIT License](LICENSE).
