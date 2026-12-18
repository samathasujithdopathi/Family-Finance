from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditEvent, Household, HouseholdMembership
from core.services import add_household_member, bootstrap_household
from expenses.models import ExpenseEntry
from finance_accounts.models import FinancialAccount
from finance_accounts.services import calculate_account_balance
from income.models import IncomeEntry

from .models import InvestmentAccount, InvestmentActivity, InvestmentValuation
from .services import calculate_investment_summary, get_portfolio_summary


class InvestmentModuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            username="inv_owner",
            password="Strong-Password-123",
        )
        cls.household, cls.owner_membership = bootstrap_household(
            name="Invest Household",
            owner_user=cls.owner,
        )
        cls.owner_membership.must_change_password = False
        cls.owner_membership.save(update_fields=["must_change_password"])

        cls.member = User.objects.create_user(
            username="inv_member",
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
            username="inv_other",
            password="Strong-Password-789",
        )
        cls.other_household = Household.objects.create(name="Other Invest Household")
        HouseholdMembership.objects.create(
            household=cls.other_household,
            user=cls.other_owner,
            role=HouseholdMembership.Role.OWNER,
            is_active=True,
            must_change_password=False,
        )

        cls.bank = FinancialAccount.objects.create(
            household=cls.household,
            name="Investment Bank",
            account_type=FinancialAccount.AccountType.BANK,
            opening_balance=Decimal("100000.00"),
            opening_balance_date=date(2025, 1, 1),
            created_by=cls.owner,
        )

    def test_contributions_withdrawals_valuations_cash_and_gain_loss(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            reverse("investment_add"),
            {
                "name": "Nifty 50 Index SIP",
                "asset_type": InvestmentAccount.AssetType.SIP,
                "provider_name": "Zerodha Coin",
                "account_reference": "FOLIO-123",
                "owner_member": self.owner.pk,
                "is_sip": "on",
                "sip_amount": "10000.00",
                "sip_day": "10",
                "is_active": "on",
            },
        )
        inv = InvestmentAccount.objects.get(
            household=self.household, name="Nifty 50 Index SIP"
        )
        self.assertRedirects(resp, reverse("investment_detail", args=[inv.pk]))

        # Record contribution (10,000) and purchase (15,000) from bank account.
        self.client.post(
            reverse("investment_record_activity", args=[inv.pk]),
            {
                "activity_type": InvestmentActivity.ActivityType.CONTRIBUTION,
                "activity_date": "2025-02-10",
                "amount": "10000.00",
                "units": "50.0000",
                "unit_price": "200.0000",
                "source_account": self.bank.pk,
            },
        )
        self.client.force_login(self.member)
        self.client.post(
            reverse("investment_record_activity", args=[inv.pk]),
            {
                "activity_type": InvestmentActivity.ActivityType.PURCHASE,
                "activity_date": "2026-01-10",
                "amount": "15000.00",
                "source_account": self.bank.pk,
            },
        )
        # Bank cash reduced by 25,000 -> 75,000.00; NOT counted in ExpenseEntry!
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("75000.00"),
        )
        self.assertFalse(ExpenseEntry.objects.filter(household=self.household).exists())

        # Partial withdrawal (5,000 with realised gain 800) + dividend (400) -> inflows!
        self.client.post(
            reverse("investment_record_activity", args=[inv.pk]),
            {
                "activity_type": InvestmentActivity.ActivityType.WITHDRAWAL,
                "activity_date": "2026-02-01",
                "amount": "5000.00",
                "realised_gain_loss": "800.00",
                "source_account": self.bank.pk,
            },
        )
        self.client.post(
            reverse("investment_record_activity", args=[inv.pk]),
            {
                "activity_type": InvestmentActivity.ActivityType.DIVIDEND_INTEREST,
                "activity_date": "2026-02-05",
                "amount": "400.00",
                "source_account": self.bank.pk,
            },
        )
        # Bank cash: 75,000 + 5,000 + 400 = 80,400.00; IncomeEntry remains untouched!
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("80400.00"),
        )
        self.assertFalse(IncomeEntry.objects.filter(household=self.household).exists())

        # Before manual valuation, unrealised_gain_loss is None (never invented).
        pre_val = calculate_investment_summary(inv)
        self.assertIsNone(pre_val.latest_valuation)
        self.assertIsNone(pre_val.unrealised_gain_loss)

        # Record two historical valuations; latest is 24,500.00.
        self.client.post(
            reverse("investment_record_valuation", args=[inv.pk]),
            {
                "valuation_date": "2026-01-31",
                "market_value": "22000.00",
                "source_note": "CAMS Jan 2026",
            },
        )
        self.client.post(
            reverse("investment_record_valuation", args=[inv.pk]),
            {
                "valuation_date": "2026-02-28",
                "market_value": "24500.00",
                "source_note": "CAMS Feb 2026",
            },
        )
        summary = calculate_investment_summary(inv)
        # Net: 25,000 - 5,000 = 20,000; unrealised: 24,500 - 20,000 = 4,500.
        self.assertEqual(summary.net_contributions, Decimal("20000.00"))
        self.assertEqual(summary.realised_gain_loss, Decimal("800.00"))
        self.assertEqual(summary.latest_valuation.market_value, Decimal("24500.00"))
        self.assertEqual(summary.unrealised_gain_loss, Decimal("4500.00"))

        # Historical date filter returns Jan valuation (22,000) & net cost 25,000.
        jan_summary = calculate_investment_summary(inv, as_of_date=date(2026, 1, 31))
        self.assertEqual(jan_summary.latest_valuation.market_value, Decimal("22000.00"))
        self.assertEqual(jan_summary.unrealised_gain_loss, Decimal("-3000.00"))

        # Voiding withdrawal restores net cost to 25,000 and bank cash to 75,400.
        wd = InvestmentActivity.objects.get(
            investment=inv, activity_type=InvestmentActivity.ActivityType.WITHDRAWAL
        )
        self.client.post(
            reverse("investment_activity_void", args=[wd.pk]),
            {"reason": "Wrong folio"},
        )
        self.assertEqual(
            calculate_account_balance(self.bank).tracked_balance,
            Decimal("75400.00"),
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                household=self.household, action="investment_activity.void"
            ).exists()
        )

        # Portfolio summary & annual contributions + PPF holding.
        InvestmentAccount.objects.create(
            household=self.household,
            name="PPF Account",
            asset_type=InvestmentAccount.AssetType.PPF,
            created_by=self.owner,
        )
        portfolio = get_portfolio_summary(self.household)
        self.assertEqual(portfolio.valued_count, 1)
        self.assertEqual(portfolio.unvalued_count, 1)
        self.assertEqual(len(portfolio.annual_contributions), 2)
        list_resp = self.client.get(reverse("investment_list"))
        self.assertContains(list_resp, "manually entered")
        self.assertContains(list_resp, "not an annualised")

    def test_cross_household_isolation_and_csrf(self):
        inv = InvestmentAccount.objects.create(
            household=self.household,
            name="Alpha PPF",
            asset_type=InvestmentAccount.AssetType.PPF,
            created_by=self.owner,
        )
        InvestmentValuation.objects.create(
            household=self.household,
            investment=inv,
            valuation_date=date(2026, 1, 1),
            market_value=Decimal("50000.00"),
            source_note="Passbook",
            created_by=self.owner,
        )

        self.client.force_login(self.other_owner)
        self.assertEqual(
            self.client.get(reverse("investment_detail", args=[inv.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("investment_record_activity", args=[inv.pk]), {}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("investment_record_valuation", args=[inv.pk]), {}
            ).status_code,
            404,
        )
        other_list = self.client.get(reverse("investment_list"))
        self.assertNotContains(other_list, "Alpha PPF")

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(
            csrf_client.post(reverse("investment_add"), {}).status_code, 403
        )
