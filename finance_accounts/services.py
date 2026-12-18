from django.db import transaction

from .models import Category


DEFAULT_CATEGORIES = {
    "INCOME": (
        "Salary",
        "Business Income",
        "Rental Income",
        "Interest Income",
        "Other Income",
    ),
    "EXPENSE": (
        "Groceries",
        "Rent",
        "Electricity",
        "Utilities",
        "Transportation",
        "Shopping",
        "Medical",
        "Education",
        "Travel",
        "Entertainment",
        "Other Expenses",
    ),
}


@transaction.atomic
def ensure_default_categories(household):
    for category_type, names in DEFAULT_CATEGORIES.items():
        for name in names:
            Category.objects.get_or_create(
                household=household,
                category_type=category_type,
                name=name,
            )
