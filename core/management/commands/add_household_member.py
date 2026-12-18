import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Household
from core.services import MembershipError, add_household_member


class Command(BaseCommand):
    help = "Securely add the second account to an existing household"

    def add_arguments(self, parser):
        parser.add_argument("--household-name")
        parser.add_argument("--owner-username")
        parser.add_argument("--username")

    @transaction.atomic
    def handle(self, *args, **options):
        household_name = options["household_name"] or input("Household name: ").strip()
        owner_username = (
            options["owner_username"] or input("Acting owner username: ").strip()
        )
        username = options["username"] or input("Member username: ").strip()

        if not household_name or not owner_username or not username:
            raise CommandError(
                "Household name, owner username and username are required"
            )

        User = get_user_model()
        try:
            household = Household.objects.get(name=household_name)
            owner = User.objects.get(username=owner_username)
        except Household.DoesNotExist:
            raise CommandError("Household was not found")
        except User.DoesNotExist:
            raise CommandError("Acting owner was not found")

        password = getpass.getpass("Member password: ")
        password_confirmation = getpass.getpass("Confirm member password: ")
        if password != password_confirmation:
            raise CommandError("Passwords do not match")
        if not password:
            raise CommandError("Password is required")

        if User.objects.filter(username=username).exists():
            raise CommandError("A user with that username already exists")

        member = User(username=username)
        try:
            validate_password(password, member)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages))

        member.set_password(password)
        member.save()
        try:
            membership = add_household_member(
                actor=owner,
                household=household,
                member_user=member,
            )
        except (PermissionError, MembershipError) as exc:
            raise CommandError(str(exc))

        self.stdout.write(
            self.style.SUCCESS(f"Created member membership {membership.pk}")
        )
