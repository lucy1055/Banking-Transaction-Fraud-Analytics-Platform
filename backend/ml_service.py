from functools import lru_cache
from pathlib import Path
from typing import Optional, Tuple
import joblib
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
ML_DIR = REPO_ROOT / "ML_pipeline"


def _find_model_path(filename: str) -> Optional[Path]:
    for directory in (ML_DIR, REPO_ROOT):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


@lru_cache(maxsize=2)
def _load_model(filename: str):
    model_path = _find_model_path(filename)
    if model_path is None:
        return None
    return joblib.load(model_path)


def models_status() -> dict:
    return {
        "fraud_model_loaded": _load_model("fraud_model.pkl") is not None,
        "churn_model_loaded": _load_model("churn_model.pkl") is not None,
    }


def evaluate_fraud(
    amount: float,
    transaction_hour: int,
    is_foreign: int = 0,
    velocity: int = 1,
) -> Tuple[float, bool]:
    """
    Evaluate transaction fraud risk using the serialized RandomForest model,
    falling back to a deterministic rule if the model file is unavailable.
    """
    model = _load_model("fraud_model.pkl")
    if model is not None:
        features = pd.DataFrame(
            [
                {
                    "amount": float(amount),
                    "transaction_hour": int(transaction_hour),
                    "is_foreign": int(is_foreign),
                    "velocity": int(velocity),
                }
            ]
        )
        risk_score = float(model.predict_proba(features)[0][1])
        is_fraudulent = risk_score >= 0.5
        return round(risk_score, 4), bool(is_fraudulent)

    # Heuristic fallback when model artifact is missing
    risk = 0.05
    if amount > 1000:
        risk += 0.4
    if is_foreign == 1:
        risk += 0.3
    if velocity > 5:
        risk += 0.2
    risk = min(risk, 0.99)
    return round(risk, 4), risk >= 0.5


def predict_churn(
    account_age_months: int,
    monthly_transactions: int,
    avg_balance: float,
    support_tickets: int = 0,
) -> dict:
    """
    Predict customer churn probability using the serialized GradientBoosting model,
    falling back to a deterministic rule if the model file is unavailable.
    """
    model = _load_model("churn_model.pkl")
    if model is not None:
        features = pd.DataFrame(
            [
                {
                    "account_age_months": int(account_age_months),
                    "monthly_transactions": int(monthly_transactions),
                    "avg_balance": float(avg_balance),
                    "support_tickets": int(support_tickets),
                }
            ]
        )
        prob = float(model.predict_proba(features)[0][1])
    else:
        prob = 0.1
        if support_tickets > 3:
            prob += 0.4
        if monthly_transactions < 4:
            prob += 0.3
        if avg_balance < 500:
            prob += 0.2
        prob = min(prob, 0.99)

    prob = round(prob, 4)
    if prob >= 0.65:
        risk_level = "High"
    elif prob >= 0.35:
        risk_level = "Medium"
    else:
        risk_level = "Low"

    return {
        "churn_probability": prob,
        "will_churn": prob >= 0.5,
        "risk_level": risk_level,
    }
