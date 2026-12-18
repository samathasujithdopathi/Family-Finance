from django.conf import settings
from django.db import models
from django.db.models import Q


class Household(models.Model):
    name = models.CharField(max_length=120, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class HouseholdMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "OWNER", "Owner"
        MEMBER = "MEMBER", "Member"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="household_membership",
    )
    household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        related_name="memberships",
    )
    role = models.CharField(max_length=10, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=["OWNER", "MEMBER"]),
                name="household_membership_role_valid",
            ),
            models.UniqueConstraint(
                fields=("household", "role"),
                condition=Q(is_active=True, role="OWNER"),
                name="one_active_owner_per_household",
            ),
            models.UniqueConstraint(
                fields=("household", "role"),
                condition=Q(is_active=True, role="MEMBER"),
                name="one_active_member_per_household",
            ),
        ]

    def __str__(self):
        return f"{self.user_id} - {self.household_id}"


class AuditEvent(models.Model):
    household = models.ForeignKey(
        Household,
        on_delete=models.PROTECT,
        related_name="audit_events",
        null=True,
        blank=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=50)
    model_label = models.CharField(max_length=100)
    object_id = models.CharField(max_length=100, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class LoginAttempt(models.Model):
    identifier = models.CharField(max_length=150)
    ip_address = models.CharField(max_length=45)
    failed_count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("identifier", "ip_address"),
                name="unique_login_attempt_id_ip",
            )
        ]

    def __str__(self):
        return f"{self.identifier}@{self.ip_address}"


class UserTOTPDevice(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="totp_device",
    )
    encrypted_secret = models.CharField(max_length=512)
    is_confirmed = models.BooleanField(default=False)
    last_verified_step = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"TOTP device for {self.user_id}"


class TOTPRecoveryCode(models.Model):
    device = models.ForeignKey(
        UserTOTPDevice,
        on_delete=models.CASCADE,
        related_name="recovery_codes",
    )
    code_hash = models.CharField(max_length=256)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Recovery code {self.pk}"
