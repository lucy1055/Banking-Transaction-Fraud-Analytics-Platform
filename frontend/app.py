import os
import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Banking & Fraud Analytics Dashboard",
    page_icon="🏦",
    layout="wide",
)

# API Base URL (FastAPI backend)
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
REQUEST_TIMEOUT = 5


def _extract_error(res: requests.Response) -> str:
    try:
        payload = res.json()
        if isinstance(payload, dict) and "detail" in payload:
            return str(payload["detail"])
        return str(payload)
    except ValueError:
        return res.text or f"HTTP {res.status_code}"


def api_get(path: str, params: dict | None = None):
    try:
        res = requests.get(f"{API_URL}{path}", params=params, timeout=REQUEST_TIMEOUT)
        return res, None
    except requests.exceptions.RequestException as exc:
        return None, f"Could not reach API at {API_URL}: {exc}"


def api_post(path: str, json_data: dict):
    try:
        res = requests.post(f"{API_URL}{path}", json=json_data, timeout=REQUEST_TIMEOUT)
        return res, None
    except requests.exceptions.RequestException as exc:
        return None, f"Could not reach API at {API_URL}: {exc}"


def _inject_dashboard_bg_logo() -> None:
    """Render a subtle 🏦 background watermark only on the Dashboard Home view."""
    svg_logo = (
        "<svg xmlns='http://www.w3.org/2000/svg' width='240' height='240' viewBox='0 0 240 240'>"
        "<text x='50%' y='54%' dominant-baseline='middle' text-anchor='middle' "
        "font-size='130' opacity='0.06'>🏦</text></svg>"
    )
    encoded_svg = svg_logo.replace("#", "%23").replace("<", "%3C").replace(">", "%3E")
    st.markdown(
        f"""
        <style>
        [data-testid="stAppViewContainer"] > .main {{
            background-image: url("data:image/svg+xml,{encoded_svg}");
            background-repeat: repeat;
            background-size: 240px 240px;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


st.title("🏦 Banking Transaction & Fraud Analytics Platform")
st.markdown("Monitor real-time ACID fund transfers, evaluate fraud risks, and analyze customer behavior.")

# Sidebar Navigation
st.sidebar.header("Navigation Menu")
choice = st.sidebar.selectbox(
    "Choose Action",
    ["Dashboard Home", "Create User & Account", "Make Transfer", "Fraud & Churn Analytics"],
)

if choice == "Dashboard Home":
    _inject_dashboard_bg_logo()
    st.subheader("📊 System Overview")
    st.write(
        "Welcome to the platform dashboard. Use the sidebar to navigate through user creation, "
        "secure fund transfers, and ML analytics."
    )

    summary_res, err = api_get("/analytics/summary")
    if err:
        st.warning(err)
        col1, col2, col3 = st.columns(3)
        col1.metric(label="System Status", value="Backend Offline 🔴")
        col2.metric(label="ACID Compliance", value="Row Locks Ready")
        col3.metric(label="ML Models", value="Check Backend")
    elif summary_res.status_code == 200:
        summary = summary_res.json()
        models_info = summary.get("models", {})
        models_ready = models_info.get("fraud_model_loaded") and models_info.get("churn_model_loaded")

        col1, col2, col3 = st.columns(3)
        col1.metric(label="System Status", value="Online 🟢")
        col2.metric(label="ACID Compliance", value="Active (Row Locks)")
        col3.metric(label="ML Models", value="Loaded & Ready" if models_ready else "Fallback Mode")

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total Users", summary.get("total_users", 0))
        m2.metric("Total Accounts", summary.get("total_accounts", 0))
        m3.metric("Total Transactions", summary.get("total_transactions", 0))
        m4.metric("Flagged Transactions", summary.get("flagged_transactions", 0))
    else:
        st.error(f"Failed to load summary: {_extract_error(summary_res)}")

elif choice == "Create User & Account":
    st.subheader("👤 Register User & Open Bank Account")

    with st.form("user_form"):
        st.markdown("### Step 1: User Details")
        full_name = st.text_input("Full Name")
        email = st.text_input("Email Address")
        phone = st.text_input("Phone Number")

        submitted_user = st.form_submit_button("Create User")
        if submitted_user:
            if not full_name.strip() or not email.strip():
                st.warning("Please enter both Full Name and Email Address.")
            else:
                res, err = api_post(
                    "/users/",
                    {
                        "full_name": full_name.strip(),
                        "email": email.strip(),
                        "phone_number": phone.strip() or None,
                    },
                )
                if err:
                    st.error(err)
                elif res.status_code == 200:
                    user_data = res.json()
                    st.success(f"User created successfully! User ID: {user_data['user_id']}")
                else:
                    st.error(f"Error: {_extract_error(res)}")

    with st.form("account_form"):
        st.markdown("### Step 2: Bank Account Details")
        user_id = st.number_input("User ID", min_value=1, step=1)
        account_type = st.selectbox("Account Type", ["Savings", "Current"])
        initial_balance = st.number_input("Initial Deposit Amount (₹)", min_value=0.0, value=1000.0)

        submitted_acc = st.form_submit_button("Open Account")
        if submitted_acc:
            res, err = api_post(
                "/accounts/",
                {
                    "user_id": int(user_id),
                    "account_type": account_type,
                    "initial_balance": initial_balance,
                },
            )
            if err:
                st.error(err)
            elif res.status_code == 200:
                acc_data = res.json()
                st.success(f"Account opened successfully! Account ID: {acc_data['account_id']}")
            else:
                st.error(f"Error: {_extract_error(res)}")

    st.divider()
    col_u, col_a = st.columns(2)
    with col_u:
        st.markdown("#### Registered Users")
        users_res, u_err = api_get("/users/")
        if u_err:
            st.caption(u_err)
        elif users_res.status_code == 200 and users_res.json():
            st.dataframe(pd.DataFrame(users_res.json()), hide_index=True)
        else:
            st.caption("No users registered yet.")

    with col_a:
        st.markdown("#### Open Bank Accounts")
        accs_res, a_err = api_get("/accounts/")
        if a_err:
            st.caption(a_err)
        elif accs_res.status_code == 200 and accs_res.json():
            st.dataframe(pd.DataFrame(accs_res.json()), hide_index=True)
        else:
            st.caption("No accounts opened yet.")

elif choice == "Make Transfer":
    st.subheader("💸 Secure Fund Transfer (ACID Compliant)")

    with st.form("transfer_form"):
        sender_id = st.number_input("Sender Account ID", min_value=1, step=1)
        receiver_id = st.number_input("Receiver Account ID", min_value=1, step=1)
        amount = st.number_input("Transfer Amount (₹)", min_value=0.01, value=500.0, step=10.0)
        is_foreign = st.checkbox("Foreign / Cross-Border Transaction")

        submitted_transfer = st.form_submit_button("Execute Transfer")
        if submitted_transfer:
            if sender_id == receiver_id:
                st.warning("Sender and receiver account IDs must be different.")
            else:
                res, err = api_post(
                    "/transfer/",
                    {
                        "sender_id": int(sender_id),
                        "receiver_id": int(receiver_id),
                        "amount": amount,
                        "is_foreign": 1 if is_foreign else 0,
                    },
                )
                if err:
                    st.error(err)
                elif res.status_code == 200:
                    data = res.json()
                    tx_id = data.get("transaction_id")
                    risk_score = data.get("risk_score", 0.0)
                    if data.get("is_fraudulent"):
                        st.warning(
                            f"Transaction #{tx_id} completed and FLAGGED for fraud review "
                            f"(Risk Score: {risk_score:.2f})."
                        )
                    else:
                        st.success(
                            f"Transaction Successful! Transaction ID: {tx_id} "
                            f"(Risk Score: {risk_score:.2f})"
                        )
                else:
                    st.error(f"Transfer Failed: {_extract_error(res)}")

    st.divider()
    st.markdown("#### Current Account Balances")
    accs_res, a_err = api_get("/accounts/")
    if a_err:
        st.caption(a_err)
    elif accs_res.status_code == 200 and accs_res.json():
        st.dataframe(pd.DataFrame(accs_res.json()), hide_index=True)
    else:
        st.caption("No accounts available.")

elif choice == "Fraud & Churn Analytics":
    st.subheader("🛡️ Machine Learning Fraud & Churn Insights")
    st.info(
        "Real-time fraud scoring based on transaction amount, hour, cross-border flag, and velocity, "
        "plus Gradient Boosting customer churn predictions."
    )

    logs_res, err = api_get("/fraud-logs/", params={"limit": 50})
    if err:
        st.error(err)
    elif logs_res.status_code == 200:
        logs = logs_res.json()
        if logs:
            df = pd.DataFrame(logs)
            df["Status"] = df["is_fraudulent"].map({True: "Fraud Alert", False: "Safe"})
            chart_df = df.set_index("transaction_id")[["risk_score"]].rename(
                columns={"risk_score": "Transaction Risk Score"}
            )
            st.bar_chart(chart_df)
            st.dataframe(
                df[
                    [
                        "transaction_id",
                        "sender_account_id",
                        "receiver_account_id",
                        "amount",
                        "risk_score",
                        "Status",
                        "transaction_status",
                    ]
                ],
                hide_index=True,
            )
        else:
            st.info("No transactions evaluated yet. Execute a transfer to see live fraud scoring.")
    else:
        st.error(f"Failed to fetch fraud logs: {_extract_error(logs_res)}")

    st.divider()
    st.subheader("📉 Customer Churn Risk Predictor")
    with st.form("churn_form"):
        c_user_id = st.number_input("User ID", min_value=1, step=1)
        support_tickets = st.number_input("Recent Support Tickets", min_value=0, step=1, value=0)
        check_churn = st.form_submit_button("Predict Customer Churn")
        if check_churn:
            churn_res, c_err = api_get(
                f"/analytics/churn/{int(c_user_id)}",
                params={"support_tickets": int(support_tickets)},
            )
            if c_err:
                st.error(c_err)
            elif churn_res.status_code == 200:
                pred = churn_res.json()
                c1, c2, c3 = st.columns(3)
                c1.metric("Customer", pred.get("full_name", f"User {c_user_id}"))
                c2.metric("Churn Probability", f"{pred['churn_probability'] * 100:.1f}%")
                c3.metric("Risk Level", pred["risk_level"])
                st.json(pred["features"])
            else:
                st.error(f"Prediction Failed: {_extract_error(churn_res)}")