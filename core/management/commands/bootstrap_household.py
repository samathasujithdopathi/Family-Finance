import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.services import MembershipError, bootstrap_household


class Command(BaseCommand):
    help = "Securely create the initial household and owner account"

    def add_arguments(self, parser):
        parser.add_argument("--household-name")
        parser.add_argument("--username")

    @transaction.atomic
    def handle(self, *args, **options):
        household_name = options["household_name"] or input("Household name: ").strip()
        username = options["username"] or input("Owner username: ").strip()

        if not household_name or not username:
            raise CommandError("Household name and username are required")

        password = getpass.getpass("Owner password: ")
        password_confirmation = getpass.getpass("Confirm owner password: ")
        if password != password_confirmation:
            raise CommandError("Passwords do not match")
        if not password:
            raise CommandError("Password is required")

        User = get_user_model()
        if User.objects.filter(username=username).exists():
            raise CommandError("A user with that username already exists")

        owner = User(username=username)
        try:
            validate_password(password, owner)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages))

        owner.set_password(password)
        owner.save()
        try:
            household, membership = bootstrap_household(
                name=household_name,
                owner_user=owner,
            )
        except MembershipError as exc:
            raise CommandError(str(exc))

        self.stdout.write(
            self.style.SUCCESS(
                f"Created household {household.pk} and owner membership {membership.pk}"
            )
        )
