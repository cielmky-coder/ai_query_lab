from __future__ import annotations

import csv
import random
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


SEED = 20261119
START_DATE = date(2025, 1, 1)
END_DATE = date(2025, 6, 30)
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def money(value: float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def random_datetime(rng: random.Random, start: datetime, end: datetime) -> datetime:
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randint(0, max(seconds, 0)))


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generate_users(rng: random.Random, count: int) -> list[dict]:
    rows = []
    for i in range(1, count + 1):
        register = random_datetime(
            rng,
            datetime.combine(START_DATE, datetime.min.time()),
            datetime.combine(END_DATE, datetime.max.time()),
        )
        rows.append({
            "user_id": f"U{i:06d}",
            "register_time": register.strftime("%Y-%m-%d %H:%M:%S"),
            "gender": rng.choices(["male", "female", "unknown"], [47, 47, 6])[0],
            "age": rng.randint(18, 60),
            "city_level": rng.choices(["first", "second", "third", "other"], [20, 35, 30, 15])[0],
            "channel": rng.choices(["organic", "app", "partner", "telemarketing"], [35, 30, 25, 10])[0],
            "risk_level": rng.choices(["A", "B", "C", "D"], [20, 40, 30, 10])[0],
        })
    return rows


def generate_credit_applications(rng: random.Random, users: list[dict], count: int) -> list[dict]:
    rows = []
    user_map = {row["user_id"]: row for row in users}
    user_ids = list(user_map)
    reject_reasons = ["risk_score_low", "income_not_verified", "duplicate_application", "资料不完整"]
    for i in range(1, count + 1):
        user_id = rng.choice(user_ids)
        register = datetime.strptime(user_map[user_id]["register_time"], "%Y-%m-%d %H:%M:%S")
        apply_time = random_datetime(rng, register, datetime.combine(END_DATE, datetime.max.time()))
        decision_time = apply_time + timedelta(hours=rng.randint(1, 72))
        status = rng.choices(["approved", "rejected", "pending"], [68, 27, 5])[0]
        apply_amount = rng.choice([3000, 5000, 8000, 10000, 15000, 20000, 30000, 50000])
        if status == "approved":
            approved_amount = max(1000, round(apply_amount * rng.uniform(0.5, 1.0), -2))
            reject_reason = ""
        elif status == "rejected":
            approved_amount = 0
            reject_reason = rng.choice(reject_reasons)
        else:
            approved_amount = 0
            reject_reason = ""
        rows.append({
            "credit_apply_id": f"C{i:07d}",
            "user_id": user_id,
            "apply_time": apply_time.strftime("%Y-%m-%d %H:%M:%S"),
            "apply_amount": money(apply_amount),
            "approved_amount": money(approved_amount),
            "credit_status": status,
            "risk_grade": user_map[user_id]["risk_level"],
            "reject_reason": reject_reason,
            "decision_time": decision_time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return rows


def generate_loan_applications(rng: random.Random, credit_rows: list[dict]) -> list[dict]:
    approved = [row for row in credit_rows if row["credit_status"] == "approved"]
    rows = []
    loan_id = 1
    for credit in approved:
        if rng.random() > 0.72:
            continue
        credit_time = datetime.strptime(credit["decision_time"], "%Y-%m-%d %H:%M:%S")
        apply_time = credit_time + timedelta(hours=rng.randint(1, 240))
        approved_amount = float(credit["approved_amount"])
        loan_amount = max(500, min(round(rng.uniform(0.25, 0.95) * approved_amount, -2), approved_amount))
        status = rng.choices(["disbursed", "approved", "rejected", "cancelled"], [78, 8, 10, 4])[0]
        if status == "disbursed":
            disbursement = apply_time + timedelta(hours=rng.randint(1, 48))
            disbursed_amount = loan_amount
            disbursement_text = disbursement.strftime("%Y-%m-%d %H:%M:%S")
        else:
            disbursed_amount = 0
            disbursement_text = ""
        rows.append({
            "loan_apply_id": f"L{loan_id:07d}",
            "user_id": credit["user_id"],
            "credit_apply_id": credit["credit_apply_id"],
            "apply_time": apply_time.strftime("%Y-%m-%d %H:%M:%S"),
            "loan_amount": money(loan_amount),
            "term_months": rng.choice([3, 6, 9, 12]),
            "annual_interest_rate": f"{rng.choice([0.12, 0.15, 0.18, 0.21, 0.24]):.2f}",
            "loan_status": status,
            "disbursement_time": disbursement_text,
            "disbursed_amount": money(disbursed_amount),
        })
        loan_id += 1
    return rows


def generate_repayment_plans(rng: random.Random, loan_rows: list[dict]) -> list[dict]:
    rows = []
    repayment_id = 1
    today = date(2025, 7, 15)
    for loan in loan_rows:
        if loan["loan_status"] != "disbursed":
            continue
        term = int(loan["term_months"])
        principal_total = float(loan["disbursed_amount"])
        monthly_principal = round(principal_total / term, 2)
        rate = float(loan["annual_interest_rate"])
        disbursement_date = datetime.strptime(loan["disbursement_time"], "%Y-%m-%d %H:%M:%S").date()
        for installment in range(1, term + 1):
            principal_due = monthly_principal if installment < term else round(principal_total - monthly_principal * (term - 1), 2)
            interest_due = round(principal_total * rate / 12, 2)
            due_date = disbursement_date + timedelta(days=30 * installment)
            if due_date < today:
                if rng.random() < 0.88:
                    overdue_days = rng.choices([0, 1, 2, 3], [75, 10, 10, 5])[0]
                    paid_date = due_date + timedelta(days=overdue_days)
                    paid_principal = principal_due
                    paid_interest = interest_due
                    status = "paid"
                else:
                    overdue_days = rng.randint(1, 60)
                    paid_date = ""
                    paid_principal = 0
                    paid_interest = 0
                    status = "overdue"
            else:
                overdue_days = 0
                paid_date = ""
                paid_principal = 0
                paid_interest = 0
                status = "unpaid"
            rows.append({
                "repayment_id": f"R{repayment_id:08d}",
                "loan_apply_id": loan["loan_apply_id"],
                "installment_no": installment,
                "due_date": due_date.isoformat(),
                "principal_due": money(principal_due),
                "interest_due": money(interest_due),
                "total_due": money(principal_due + interest_due),
                "paid_date": paid_date.isoformat() if isinstance(paid_date, date) else paid_date,
                "paid_principal": money(paid_principal),
                "paid_interest": money(paid_interest),
                "repayment_status": status,
                "overdue_days": overdue_days,
            })
            repayment_id += 1
    return rows


def duplicate_count(rows: list[dict], key: str) -> int:
    counts = Counter(row[key] for row in rows)
    return sum(value - 1 for value in counts.values() if value > 1)


def validate(users: list[dict], credits: list[dict], loans: list[dict], repayments: list[dict]) -> list[str]:
    errors = []
    user_ids = {row["user_id"] for row in users}
    loan_ids = {row["loan_apply_id"] for row in loans}
    approved_ids = {row["credit_apply_id"] for row in credits if row["credit_status"] == "approved"}
    for rows, key in [(users, "user_id"), (credits, "credit_apply_id"), (loans, "loan_apply_id"), (repayments, "repayment_id")]:
        duplicates = duplicate_count(rows, key)
        if duplicates:
            errors.append(f"{key} duplicate count: {duplicates}")
    if any(row["user_id"] not in user_ids for row in credits):
        errors.append("credit_application contains unknown user_id")
    if any(row["user_id"] not in user_ids or row["credit_apply_id"] not in approved_ids for row in loans):
        errors.append("loan_application contains invalid user or non-approved credit")
    if any(row["loan_apply_id"] not in loan_ids for row in repayments):
        errors.append("repayment_plan contains unknown loan_apply_id")
    for row in credits:
        if row["credit_status"] == "approved" and float(row["approved_amount"]) <= 0:
            errors.append(f"approved credit has zero amount: {row['credit_apply_id']}")
        if row["credit_status"] == "rejected" and float(row["approved_amount"]) != 0:
            errors.append(f"rejected credit has non-zero amount: {row['credit_apply_id']}")
    credit_map = {row["credit_apply_id"]: row for row in credits}
    for row in loans:
        if float(row["loan_amount"]) > float(credit_map[row["credit_apply_id"]]["approved_amount"]) + 0.01:
            errors.append(f"loan exceeds credit: {row['loan_apply_id']}")
        if row["loan_status"] == "disbursed" and float(row["disbursed_amount"]) <= 0:
            errors.append(f"disbursed loan has zero amount: {row['loan_apply_id']}")
    for row in repayments:
        expected = round(float(row["principal_due"]) + float(row["interest_due"]), 2)
        if abs(expected - float(row["total_due"])) > 0.01:
            errors.append(f"total_due mismatch: {row['repayment_id']}")
        if row["repayment_status"] == "paid" and not row["paid_date"]:
            errors.append(f"paid repayment has no paid_date: {row['repayment_id']}")
    return errors


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    users = generate_users(rng, 5000)
    credits = generate_credit_applications(rng, users, 8000)
    loans = generate_loan_applications(rng, credits)
    repayments = generate_repayment_plans(rng, loans)
    write_csv(DATA_DIR / "user.csv", list(users[0]), users)
    write_csv(DATA_DIR / "credit_application.csv", list(credits[0]), credits)
    write_csv(DATA_DIR / "loan_application.csv", list(loans[0]), loans)
    write_csv(DATA_DIR / "repayment_plan.csv", list(repayments[0]), repayments)
    errors = validate(users, credits, loans, repayments)
    print("Generated lending data")
    print(f"user: {len(users):,}")
    print(f"credit_application: {len(credits):,}")
    print(f"loan_application: {len(loans):,}")
    print(f"repayment_plan: {len(repayments):,}")
    if errors:
        print("VALIDATION FAILED")
        for error in errors[:20]:
            print(f"- {error}")
        raise SystemExit(1)
    print("Validation passed")
    print("Sample user:", users[0])
    print("Sample credit_application:", credits[0])
    print("Sample loan_application:", loans[0] if loans else "none")
    print("Sample repayment_plan:", repayments[0] if repayments else "none")


if __name__ == "__main__":
    main()
