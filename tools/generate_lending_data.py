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


ACTION_CHANNELS = ["app", "h5", "mini_program", "partner_api"]
PRODUCT_TYPES = ["cash_loan", "installment", "credit_line"]
REGIONS = ["east_china", "north_china", "south_china", "west_china"]


def generate_users(rng: random.Random, count: int) -> list[dict]:
    rows = []
    for i in range(1, count + 1):
        register = random_datetime(
            rng,
            datetime.combine(START_DATE, datetime.min.time()),
            datetime.combine(END_DATE, datetime.max.time()),
        )
        prefix = rng.choice(["138", "139", "150", "158", "186", "189"])
        suffix = f"{rng.randint(0, 9999):04d}"
        rows.append({
            "user_id": f"U{i:06d}",
            "register_time": register.strftime("%Y-%m-%d %H:%M:%S"),
            "gender": rng.choices(["male", "female", "unknown"], [47, 47, 6])[0],
            "age": rng.randint(18, 60),
            "city_level": rng.choices(["first", "second", "third", "other"], [20, 35, 30, 15])[0],
            "region": rng.choices(REGIONS, [36, 24, 25, 15])[0],
            "channel": rng.choices(["organic", "app", "partner", "telemarketing"], [35, 30, 25, 10])[0],
            "risk_level": rng.choices(["A", "B", "C", "D"], [20, 40, 30, 10])[0],
            "phone_masked": f"{prefix}****{suffix}",
        })
    return rows


def pick_action_channel(rng: random.Random, reg_channel: str) -> str:
    """授信动作渠道与用户注册渠道存在明显跨渠道迁徙，用于验证同名不同义陷阱。"""
    if reg_channel == "app":
        return rng.choices(ACTION_CHANNELS, [55, 20, 20, 5])[0]
    if reg_channel == "partner":
        return rng.choices(ACTION_CHANNELS, [25, 20, 20, 35])[0]
    if reg_channel == "organic":
        return rng.choices(ACTION_CHANNELS, [40, 25, 30, 5])[0]
    return rng.choices(ACTION_CHANNELS, [30, 35, 25, 10])[0]


def generate_credit_applications(rng: random.Random, users: list[dict], count: int) -> list[dict]:
    rows = []
    user_map = {row["user_id"]: row for row in users}
    user_ids = list(user_map)
    reject_reasons = ["risk_score_low", "income_not_verified", "duplicate_application", "incomplete_profile"]
    for i in range(1, count + 1):
        user_id = rng.choice(user_ids)
        user_row = user_map[user_id]
        register = datetime.strptime(user_row["register_time"], "%Y-%m-%d %H:%M:%S")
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
            "channel": pick_action_channel(rng, user_row["channel"]),
            "product_type": rng.choices(PRODUCT_TYPES, [50, 30, 20])[0],
            "apply_time": apply_time.strftime("%Y-%m-%d %H:%M:%S"),
            "apply_amount": money(apply_amount),
            "approved_amount": money(approved_amount),
            "credit_status": status,
            "risk_grade": user_row["risk_level"],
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
        # 约 25% 的已获批授信发生多次支用（1:N），用于真实复现跨表 JOIN 扇出（Fan-out）场景
        draw_count = rng.choices([1, 2, 3], [75, 20, 5])[0]
        credit_time = datetime.strptime(credit["decision_time"], "%Y-%m-%d %H:%M:%S")
        approved_amount = float(credit["approved_amount"])
        remaining_limit = approved_amount
        for draw_idx in range(draw_count):
            if remaining_limit < 500:
                break
            apply_time = credit_time + timedelta(hours=rng.randint(1 + draw_idx * 48, 240 + draw_idx * 120))
            if draw_idx == 0 and draw_count == 1:
                loan_amount = max(500, min(round(rng.uniform(0.25, 0.95) * remaining_limit, -2), remaining_limit))
            else:
                loan_amount = max(500, min(round(rng.uniform(0.2, 0.55) * remaining_limit, -2), remaining_limit))
            remaining_limit = max(0.0, remaining_limit - loan_amount)
            status = rng.choices(["disbursed", "approved", "rejected", "cancelled"], [78, 8, 10, 4])[0]
            # 约 70% 沿用授信动作渠道，30% 跨渠道支用
            if rng.random() < 0.70:
                loan_channel = credit["channel"]
            else:
                loan_channel = rng.choice([c for c in ACTION_CHANNELS if c != credit["channel"]])
            if status == "disbursed":
                disbursement = apply_time + timedelta(hours=rng.randint(1, 48))
                disbursed_amount = loan_amount
                service_fee = round(disbursed_amount * rng.choice([0.01, 0.015, 0.02]), 2)
                disbursement_text = disbursement.strftime("%Y-%m-%d %H:%M:%S")
            else:
                disbursed_amount = 0
                service_fee = 0
                disbursement_text = ""
            rows.append({
                "loan_apply_id": f"L{loan_id:07d}",
                "user_id": credit["user_id"],
                "credit_apply_id": credit["credit_apply_id"],
                "channel": loan_channel,
                "product_type": credit["product_type"],
                "apply_time": apply_time.strftime("%Y-%m-%d %H:%M:%S"),
                "loan_amount": money(loan_amount),
                "term_months": rng.choice([3, 6, 9, 12]),
                "annual_interest_rate": f"{rng.choice([0.12, 0.15, 0.18, 0.21, 0.24]):.2f}",
                "loan_status": status,
                "disbursement_time": disbursement_text,
                "disbursed_amount": money(disbursed_amount),
                "service_fee": money(service_fee),
            })
            loan_id += 1
    return rows


