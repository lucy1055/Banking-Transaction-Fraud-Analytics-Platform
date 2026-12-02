from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

try:
    from . import ml_service, models
except ImportError:
    import ml_service
    import models


class DuplicateEmailError(Exception):
    pass


class UserNotFoundError(Exception):
    pass


def get_user(db: Session, user_id: int) -> Optional[models.User]:
    return db.query(models.User).filter(models.User.user_id == user_id).first()


def get_users(db: Session, skip: int = 0, limit: int = 100):
    return (
        db.query(models.User)
        .order_by(models.User.user_id.asc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def get_account(db: Session, account_id: int) -> Optional[models.Account]:
    return db.query(models.Account).filter(models.Account.account_id == account_id).first()


def get_accounts(db: Session, user_id: Optional[int] = None, skip: int = 0, limit: int = 100):
    query = db.query(models.Account)
    if user_id is not None:
        query = query.filter(models.Account.user_id == user_id)
    return query.order_by(models.Account.account_id.asc()).offset(skip).limit(limit).all()


def get_transactions(db: Session, limit: int = 50):
    return (
        db.query(models.Transaction)
        .order_by(models.Transaction.transaction_id.desc())
        .limit(limit)
        .all()
    )


def get_fraud_logs(db: Session, limit: int = 50):
    rows = (
        db.query(models.FraudLog, models.Transaction)
        .join(models.Transaction, models.FraudLog.transaction_id == models.Transaction.transaction_id)
        .order_by(models.FraudLog.fraud_log_id.desc())
        .limit(limit)
        .all()
    )
    results = []
    for log, txn in rows:
        results.append(
            {
                "fraud_log_id": log.fraud_log_id,
                "transaction_id": log.transaction_id,
                "sender_account_id": txn.sender_account_id,
                "receiver_account_id": txn.receiver_account_id,
                "amount": float(txn.amount),
                "transaction_status": txn.transaction_status,
                "risk_score": log.risk_score,
                "is_fraudulent": log.is_fraudulent,
                "detected_at": log.detected_at,
            }
        )
    return results


def create_user(db: Session, full_name: str, email: str, phone_number: Optional[str]):
    normalized_email = email.strip().lower()
    existing = db.query(models.User).filter(models.User.email == normalized_email).first()
    if existing:
        raise DuplicateEmailError(f"A user with email '{normalized_email}' already exists.")

    db_user = models.User(
        full_name=full_name.strip(),
        email=normalized_email,
        phone_number=phone_number.strip() if phone_number else None,
    )
    db.add(db_user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateEmailError("A user with this email already exists.") from exc
    db.refresh(db_user)
    return db_user


def create_account(db: Session, user_id: int, account_type: str, initial_balance: Decimal):
    user = get_user(db, user_id)
    if not user:
        raise UserNotFoundError(f"User with ID {user_id} not found.")

    db_account = models.Account(
        user_id=user_id,
        account_type=account_type,
        balance=initial_balance,
    )
    db.add(db_account)
    db.commit()
    db.refresh(db_account)
    return db_account


def update_account_status(db: Session, account_id: int, is_active: bool) -> Optional[models.Account]:
    account = get_account(db, account_id)
    if not account:
        return None
    account.is_active = is_active
    db.commit()
    db.refresh(account)
    return account


def perform_transfer(
    db: Session,
    sender_id: int,
    receiver_id: int,
    amount: Decimal,
    is_foreign: int = 0,
):
    """
    ACID-compliant fund transfer with deterministic row-level locking
    to prevent race conditions and deadlocks, plus real-time ML fraud scoring.
    """
    if amount <= Decimal("0"):
        return {"status": "FAILED", "code": 400, "message": "Transfer amount must be greater than zero."}

    if sender_id == receiver_id:
        return {"status": "FAILED", "code": 400, "message": "Sender and receiver accounts must be different."}

    try:
        # Lock rows in ascending account_id order to prevent AB-BA deadlocks
        locked_accounts = (
            db.query(models.Account)
            .filter(models.Account.account_id.in_([sender_id, receiver_id]))
            .order_by(models.Account.account_id.asc())
            .with_for_update()
            .all()
        )
        accounts_by_id = {acc.account_id: acc for acc in locked_accounts}
        sender = accounts_by_id.get(sender_id)
        receiver = accounts_by_id.get(receiver_id)

        if not sender or not receiver:
            db.rollback()
            return {"status": "FAILED", "code": 404, "message": "Sender or Receiver account not found."}

        if not sender.is_active or not receiver.is_active:
            db.rollback()
            return {"status": "FAILED", "code": 400, "message": "One or both accounts are inactive."}

        if sender.balance < amount:
            db.rollback()
            return {"status": "FAILED", "code": 400, "message": "Insufficient balance."}

        # Compute transaction velocity (transfers by sender in the last hour)
        one_hour_ago = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        recent_velocity = (
            db.query(models.Transaction)
            .filter(
                models.Transaction.sender_account_id == sender_id,
                models.Transaction.timestamp >= one_hour_ago,
            )
            .count()
        )
        tx_hour = datetime.now(timezone.utc).hour
        risk_score, is_fraudulent = ml_service.evaluate_fraud(
            amount=float(amount),
            transaction_hour=tx_hour,
            is_foreign=is_foreign,
            velocity=recent_velocity + 1,
        )
        tx_status = "FLAGGED" if is_fraudulent else "SUCCESS"

        # Perform debit and credit
        sender.balance = Decimal(sender.balance) - amount
        receiver.balance = Decimal(receiver.balance) + amount

        # Record transaction
        db_transaction = models.Transaction(
            sender_account_id=sender_id,
            receiver_account_id=receiver_id,
            amount=amount,
            transaction_status=tx_status,
        )
        db.add(db_transaction)
        db.flush()

        # Record fraud evaluation atomically in the same transaction
        db_fraud_log = models.FraudLog(
            transaction_id=db_transaction.transaction_id,
            risk_score=risk_score,
            is_fraudulent=is_fraudulent,
        )
        db.add(db_fraud_log)
        db.commit()
        db.refresh(db_transaction)

        message = (
            "Transfer completed, but flagged for high fraud risk."
            if is_fraudulent
            else "Transfer completed successfully."
        )
        return {
            "status": tx_status,
            "transaction_id": db_transaction.transaction_id,
            "risk_score": risk_score,
            "is_fraudulent": is_fraudulent,
            "message": message,
        }
    except Exception as e:
        db.rollback()
        return {"status": "ERROR", "code": 500, "message": str(e)}


def get_user_churn_prediction(db: Session, user_id: int, support_tickets: int = 0) -> dict:
    user = get_user(db, user_id)
    if not user:
        raise UserNotFoundError(f"User with ID {user_id} not found.")

    accounts = get_accounts(db, user_id=user_id, limit=1000)
    account_ids = [acc.account_id for acc in accounts]
    avg_balance = (
        sum(float(acc.balance) for acc in accounts) / len(accounts) if accounts else 0.0
    )

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    if user.created_at:
        created = user.created_at.replace(tzinfo=None) if user.created_at.tzinfo else user.created_at
        age_days = max((now_naive - created).days, 0)
        account_age_months = max(age_days // 30, 1)
    else:
        account_age_months = 1

    thirty_days_ago = now_naive - timedelta(days=30)
    if account_ids:
        monthly_transactions = (
            db.query(models.Transaction)
            .filter(
                (models.Transaction.sender_account_id.in_(account_ids))
                | (models.Transaction.receiver_account_id.in_(account_ids)),
                models.Transaction.timestamp >= thirty_days_ago,
            )
            .count()
        )
    else:
        monthly_transactions = 0

    prediction = ml_service.predict_churn(
        account_age_months=account_age_months,
        monthly_transactions=monthly_transactions,
        avg_balance=avg_balance,
        support_tickets=support_tickets,
    )
    return {
        "user_id": user.user_id,
        "full_name": user.full_name,
        "features": {
            "account_age_months": account_age_months,
            "monthly_transactions": monthly_transactions,
            "avg_balance": round(avg_balance, 2),
            "support_tickets": support_tickets,
        },
        **prediction,
    }
