import secrets

from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth import login as auth_login
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView
from django.contrib.auth.views import PasswordChangeView as DjangoPasswordChangeView
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from core.access import (
    get_active_membership,
    household_member_required,
    require_household,
)
from core.crypto import (
    build_otpauth_uri,
    decrypt_secret,
    encrypt_secret,
    generate_totp_secret,
    verify_totp_code,
)
from core.models import (
    AuditEvent,
    HouseholdMembership,
    TOTPRecoveryCode,
    UserTOTPDevice,
)
from core.security import (
    clear_failed_auth_attempts,
    get_client_ip,
    get_throttle_status,
    record_failed_auth_attempt,
)
from reports.services import get_complete_dashboard_summary


class SecureLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = (request.POST.get("username") or "").strip()
        ip_address = get_client_ip(request)
        locked, _ = get_throttle_status(username, ip_address)
        if locked:
            form = self.get_form()
            form.add_error(
                None,
                "Too many failed login attempts. Please wait before trying again.",
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.get_user()
        ip_address = get_client_ip(self.request)
        try:
            membership = get_active_membership(user)
        except (HouseholdMembership.DoesNotExist, PermissionDenied):
            return self.form_invalid(form)

        clear_failed_auth_attempts(identifier=user.username, ip_address=ip_address)
        device = UserTOTPDevice.objects.filter(user=user, is_confirmed=True).first()
        if device is not None:
            self.request.session.cycle_key()
            self.request.session["pending_mfa_user_id"] = user.pk
            self.request.session["pending_mfa_next"] = (
                self.request.POST.get("next") or self.request.GET.get("next") or ""
            )
            return redirect("mfa_verify")

        auth_login(self.request, user)
        if membership.must_change_password:
            return redirect("password_change")
        return redirect("dashboard")

    def form_invalid(self, form):
        username = (self.request.POST.get("username") or "").strip()
        ip_address = get_client_ip(self.request)
        record_failed_auth_attempt(identifier=username, ip_address=ip_address)
        form.add_error(None, "Unable to log in with those credentials.")
        return super().form_invalid(form)


class MFAVerifyView(View):
    template_name = "accounts/mfa_verify.html"

    def _get_pending_user(self, request):
        uid = request.session.get("pending_mfa_user_id")
        if not uid:
            return None
        User = get_user_model()
        return User.objects.filter(pk=uid, is_active=True).first()

    def get(self, request):
        if self._get_pending_user(request) is None:
            return redirect("login")
        return render(request, self.template_name)

    def post(self, request):
        user = self._get_pending_user(request)
        if user is None:
            return redirect("login")
        try:
            membership = get_active_membership(user)
        except PermissionDenied:
            request.session.pop("pending_mfa_user_id", None)
            return redirect("login")

        ip_address = get_client_ip(request)
        throttle_id = f"mfa:{user.username}"
        locked, _ = get_throttle_status(throttle_id, ip_address)
        if locked:
            return render(
                request,
                self.template_name,
                {"error": "Too many MFA attempts. Please wait and try again."},
                status=429,
            )

        device = UserTOTPDevice.objects.filter(user=user, is_confirmed=True).first()
        if device is None:
            return redirect("login")

        code = (request.POST.get("code") or "").strip()
        secret = decrypt_secret(device.encrypted_secret)
        matched_step = verify_totp_code(
            secret, code, last_step=device.last_verified_step
        )
        verified_via_recovery = False
        if matched_step is not None:
            device.last_verified_step = matched_step
            device.save(update_fields=["last_verified_step"])
        else:
            for rec in device.recovery_codes.filter(used_at__isnull=True):
                if check_password(code.upper(), rec.code_hash):
                    rec.used_at = timezone.now()
                    rec.save(update_fields=["used_at"])
                    verified_via_recovery = True
                    break

        if matched_step is None and not verified_via_recovery:
            record_failed_auth_attempt(
                identifier=throttle_id,
                ip_address=ip_address,
                household=membership.household,
            )
            return render(
                request,
                self.template_name,
                {"error": "Invalid verification or recovery code."},
            )

        clear_failed_auth_attempts(identifier=throttle_id, ip_address=ip_address)
        next_url = request.session.pop("pending_mfa_next", "")
        request.session.pop("pending_mfa_user_id", None)
        auth_login(request, user)
        AuditEvent.objects.create(
            household=membership.household,
            actor=user,
            action="auth.mfa_login",
            model_label="core.UserTOTPDevice",
            object_id=str(device.pk),
            metadata={"recovery_code_used": verified_via_recovery},
        )
        if membership.must_change_password:
            return redirect("password_change")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("dashboard")


class PasswordChangeView(LoginRequiredMixin, DjangoPasswordChangeView):
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("dashboard")

    def dispatch(self, request, *args, **kwargs):
        get_active_membership(request.user)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        membership = get_active_membership(self.request.user)
        membership.must_change_password = False
        membership.save(update_fields=["must_change_password"])
        update_session_auth_hash(self.request, self.request.user)
        return response


@household_member_required
def security_settings(request):
    membership = request.household_membership
    device = UserTOTPDevice.objects.filter(user=request.user, is_confirmed=True).first()
    unused_recovery_count = (
        device.recovery_codes.filter(used_at__isnull=True).count() if device else 0
    )
    recent_audit = AuditEvent.objects.filter(household=membership.household).order_by(
        "-created_at"
    )[:15]
    return render(
        request,
        "accounts/security.html",
        {
            "membership": membership,
            "mfa_device": device,
            "unused_recovery_count": unused_recovery_count,
            "recent_audit": recent_audit,
        },
    )


@household_member_required
def mfa_setup(request):
    membership = request.household_membership
    existing = UserTOTPDevice.objects.filter(
        user=request.user, is_confirmed=True
    ).first()
    if existing is not None:
        messages.info(request, "Two-factor authentication is already enabled.")
        return redirect("security_settings")

    device = UserTOTPDevice.objects.filter(user=request.user).first()
    if device is None:
        secret = generate_totp_secret()
        device = UserTOTPDevice.objects.create(
            user=request.user,
            encrypted_secret=encrypt_secret(secret),
            is_confirmed=False,
        )
    else:
        secret = decrypt_secret(device.encrypted_secret)

    error = None
    if request.method == "POST":
        code = (request.POST.get("code") or "").strip()
        step = verify_totp_code(secret, code)
        if step is None:
            error = "Enter a valid 6-digit code from your authenticator app."
        else:
            device.is_confirmed = True
            device.confirmed_at = timezone.now()
            device.last_verified_step = step
            device.save(
                update_fields=["is_confirmed", "confirmed_at", "last_verified_step"]
            )
            device.recovery_codes.all().delete()
            raw_codes = []
            for _ in range(8):
                raw_code = secrets.token_hex(5).upper()
                raw_codes.append(raw_code)
                TOTPRecoveryCode.objects.create(
                    device=device,
                    code_hash=make_password(raw_code),
                )
            AuditEvent.objects.create(
                household=membership.household,
                actor=request.user,
                action="auth.mfa_enable",
                model_label="core.UserTOTPDevice",
                object_id=str(device.pk),
            )
            return render(
                request,
                "accounts/mfa_recovery_codes.html",
                {"recovery_codes": raw_codes},
            )

    otpauth_uri = build_otpauth_uri(
        username=request.user.username,
        issuer="Family Finance Vault",
        secret=secret,
    )
    return render(
        request,
        "accounts/mfa_setup.html",
        {"secret": secret, "otpauth_uri": otpauth_uri, "error": error},
    )


@household_member_required
def mfa_disable(request):
    membership = request.household_membership
    device = UserTOTPDevice.objects.filter(user=request.user, is_confirmed=True).first()
    if device is None:
        return redirect("security_settings")

    error = None
    if request.method == "POST":
        password = request.POST.get("password") or ""
        if not request.user.check_password(password):
            error = "Password is incorrect."
        else:
            device_pk = str(device.pk)
            device.delete()
            AuditEvent.objects.create(
                household=membership.household,
                actor=request.user,
                action="auth.mfa_disable",
                model_label="core.UserTOTPDevice",
                object_id=device_pk,
            )
            messages.success(request, "Two-factor authentication disabled.")
            return redirect("security_settings")
    return render(request, "accounts/mfa_disable.html", {"error": error})


@household_member_required
def dashboard(request):
    membership = request.household_membership
    summary = get_complete_dashboard_summary(membership.household, request.GET)
    if summary["period"].get("was_invalid"):
        messages.warning(
            request,
            "Invalid month format; showing the current month instead.",
        )

    return render(
        request,
        "accounts/dashboard.html",
        {
            "membership": membership,
            "household": membership.household,
            "summary": summary,
            "period": summary["period"],
            "selected_month": summary["selected_month"],
            "total_income": summary["total_income"],
            "total_expenses": summary["total_expenses"],
            "net_cash_flow": summary["net_cash_flow"],
            "active_tracked_cash": summary["active_tracked_cash"],
            "income_breakdown": summary["income_breakdown"],
            "expense_breakdown": summary["expense_breakdown"],
            "recent_income": summary["recent_income"],
            "recent_expenses": summary["recent_expenses"],
        },
    )


class HouseholdDetailView(LoginRequiredMixin, View):
    def get(self, request, household_id):
        membership = require_household(request.user, household_id)
        return render(
            request,
            "accounts/household_detail.html",
            {"membership": membership, "household": membership.household},
        )
