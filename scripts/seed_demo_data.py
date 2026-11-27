"""Load sample expenses (including a duplicate invoice and an outlier) for demos.

Run it against the same database file the gateway uses:
    EXPENSE_DB_PATH=data/expenses.db python scripts/seed_demo_data.py
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "expense-service"))
from expense_service import ExpenseService as S  # noqa: E402

m = date.today().strftime("%Y-%m")
rows = [
    ("AWS", 412.18, "software", "01", "INV-7781"),
    ("GitHub", 84.00, "software", "02", "GH-2231"),
    ("Figma", 45.00, "software", "03", "FG-901"),
    ("Delta Airlines", 389.40, "travel", "04", "DL-55"),
    ("Uber", 32.10, "travel", "05", ""),
    ("Uber", 27.80, "travel", "06", ""),
    ("Uber", 41.25, "travel", "08", ""),
    ("Uber", 36.90, "travel", "09", ""),
    ("Marriott", 2140.00, "travel", "10", "MR-3310"),  # outlier
    ("Blue Bottle", 18.50, "meals", "11", ""),
    ("Staples", 129.99, "office", "12", "ST-4410"),
    ("AWS", 412.18, "software", "14", "INV-7781"),     # duplicate invoice
    ("Upwork", 1200.00, "contractors", "15", "UW-88"),
]
for vendor, amount, cat, day, inv in rows:
    S.add_expense(vendor, amount, cat, f"{m}-{day}", "", inv)
print(f"Seeded {len(rows)} expenses for {m}.")
