from contextlib import asynccontextmanager
from decimal import Decimal
import re
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

try:
    from . import crud, database, ml_service, models
except ImportError:
    import crud
    import database
    import ml_service
    import models


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Create database tables at app startup instead of module import time
    try:
        models.Base.metadata.create_all(bind=database.engine)
    except OperationalError as exc:
        safe_url = database.engine.url.render_as_string(hide_password=True)
        print(
            f"[DB Startup Error] Failed connecting to '{safe_url}' "
            f"(configured via {database.DATABASE_URL_SOURCE}). "
            "If a stale DATABASE_URL env var is set, clear or update it."
        )
        raise exc
    yield
    database.engine.dispose()


app = FastAPI(
    title="Banking Transaction & Fraud Analytics API",
    description="High-concurrency banking engine with ACID compliance and fraud analytics.",
    version="1.0.0",
    lifespan=lifespan,
)


# Pydantic Schemas for Request Validation
class UserCreate(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=100)
    email: str = Field(..., min_length=3, max_length=100)
    phone_number: Optional[str] = Field(default=None, max_length=15)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Full name cannot be blank.")
        return stripped

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        stripped = value.strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", stripped):
            raise ValueError("Invalid email address format.")
        return stripped


class AccountCreate(BaseModel):
    user_id: int = Field(..., gt=0)
    account_type: Literal["Savings", "Current"]
    initial_balance: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class AccountStatusUpdate(BaseModel):
    is_active: bool


class TransferRequest(BaseModel):
    sender_id: int = Field(..., gt=0)
    receiver_id: int = Field(..., gt=0)
    amount: Decimal = Field(..., gt=Decimal("0.00"))
    is_foreign: int = Field(default=0, ge=0, le=1)

    @model_validator(mode="after")
    def check_distinct_accounts(self):
        if self.sender_id == self.receiver_id:
            raise ValueError("Sender and receiver account IDs must be different.")
        return self


class ChurnPredictRequest(BaseModel):
    account_age_months: int = Field(..., ge=1)
    monthly_transactions: int = Field(..., ge=0)
    avg_balance: float = Field(..., ge=0.0)
    support_tickets: int = Field(default=0, ge=0)


@app.get("/")
def read_root():
    return {
        "message": "Welcome to the Banking Transaction & Fraud Analytics Platform API!",
        "models": ml_service.models_status(),
    }


@app.get("/health")
def health_check(db: Session = Depends(database.get_db)):
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return {"status": "healthy", "database": db_ok, "models": ml_service.models_status()}


@app.post("/users/")
def create_user(user: UserCreate, db: Session = Depends(database.get_db)):
    try:
        return crud.create_user(
            db=db,
            full_name=user.full_name,
            email=user.email,
            phone_number=user.phone_number,
        )
    except crud.DuplicateEmailError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/users/")
def list_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(database.get_db),
):
    return crud.get_users(db=db, skip=skip, limit=limit)


@app.get("/users/{user_id}")
def get_user_details(user_id: int, db: Session = Depends(database.get_db)):
    user = crud.get_user(db=db, user_id=user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@app.post("/accounts/")
def create_account(account: AccountCreate, db: Session = Depends(database.get_db)):
    try:
        return crud.create_account(
            db=db,
            user_id=account.user_id,
            account_type=account.account_type,
            initial_balance=account.initial_balance,
        )
    except crud.UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/accounts/")
def list_accounts(
    user_id: Optional[int] = Query(default=None, gt=0),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(database.get_db),
):
    return crud.get_accounts(db=db, user_id=user_id, skip=skip, limit=limit)


@app.get("/accounts/{account_id}")
def get_account_details(account_id: int, db: Session = Depends(database.get_db)):
    account = crud.get_account(db=db, account_id=account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found.")
    return account


@app.patch("/accounts/{account_id}/status")
def set_account_status(
    account_id: int,
    payload: AccountStatusUpdate,
    db: Session = Depends(database.get_db),
):
    account = crud.update_account_status(db=db, account_id=account_id, is_active=payload.is_active)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found.")
    return account


@app.post("/transfer/")
def transfer_funds(transfer: TransferRequest, db: Session = Depends(database.get_db)):
    result = crud.perform_transfer(
        db=db,
        sender_id=transfer.sender_id,
        receiver_id=transfer.receiver_id,
        amount=transfer.amount,
        is_foreign=transfer.is_foreign,
    )
    if result["status"] not in ("SUCCESS", "FLAGGED"):
        raise HTTPException(status_code=result.get("code", 400), detail=result["message"])
    return result


@app.get("/transactions/")
def list_transactions(
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(database.get_db),
):
    return crud.get_transactions(db=db, limit=limit)


@app.get("/fraud-logs/")
def list_fraud_logs(
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(database.get_db),
):
    return crud.get_fraud_logs(db=db, limit=limit)


@app.get("/analytics/summary")
def analytics_summary(db: Session = Depends(database.get_db)):
    total_users = db.query(func.count(models.User.user_id)).scalar() or 0
    total_accounts = db.query(func.count(models.Account.account_id)).scalar() or 0
    total_balance = db.query(func.coalesce(func.sum(models.Account.balance), 0)).scalar() or 0
    total_transactions = db.query(func.count(models.Transaction.transaction_id)).scalar() or 0
    flagged_transactions = (
        db.query(func.count(models.FraudLog.fraud_log_id))
        .filter(models.FraudLog.is_fraudulent.is_(True))
        .scalar()
        or 0
    )
    avg_risk_score = db.query(func.coalesce(func.avg(models.FraudLog.risk_score), 0.0)).scalar() or 0.0

    return {
        "total_users": int(total_users),
        "total_accounts": int(total_accounts),
        "total_balance": float(total_balance),
        "total_transactions": int(total_transactions),
        "flagged_transactions": int(flagged_transactions),
        "avg_risk_score": round(float(avg_risk_score), 4),
        "models": ml_service.models_status(),
    }


@app.get("/analytics/churn/{user_id}")
def predict_user_churn(
    user_id: int,
    support_tickets: int = Query(0, ge=0),
    db: Session = Depends(database.get_db),
):
    try:
        return crud.get_user_churn_prediction(
            db=db, user_id=user_id, support_tickets=support_tickets
        )
    except crud.UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/analytics/churn")
def predict_churn_custom(payload: ChurnPredictRequest):
    return ml_service.predict_churn(
        account_age_months=payload.account_age_months,
        monthly_transactions=payload.monthly_transactions,
        avg_balance=payload.avg_balance,
        support_tickets=payload.support_tickets,
    )
