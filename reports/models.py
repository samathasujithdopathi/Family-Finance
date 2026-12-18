from django.conf import settings
from django.db import models


class ReminderDismissal(models.Model):
    household = models.ForeignKey(
        "core.Household",
        on_delete=models.PROTECT,
        related_name="reminder_dismissals",
    )
    reminder_key = models.CharField(max_length=160)
    due_date = models.DateField()
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="dismissed_reminders",
    )
    dismissed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("household", "reminder_key"),
                name="unique_reminder_dismissal_per_hh",
            )
        ]
        ordering = ("-dismissed_at",)

    def __str__(self):
        return f"{self.household_id}:{self.reminder_key}"
