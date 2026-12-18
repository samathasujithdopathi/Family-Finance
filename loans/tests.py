from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry
from finance_accounts.models import FinancialAccount
from finance_accounts.services import calculate_account_balance

from .models import Loan, LoanBalanceSnapshot, LoanInstallment, LoanPayment
from .services import clamp_due_date, simulate_early_repayment


class LoanModuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="loan_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Loan Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="loan_member",
            password="Strong-Password-456",
        )
        cls.member_membership = add_household_member(
            actor=cls.owner,
            household=cls.household,
            member_user=cls.member,
        )
        cls.member_membership.must_change_password = False
        cls.member_membership.save(update_fields=["must_change_password"])

        cls.other_owner = User.objects.create_user(
            username="loan_other",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Loan Household")
        HouseholdMembership.objects.create(
            household=cls.other_household,
            user=cls.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="EMI Checking",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("100000.00"),
            opening_balance_date=date(2024, 1, 1),
            created_by=cls.owner,
        )

    def test_due_day_clamping_month_ends_and_leap_year(self):
        self.assertEqual(clamp_due_date(2024, 2, 31), date(2024, 2, 29))
        self.assertEqual(clamp_due_date(2025, 2, 31), date(2025, 2, 28))
        self.assertEqual(clamp_due_date(2026, 4, 31), date(2026, 4, 30))

    def test_loan_schedule_partial_payment_void_prepayment_and_cash_impact(self):
        self.client.force_login(self.owner)
        create_resp = self.client.post(
            reverse("loan_add"),
            {
                "name": "Home Loan",
                "lender_name": "SBI",
                "loan_type": Loan.LoanType.HOME,
                "original_principal": "500000.00",
                "current_outstanding_principal": "500000.00",
                "interest_rate_type": Loan.InterestRateType.UNKNOWN,
                "start_date": "2024-01-31",
                "tenure_months": "3",
                "emi_amount": "20000.00",
                "due_day": "31",
                "next_due_date": "2024-01-31",
                "status": Loan.Status.ACTIVE,
            },
        )
        loan = Loan.objects.get(household=self.household, name="Home Loan")
        self.assertRedirects(create_resp, reverse("loan_detail", args=[loan.pk]))

        # Generate 3 installments without fabricating P/I splits (rate unknown).
        gen_resp = self.client.post(
            reverse("loan_generate_schedule", args=[loan.pk]),
            {"first_due_date": "2024-01-31", "count": "3"},
        )
        self.assertRedirects(gen_resp, reverse("loan_detail", args=[loan.pk]))
        insts = list(loan.installments.order_by("installment_number"))
        self.assertEqual(
            [i.due_date for i in insts],
            [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31)],
        )
        self.assertIsNone(insts[0].principal_component)
        self.assertIsNone(insts[0].interest_component)

        # Partial payment of 12,000 against installment 1 (no fabricated split).
        self.client.force_login(self.member)
        self.client.post(
            reverse("loan_record_payment", args=[loan.pk]),
            {
                "installment": insts[0].pk,
                "payment_date": "2024-01-31",
                "amount": "12000.00",
                "source_account": self.bank.pk,
            },
        )
        insts[0].refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(insts[0].status, LoanInstallment.Status.PARTIAL)
        self.assertEqual(insts[0].amount_paid, Decimal("12000.00"))
        # Bank cash drops by 12,000, while ExpenseEntry stays empty.
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("88000.00"),
        )
        self.assertFalse(ExpenseEntry.objects.filter(household=self.household).exists())
        # Unknown P/I split did not fabricate principal reduction.
        self.assertEqual(loan.current_outstanding_principal, Decimal("500000.00"))

        # Paid/partial installment cannot be edited, while unpaid #2 can be edited.
        blocked_edit = self.client.get(reverse("installment_edit", args=[insts[0].pk]))
        self.assertRedirects(blocked_edit, reverse("loan_detail", args=[loan.pk]))
        ok_edit = self.client.post(
            reverse("installment_edit", args=[insts[1].pk]),
            {
                "due_date": "2024-02-29",
                "expected_amount": "21000.00",
                "status": LoanInstallment.Status.UPCOMING,
                "notes": "Revised EMI",
            },
        )
        self.assertRedirects(ok_edit, reverse("loan_detail", args=[loan.pk]))
        insts[1].refresh_from_db()
        self.assertEqual(insts[1].expected_amount, Decimal("21000.00"))

        # Complete installment 1 with explicit P/I split (8,000 = 5,000 P + 3,000 I).
        self.client.post(
            reverse("loan_record_payment", args=[loan.pk]),
            {
                "installment": insts[0].pk,
                "payment_date": "2024-02-02",
                "amount": "8000.00",
                "principal_paid": "5000.00",
                "interest_paid": "3000.00",
                "source_account": self.bank.pk,
            },
        )
        insts[0].refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(insts[0].status, LoanInstallment.Status.PAID)
        self.assertEqual(loan.current_outstanding_principal, Decimal("495000.00"))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("80000.00"),
        )

        # Prepayment of 25,000 reduces principal and bank balance.
        self.client.post(
            reverse("loan_record_payment", args=[loan.pk]),
            {
                "payment_date": "2024-02-15",
                "amount": "25000.00",
                "is_prepayment": "on",
                "source_account": self.bank.pk,
            },
        )
        loan.refresh_from_db()
        self.assertEqual(loan.current_outstanding_principal, Decimal("470000.00"))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("55000.00"),
        )

        # Voiding the prepayment restores principal and cash balance.
        prepay = LoanPayment.objects.get(loan=loan, is_prepayment=True)
        self.client.post(
            reverse("loan_payment_void", args=[prepay.pk]),
            {"reason": "Entered on wrong date"},
        )
        loan.refresh_from_db()
        self.assertEqual(loan.current_outstanding_principal, Decimal("495000.00"))
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("80000.00"),
        )

    def test_lender_reconciliation_and_early_repayment_simulator(self):
        self.client.force_login(self.owner)
        loan = Loan.objects.create(
            household=self.household,
            name="Car Loan",
            loan_type=Loan.LoanType.CAR,
            original_principal=Decimal("300000.00"),
            current_outstanding_principal=Decimal("200000.00"),
            annual_interest_rate=Decimal("12.000"),
            interest_rate_type=Loan.InterestRateType.FIXED,
            start_date=date(2025, 1, 5),
            tenure_months=24,
            emi_amount=Decimal("10000.00"),
            due_day=5,
            created_by=self.owner,
        )
        self.client.post(
            reverse("loan_record_snapshot", args=[loan.pk]),
            {
                "snapshot_date": "2026-01-05",
                "outstanding_principal": "195432.50",
                "source_note": "HDFC Jan 2026 statement",
            },
        )
        loan.refresh_from_db()
        self.assertEqual(loan.current_outstanding_principal, Decimal("195432.50"))
        self.assertEqual(LoanBalanceSnapshot.objects.filter(loan=loan).count(), 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household, action="loan_snapshot.create"
            ).exists()
        )

        # Schedule with explicit reducing-balance estimate works when rate known.
        self.client.post(
            reverse("loan_generate_schedule", args=[loan.pk]),
            {
                "first_due_date": "2026-02-05",
                "count": "2",
                "include_reducing_balance_estimate": "on",
            },
        )
        first_inst = loan.installments.order_by("installment_number").first()
        # 195432.50 * (12 / 1200 = 0.01) = 1954.33 interest, 8045.67 principal.
        self.assertEqual(first_inst.interest_component, Decimal("1954.33"))
        self.assertEqual(first_inst.principal_component, Decimal("8045.67"))

        proj = simulate_early_repayment(
            outstanding_principal=Decimal("100000.00"),
            annual_interest_rate=Decimal("12.000"),
            monthly_emi=Decimal("5000.00"),
            lump_sum_prepayment=Decimal("20000.00"),
            extra_monthly_payment=Decimal("1000.00"),
        )
        self.assertIn("reducing-balance", proj.methodology)
        self.assertGreater(proj.months_saved, 0)
        self.assertGreater(proj.interest_saved, Decimal("0.00"))

        with self.assertRaises(ValidationError):
            simulate_early_repayment(
                outstanding_principal=Decimal("100000.00"),
                annual_interest_rate=Decimal("24.000"),
                monthly_emi=Decimal("1000.00"),
            )

    def test_calendar_and_cross_household_isolation(self):
        loan = Loan.objects.create(
            household=self.household,
            name="Alpha Loan",
            loan_type=Loan.LoanType.PERSONAL,
            original_principal=Decimal("50000.00"),
            current_outstanding_principal=Decimal("40000.00"),
            start_date=date(2026, 1, 1),
            emi_amount=Decimal("5000.00"),
            due_day=15,
            created_by=self.owner,
        )
        LoanInstallment.objects.create(
            household=self.household,
            loan=loan,
            installment_number=1,
            due_date=date(2026, 5, 15),
            expected_amount=Decimal("5000.00"),
        )

        self.client.force_login(self.owner)
        cal = self.client.get(f"{reverse('emi_calendar')}?month=2026-05")
        self.assertContains(cal, "Alpha Loan")

        self.client.force_login(self.other_owner)
        self.assertEqual(
            self.client.get(reverse("loan_detail", args=[loan.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                reverse("loan_record_payment", args=[loan.pk]), {}
            ).status_code,
            404,
        )
        other_cal = self.client.get(f"{reverse('emi_calendar')}?month=2026-05")
        self.assertNotContains(other_cal, "Alpha Loan")

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(reverse("loan_add"), {}).status_code, 403)
