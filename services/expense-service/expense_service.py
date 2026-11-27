"""Expense & invoice tracker - core business logic.

Every public static method on ``ExpenseService`` is exposed by Graftcode Gateway
as an MCP tool. There are no tool wrappers, no HTTP routes and no JSON schemas
here: the gateway builds the MCP tool list from the method signatures.

Rules the gateway relies on:
  * public ``@staticmethod`` methods on a plain class
  * full type annotations on every parameter and the return value
  * primitive parameters (str / int / float); results are returned as JSON
    strings so they marshal cleanly across runtimes
  * the gateway treats every parameter as required, so "" / 0 are accepted
    as "not set" and fall back to the defaults below

Storage is a local SQLite file so the demo runs with zero infrastructure.
"""

import json
import os
import sqlite3
import statistics
from datetime import date, datetime
from pathlib import Path

DB_PATH = Path(os.getenv("EXPENSE_DB_PATH") or Path(__file__).with_name("expenses.db"))

CATEGORIES = (
    "travel", "meals", "software", "hardware", "office",
    "marketing", "utilities", "contractors", "other",
)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS expenses (
               id          INTEGER PRIMARY KEY AUTOINCREMENT,
               spent_on    TEXT    NOT NULL,
               vendor      TEXT    NOT NULL,
               category    TEXT    NOT NULL,
               amount      REAL    NOT NULL,
               currency    TEXT    NOT NULL DEFAULT 'USD',
               note        TEXT    NOT NULL DEFAULT '',
               invoice_no  TEXT    NOT NULL DEFAULT '',
               status      TEXT    NOT NULL DEFAULT 'unpaid',
               created_at  TEXT    NOT NULL
           )"""
    )
    return conn


def _row(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in r.keys()}


def _get(c: sqlite3.Connection, expense_id: int) -> dict:
    return _row(c.execute("SELECT * FROM expenses WHERE id=?", (expense_id,)).fetchone())


def _parse_date(value: str) -> str:
    if not value:
        return date.today().isoformat()
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError(f"Invalid date '{value}', expected YYYY-MM-DD") from exc


class ExpenseService:
    """Expense and invoice tracking for a small team."""

    @staticmethod
    def add_expense(vendor: str, amount: float, category: str = "other",
                    spent_on: str = "", note: str = "", invoice_no: str = "",
                    currency: str = "USD") -> str:
        """Record a new expense or vendor invoice.

        Args:
            vendor: Who was paid, e.g. "AWS" or "Delta Airlines".
            amount: Positive amount spent.
            category: One of travel, meals, software, hardware, office,
                marketing, utilities, contractors, other.
            spent_on: Date in YYYY-MM-DD; defaults to today.
            note: Free-text description.
            invoice_no: Vendor invoice number, if any (used for duplicate detection).
            currency: ISO currency code, default USD.

        Returns:
            JSON of the stored expense record, including its new id.
        """
        if amount <= 0:
            raise ValueError("amount must be positive")
        category = (category or "other").lower()
        currency = currency or "USD"
        if category not in CATEGORIES:
            raise ValueError(f"category must be one of {', '.join(CATEGORIES)}")
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO expenses (spent_on, vendor, category, amount, currency,"
                " note, invoice_no, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (_parse_date(spent_on), vendor.strip(), category, round(float(amount), 2),
                 currency.upper(), note, invoice_no.strip(),
                 datetime.now().isoformat(timespec="seconds")),
            )
            return json.dumps(_get(c, cur.lastrowid))

    @staticmethod
    def list_expenses(start_date: str = "", end_date: str = "", category: str = "",
                      vendor: str = "", status: str = "", limit: int = 50) -> str:
        """List expenses, newest first, with optional filters.

        Args:
            start_date: Inclusive lower bound YYYY-MM-DD.
            end_date: Inclusive upper bound YYYY-MM-DD.
            category: Exact category filter.
            vendor: Case-insensitive substring match on vendor.
            status: "paid" or "unpaid".
            limit: Max rows to return (1-500); 0 means the default of 50.

        Returns:
            JSON array of expense records.
        """
        sql, args = "SELECT * FROM expenses WHERE 1=1", []
        if start_date:
            sql += " AND spent_on >= ?"
            args.append(_parse_date(start_date))
        if end_date:
            sql += " AND spent_on <= ?"
            args.append(_parse_date(end_date))
        if category:
            sql += " AND category = ?"
            args.append(category.lower())
        if vendor:
            sql += " AND lower(vendor) LIKE ?"
            args.append(f"%{vendor.lower()}%")
        if status:
            sql += " AND status = ?"
            args.append(status.lower())
        sql += " ORDER BY spent_on DESC, id DESC LIMIT ?"
        args.append(max(1, min(int(limit or 50), 500)))
        with _conn() as c:
            return json.dumps([_row(r) for r in c.execute(sql, args).fetchall()])

    @staticmethod
    def mark_paid(expense_id: int) -> str:
        """Mark an invoice/expense as paid.

        Args:
            expense_id: The id returned by add_expense or list_expenses.

        Returns:
            JSON of the updated expense record.
        """
        with _conn() as c:
            if c.execute("UPDATE expenses SET status='paid' WHERE id=?", (expense_id,)).rowcount == 0:
                raise ValueError(f"No expense with id {expense_id}")
            return json.dumps(_get(c, expense_id))

    @staticmethod
    def delete_expense(expense_id: int) -> str:
        """Delete an expense permanently.

        Args:
            expense_id: The id of the expense to remove.

        Returns:
            JSON confirmation with the deleted id.
        """
        with _conn() as c:
            if c.execute("DELETE FROM expenses WHERE id=?", (expense_id,)).rowcount == 0:
                raise ValueError(f"No expense with id {expense_id}")
            return json.dumps({"deleted": expense_id})

    @staticmethod
    def monthly_summary(month: str = "") -> str:
        """Totals for one month, broken down by category and top vendors.

        Args:
            month: Month as YYYY-MM; defaults to the current month.

        Returns:
            JSON with total, unpaid_total, by_category and top_vendors.
        """
        month = month or date.today().strftime("%Y-%m")
        with _conn() as c:
            rows = c.execute(
                "SELECT category, vendor, amount, status FROM expenses WHERE substr(spent_on,1,7)=?",
                (month,),
            ).fetchall()
        by_cat: dict = {}
        by_vendor: dict = {}
        unpaid = 0.0
        for r in rows:
            by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount"]
            by_vendor[r["vendor"]] = by_vendor.get(r["vendor"], 0) + r["amount"]
            if r["status"] == "unpaid":
                unpaid += r["amount"]
        top = sorted(by_vendor.items(), key=lambda kv: kv[1], reverse=True)[:5]
        return json.dumps({
            "month": month,
            "count": len(rows),
            "total": round(sum(by_cat.values()), 2),
            "unpaid_total": round(unpaid, 2),
            "by_category": {k: round(v, 2) for k, v in sorted(by_cat.items())},
            "top_vendors": [{"vendor": v, "total": round(t, 2)} for v, t in top],
        })

    @staticmethod
    def flag_anomalies(z_threshold: float = 2.0) -> str:
        """Find suspicious expenses: duplicate invoice numbers from the same vendor,
        and amounts that are statistical outliers within their category.

        Args:
            z_threshold: Standard deviations above the category mean that count
                as an outlier; 0 means the default of 2.0.

        Returns:
            JSON array of {id, reason, detail} flags.
        """
        z_threshold = float(z_threshold) if z_threshold and float(z_threshold) > 0 else 2.0
        with _conn() as c:
            rows = [_row(r) for r in c.execute("SELECT * FROM expenses").fetchall()]
        flags = []

        seen: dict = {}
        for r in rows:
            if r["invoice_no"]:
                key = (r["vendor"].lower(), r["invoice_no"].lower())
                if key in seen:
                    flags.append({"id": r["id"], "reason": "duplicate_invoice",
                                  "detail": f"Invoice {r['invoice_no']} from {r['vendor']} "
                                            f"already recorded as id {seen[key]}"})
                else:
                    seen[key] = r["id"]

        by_cat: dict = {}
        for r in rows:
            by_cat.setdefault(r["category"], []).append(r)
        for cat, items in by_cat.items():
            if len(items) < 3:
                continue
            amounts = [i["amount"] for i in items]
            mean, stdev = statistics.mean(amounts), statistics.pstdev(amounts)
            if stdev == 0:
                continue
            for i in items:
                z = (i["amount"] - mean) / stdev
                if z >= z_threshold:
                    flags.append({"id": i["id"], "reason": "outlier_amount",
                                  "detail": f"{i['amount']} {i['currency']} at {i['vendor']} is "
                                            f"{z:.1f} std devs above the {cat} average of {mean:.2f}"})
        return json.dumps(flags)

    @staticmethod
    def list_categories() -> str:
        """List the allowed expense categories.

        Returns:
            JSON array of category names.
        """
        return json.dumps(list(CATEGORIES))