def generate_repayment_plans(rng: random.Random, loan_rows: list[dict]) -> list[dict]:
    rows = []
    repayment_id = 1
    as_of_date = date(2025, 7, 15)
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
            if due_date < as_of_date:
                days_past_due = (as_of_date - due_date).days
                if rng.random() < 0.88:
                    # 历史已还清：允许 0~3 天延迟还款，但实还日期严格 <= 观测日 as_of_date（防止穿越未来）
                    max_delay = min(3, days_past_due)
                    delay_candidates = list(range(0, max_delay + 1))
                    delay_weights = [75, 10, 10, 5][: len(delay_candidates)]
                    overdue_days = rng.choices(delay_candidates, delay_weights)[0]
                    paid_date = due_date + timedelta(days=overdue_days)
                    paid_principal = principal_due
                    paid_interest = interest_due
                    status = "paid"
                else:
                    # 截至观测日仍逾期未还：overdue_days 严格等于 (as_of_date - due_date).days
                    overdue_days = days_past_due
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
    as_of_date = date(2025, 7, 15)
    for row in repayments:
        expected = round(float(row["principal_due"]) + float(row["interest_due"]), 2)
        if abs(expected - float(row["total_due"])) > 0.01:
            errors.append(f"total_due mismatch: {row['repayment_id']}")
        due_dt = date.fromisoformat(row["due_date"])
        if row["repayment_status"] == "paid":
            if not row["paid_date"]:
                errors.append(f"paid repayment has no paid_date: {row['repayment_id']}")
            else:
                paid_dt = date.fromisoformat(row["paid_date"])
                if paid_dt > as_of_date:
                    errors.append(f"paid_date exceeds as_of_date: {row['repayment_id']}")
                if int(row["overdue_days"]) != max(0, (paid_dt - due_dt).days):
                    errors.append(f"paid overdue_days mismatch: {row['repayment_id']}")
        elif row["repayment_status"] == "overdue":
            if int(row["overdue_days"]) != (as_of_date - due_dt).days or int(row["overdue_days"]) <= 0:
                errors.append(f"overdue_days snapshot mismatch: {row['repayment_id']}")
        elif row["repayment_status"] == "unpaid" and due_dt < as_of_date:
            errors.append(f"past due repayment marked unpaid: {row['repayment_id']}")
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
