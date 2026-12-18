from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import AuditEvent, Household
from reports.services import get_household_reminders


class Command(BaseCommand):
    help = "Evaluate upcoming and overdue in-app reminders for all households."

    def handle(self, *args, **options):
        today = timezone.localdate()
        evaluated = 0
        for household in Household.objects.all():
            reminders = get_household_reminders(household, as_of=today)
            overdue_count = sum(1 for r in reminders if r.state == "OVERDUE")
            due_today_count = sum(1 for r in reminders if r.state == "DUE_TODAY")
            upcoming_count = sum(1 for r in reminders if r.state == "UPCOMING")
            AuditEvent.objects.create(
                household=household,
                actor=None,
                action="reminders.check",
                model_label="reports.ReminderDismissal",
                object_id=str(household.pk),
                metadata={
                    "as_of": today.isoformat(),
                    "overdue_count": overdue_count,
                    "due_today_count": due_today_count,
                    "upcoming_count": upcoming_count,
                },
            )
            evaluated += 1
        self.stdout.write(
            self.style.SUCCESS(f"Evaluated reminders for {evaluated} household(s).")
        )
