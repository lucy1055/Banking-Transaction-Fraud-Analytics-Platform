from pathlib import Path
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report
import joblib

MODEL_PATH = Path(__file__).resolve().parent / "fraud_model.pkl"


def train_fraud_model(output_path: Path = MODEL_PATH) -> Path:
    print("Generating synthetic transaction dataset for fraud detection...")

    # 1. Generate Synthetic Dataset
    rng = np.random.default_rng(42)
    n_samples = 5000

    amounts = np.concatenate([
        rng.exponential(scale=200, size=int(n_samples * 0.8)),
        rng.uniform(800, 5000, size=n_samples - int(n_samples * 0.8)),
    ])
    rng.shuffle(amounts)
    transaction_hours = rng.integers(0, 24, size=n_samples)
    is_foreign = rng.choice([0, 1], size=n_samples, p=[0.85, 0.15])
    velocity = rng.poisson(lam=3, size=n_samples)

    # Rule for fraud generation
    fraud_labels = []
    for i in range(n_samples):
        risk = 0.05
        if amounts[i] > 1000:
            risk += 0.4
        if is_foreign[i] == 1:
            risk += 0.3
        if velocity[i] > 5:
            risk += 0.2

        is_f = 1 if rng.random() < min(risk, 1.0) else 0
        fraud_labels.append(is_f)

    df = pd.DataFrame({
        "amount": amounts,
        "transaction_hour": transaction_hours,
        "is_foreign": is_foreign,
        "velocity": velocity,
        "is_fraud": fraud_labels,
    })

    # 2. Train-Test Split
    X = df[["amount", "transaction_hour", "is_foreign", "velocity"]]
    y = df["is_fraud"]

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    # 3. Model Training
    print("Training Random Forest Classifier for Fraud Detection...")
    model = RandomForestClassifier(n_estimators=100, class_weight="balanced", random_state=42)
    model.fit(X_train, y_train)

    # 4. Evaluation
    predictions = model.predict(X_test)
    print(classification_report(y_test, predictions, zero_division=0))

    # 5. Save the Model
    output_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, output_path)
    print(f"Fraud detection model successfully saved as '{output_path}'!")
    return output_path


if __name__ == "__main__":
    train_fraud_model()
