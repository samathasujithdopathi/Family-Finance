# Family Finance Vault

Private household finance application built with Django and PostgreSQL.

## Local setup

1. Install Python 3.12, Docker Desktop, and PowerShell.
2. Create the environment file:

   ```powershell
   Copy-Item .env.example .env
   ```

3. Replace the development password and Django secret in `.env`.
4. Create and start PostgreSQL:

   ```powershell
   docker compose up -d postgres
   ```

   The Compose service publishes PostgreSQL on host port `5433` because port
   `5432` may be used by another local service.

5. Create a virtual environment and install dependencies:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements-dev.txt
   ```

6. Run Django checks and migrations:

   ```powershell
   python manage.py check
   python manage.py migrate
   python manage.py runserver
   ```

Open `http://127.0.0.1:8000/health/`. PostgreSQL is the only supported database.

## Household setup

Initialize the first household and owner interactively:

```powershell
python manage.py bootstrap_household --household-name "Our Household" --username "owner"
```

The command prompts for the password without echoing it. It refuses duplicate
initialization and creates no default credentials.

Add the second member as an existing owner:

```powershell
python manage.py add_household_member --household-name "Our Household" --owner-username "owner" --username "member"
```

This command prompts for the member password and refuses to add a third active
member or an unauthorized acting owner.

Open `http://127.0.0.1:8000/login/`. Provisioned users must change their
initial password before reaching the dashboard. Password changes use Django's
built-in validators and password hash format.

## Household security architecture

Household-owned models must have a `household` foreign key and every query must
derive that household from the authenticated user's active membership. Future
views and services must use `get_active_membership()` or
`get_household_object()` and must never trust a submitted household ID. No
membership can be created through a browser endpoint.

The mandatory pattern is:

```python
membership = get_active_membership(request.user)
objects = MyModel.objects.filter(household=membership.household)
```

Unauthenticated users, users without membership, inactive members and users
from another household are denied.
