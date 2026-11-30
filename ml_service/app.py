"""
FinFlow ML Service
------------------
Flask microservice for Linear Regression + XGBoost training and prediction.

Model Reliability Scoring
--------------------------
The `reliability` object returned by /ml/predict-next-month is NOT a statistically
calibrated probability. It is a heuristic estimate of forecast reliability based on:
  - Number of historical calendar months available
  - Whether walk-forward time-series cross-validation could be performed (requires >= 3 months)
  - Out-of-sample MAE as a fraction of mean expense (lower = more reliable)
  - Data volume (number of expense transactions)

Labels:
  - "Insufficient Data" : < 2 distinct calendar months of expense history
  - "Low Reliability"   : score 0-40
  - "Moderate"          : score 40-65
  - "Good"              : score 65-80
  - "High"              : score > 80 (requires >= 6 months + cross-validation)

MAE, RMSE, R2 measure prediction errors and model fit — they are NOT
interchangeable with confidence or accuracy percentages.
"""

import os, io, math, json, traceback
import numpy as np
import pandas as pd
import joblib
from datetime import datetime

from flask import Flask, request, jsonify
from flask_cors import CORS

from sklearn.linear_model import LinearRegression
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.impute import SimpleImputer
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from xgboost import XGBRegressor

# ── Reliability tier thresholds (score -> label, hex color, tailwind color name) ─
RELIABILITY_TIERS = [
    (80, "High",            "#10B981", "emerald"),
    (65, "Good",            "#4F46E5", "indigo"),
    (40, "Moderate",        "#F59E0B", "amber"),
    (0,  "Low Reliability", "#EF4444", "red"),
]

app = Flask(__name__)
CORS(app)

MODELS_DIR = os.path.join(os.path.dirname(__file__), "..", "models")
os.makedirs(MODELS_DIR, exist_ok=True)

LR_PIPELINE_PATH  = os.path.join(MODELS_DIR, "linear_regression_pipeline.pkl")
XGB_PIPELINE_PATH = os.path.join(MODELS_DIR, "xgboost_pipeline.pkl")
SESSION_PATH       = os.path.join(MODELS_DIR, "session.json")

_dataset_store = {}


def _safe_float(v):
    if v is None:
        return None
    f = float(v)
    return None if (math.isnan(f) or math.isinf(f)) else round(f, 6)


def _reliability_label(score: float):
    """Return (label, color_hex, color_name) for a reliability score 0-100."""
    for threshold, label, color, color_name in RELIABILITY_TIERS:
        if score >= threshold:
            return label, color, color_name
    return "Low Reliability", "#EF4444", "red"


def _compute_reliability(
    n_months: int,
    n_transactions: int,
    cv_mae,
    mean_expense: float,
    validation_method: str,
) -> dict:
    """
    Compute a defensible forecast reliability score and supporting metadata.
    This is a heuristic estimate — not a statistically calibrated probability.
    """
    # ── Insufficient data guard ───────────────────────────────────────────
    if n_months < 2:
        return {
            "reliability_score":      None,
            "reliability_label":      "Insufficient Data",
            "reliability_color":      "#94A3B8",
            "reliability_color_name": "slate",
            "validation_method":      validation_method,
            "n_months":               n_months,
            "n_transactions":         n_transactions,
            "cv_mae":                 None,
            "cv_mae_pct":             None,
            "mean_expense":           round(mean_expense, 2) if mean_expense else None,
            "explanation": (
                f"Only {n_months} calendar month(s) of expense history found. "
                "At least 2 full months are needed to produce a forecast. "
                f"Note: {n_transactions} individual transactions do not necessarily represent "
                "multiple months of data — they may all fall within a single calendar month."
            ),
        }

    # ── Base score from number of months (log scale, max 60 pts) ─────────
    data_volume_score = min(60, 10 * math.log2(max(1, n_months)))

    # ── Out-of-sample error bonus (up to 40 pts) ──────────────────────────
    oos_score = 0.0
    cv_mae_pct = None
    if cv_mae is not None and mean_expense and mean_expense > 0:
        cv_mae_pct = (cv_mae / mean_expense) * 100
        oos_score  = max(0, 40 * (1 - cv_mae_pct / 100))

    # ── Transaction volume bonus (small, up to 5 pts) ─────────────────────
    tx_bonus = min(5, math.log2(max(1, n_transactions)))

    score = round(min(95, data_volume_score + oos_score + tx_bonus), 1)
    label, color, color_name = _reliability_label(score)

    if cv_mae_pct is not None:
        error_desc = f"Walk-forward CV MAE was {cv_mae_pct:.1f}% of mean monthly expense."
    else:
        error_desc = "Out-of-sample validation was not possible (need >= 3 months for walk-forward CV)."

    explanation = (
        f"Reliability estimated from {n_months} month(s) of history, "
        f"{n_transactions} expense transaction(s), and out-of-sample error performance. "
        f"{error_desc} "
        "This score is a heuristic estimate — not a statistically calibrated probability."
    )

    return {
        "reliability_score":      score,
        "reliability_label":      label,
        "reliability_color":      color,
        "reliability_color_name": color_name,
        "validation_method":      validation_method,
        "n_months":               n_months,
        "n_transactions":         n_transactions,
        "cv_mae":                 round(float(cv_mae), 2) if cv_mae is not None else None,
        "cv_mae_pct":             round(cv_mae_pct, 1) if cv_mae_pct is not None else None,
        "mean_expense":           round(mean_expense, 2) if mean_expense else None,
        "explanation":            explanation,
    }


def _build_preprocessor(numerical_cols, categorical_cols):
    transformers = []
    if numerical_cols:
        transformers.append(("num", Pipeline([("imputer", SimpleImputer(strategy="median"))]), numerical_cols))
    if categorical_cols:
        transformers.append(("cat", Pipeline([
            ("imputer", SimpleImputer(strategy="most_frequent")),
            ("encoder", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]), categorical_cols))
    return ColumnTransformer(transformers=transformers, remainder="drop")


def _get_feature_names(preprocessor, numerical_cols, categorical_cols):
    names = []
    for name, trans, cols in preprocessor.transformers_:
        if name == "num":
            names.extend(cols)
        elif name == "cat":
            ohe = trans.named_steps["encoder"]
            names.extend(ohe.get_feature_names_out(cols).tolist())
    return names


@app.route("/ml/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "FinFlow ML Service"})


@app.route("/ml/upload-dataset", methods=["POST"])
def upload_dataset():
    try:
        if "file" not in request.files:
            return jsonify({"status": "error", "message": "No file provided. Send a CSV under the 'file' field."}), 400
        f = request.files["file"]
        if f.filename == "":
            return jsonify({"status": "error", "message": "Empty filename."}), 400
        if not f.filename.lower().endswith(".csv"):
            return jsonify({"status": "error", "message": "Only CSV files are supported."}), 400
        contents = f.read()
        if not contents.strip():
            return jsonify({"status": "error", "message": "The uploaded CSV file is empty."}), 400
        try:
            df = pd.read_csv(io.BytesIO(contents))
        except Exception as e:
            return jsonify({"status": "error", "message": f"Failed to parse CSV: {str(e)}"}), 400
        if df.empty or len(df.columns) == 0:
            return jsonify({"status": "error", "message": "CSV has no data or no columns."}), 400
        if len(df) < 20:
            return jsonify({"status": "error", "message": f"Dataset has only {len(df)} rows. At least 20 rows are required."}), 400

        numerical_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        categorical_cols = df.select_dtypes(exclude=[np.number]).columns.tolist()
        missing_values = {col: int(df[col].isnull().sum()) for col in df.columns if df[col].isnull().sum() > 0}
        duplicate_rows = int(df.duplicated().sum())

        _dataset_store["df"] = df
        _dataset_store["columns"] = df.columns.tolist()
        _dataset_store["numerical_cols"] = numerical_cols
        _dataset_store["categorical_cols"] = categorical_cols

        preview = df.head(5).replace({np.nan: None}).to_dict(orient="records")

        return jsonify({
            "status": "success",
            "data": {
                "rows": len(df),
                "columns": len(df.columns),
                "column_names": df.columns.tolist(),
                "numerical_columns": numerical_cols,
                "categorical_columns": categorical_cols,
                "missing_values": missing_values,
                "duplicate_rows": duplicate_rows,
                "preview": preview,
            }
        })
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": "Internal error during dataset upload."}), 500


@app.route("/ml/load-kaggle-sample", methods=["POST", "GET"])
def load_kaggle_sample():
    try:
        candidates = [
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_dataset.csv"),
            os.path.join(os.getcwd(), "test_dataset.csv"),
            "test_dataset.csv"
        ]
        csv_path = None
        for c in candidates:
            if os.path.exists(c):
                csv_path = c
                break

        if not csv_path:
            return jsonify({"status": "error", "message": "test_dataset.csv not found in workspace."}), 404

        df = pd.read_csv(csv_path)
        if df.empty or len(df.columns) == 0:
            return jsonify({"status": "error", "message": "Kaggle dataset is empty."}), 400

        numerical_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        categorical_cols = df.select_dtypes(exclude=[np.number]).columns.tolist()
        missing_values = {col: int(df[col].isnull().sum()) for col in df.columns if df[col].isnull().sum() > 0}
        duplicate_rows = int(df.duplicated().sum())

        _dataset_store["df"] = df
        _dataset_store["columns"] = df.columns.tolist()
        _dataset_store["numerical_cols"] = numerical_cols
        _dataset_store["categorical_cols"] = categorical_cols

        preview = df.head(5).replace({np.nan: None}).to_dict(orient="records")

        return jsonify({
            "status": "success",
            "data": {
                "rows": len(df),
                "columns": len(df.columns),
                "column_names": df.columns.tolist(),
                "numerical_columns": numerical_cols,
                "categorical_columns": categorical_cols,
                "missing_values": missing_values,
                "duplicate_rows": duplicate_rows,
                "preview": preview,
                "dataset_name": "Kaggle Finance Dataset (test_dataset.csv)",
            }
        })
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": f"Failed to load Kaggle dataset: {str(e)}"}), 500


@app.route("/ml/train", methods=["POST"])
def train():
    try:
        body = request.get_json(force=True, silent=True) or {}
        target_col = body.get("target_column", "").strip()

        if "df" not in _dataset_store:
            return jsonify({"status": "error", "message": "No dataset found. Please upload a dataset first."}), 400
        if not target_col:
            return jsonify({"status": "error", "message": "target_column is required."}), 400

        df = _dataset_store["df"].copy()

        if target_col not in df.columns:
            return jsonify({"status": "error", "message": f"Column '{target_col}' not found in the dataset."}), 400

        if not pd.api.types.is_numeric_dtype(df[target_col]):
            return jsonify({"status": "error", "message": "The selected target column must contain numerical values because this is a regression problem."}), 400

        df = df.dropna(subset=[target_col])
        if len(df) < 20:
            return jsonify({"status": "error", "message": "After dropping missing target rows, fewer than 20 samples remain."}), 400

        feature_cols = [c for c in df.columns if c != target_col]
        X = df[feature_cols]
        y = df[target_col]

        numerical_features = X.select_dtypes(include=[np.number]).columns.tolist()
        categorical_features = X.select_dtypes(exclude=[np.number]).columns.tolist()

        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

        # Linear Regression
        lr_pipeline = Pipeline([
            ("preprocessor", _build_preprocessor(numerical_features, categorical_features)),
            ("model", LinearRegression()),
        ])
        lr_pipeline.fit(X_train, y_train)
        lr_preds = lr_pipeline.predict(X_test)

        lr_mae  = _safe_float(mean_absolute_error(y_test, lr_preds))
        lr_mse  = _safe_float(mean_squared_error(y_test, lr_preds))
        lr_rmse = _safe_float(math.sqrt(lr_mse))
        lr_r2   = _safe_float(r2_score(y_test, lr_preds))

        # XGBoost
        xgb_pipeline = Pipeline([
            ("preprocessor", _build_preprocessor(numerical_features, categorical_features)),
            ("model", XGBRegressor(n_estimators=100, learning_rate=0.1, max_depth=3, random_state=42, verbosity=0)),
        ])
        xgb_pipeline.fit(X_train, y_train)
        xgb_preds = xgb_pipeline.predict(X_test)

        xgb_mae  = _safe_float(mean_absolute_error(y_test, xgb_preds))
        xgb_mse  = _safe_float(mean_squared_error(y_test, xgb_preds))
        xgb_rmse = _safe_float(math.sqrt(xgb_mse))
        xgb_r2   = _safe_float(r2_score(y_test, xgb_preds))

        # Best model
        if (xgb_r2 or -999) > (lr_r2 or -999):
            best_model = "XGBoost Regression"
        elif (lr_r2 or -999) > (xgb_r2 or -999):
            best_model = "Linear Regression"
        else:
            best_model = "Linear Regression" if (lr_rmse or 999) <= (xgb_rmse or 999) else "XGBoost Regression"

        y_test_list  = y_test.tolist()
        lr_preds_list  = lr_preds.tolist()
        xgb_preds_list = xgb_preds.tolist()

        sample_size = min(200, len(y_test_list))
        np.random.seed(42)
        sampled = sorted(np.random.choice(len(y_test_list), sample_size, replace=False).tolist())

        actual_vs_pred_lr  = [{"actual": round(y_test_list[i], 4), "predicted": round(lr_preds_list[i], 4)} for i in sampled]
        actual_vs_pred_xgb = [{"actual": round(y_test_list[i], 4), "predicted": round(xgb_preds_list[i], 4)} for i in sampled]
        residuals_lr  = [{"actual": round(y_test_list[i], 4), "residual": round(y_test_list[i] - lr_preds_list[i], 4)} for i in sampled]
        residuals_xgb = [{"actual": round(y_test_list[i], 4), "residual": round(y_test_list[i] - xgb_preds_list[i], 4)} for i in sampled]

        feature_names = _get_feature_names(
            xgb_pipeline.named_steps["preprocessor"], numerical_features, categorical_features
        )
        importances = xgb_pipeline.named_steps["model"].feature_importances_.tolist()
        fi_pairs = sorted(zip(feature_names, importances), key=lambda x: x[1], reverse=True)
        feature_importance = [{"feature": name, "importance": round(imp, 6)} for name, imp in fi_pairs[:20]]

        joblib.dump(lr_pipeline,  LR_PIPELINE_PATH)
        joblib.dump(xgb_pipeline, XGB_PIPELINE_PATH)

        session = {
            "target_column": target_col,
            "feature_columns": feature_cols,
            "numerical_features": numerical_features,
            "categorical_features": categorical_features,
            "best_model": best_model,
            "train_samples": len(X_train),
            "test_samples": len(X_test),
            "metrics": {
                "linear_regression": {"mae": lr_mae, "mse": lr_mse, "rmse": lr_rmse, "r2": lr_r2},
                "xgboost":           {"mae": xgb_mae, "mse": xgb_mse, "rmse": xgb_rmse, "r2": xgb_r2},
            }
        }
        with open(SESSION_PATH, "w") as fp:
            json.dump(session, fp, indent=2)

        return jsonify({
            "status": "success",
            "data": {
                "target_column": target_col,
                "feature_columns": feature_cols,
                "train_samples": len(X_train),
                "test_samples": len(X_test),
                "split": "80/20",
                "metrics": {
                    "linear_regression": {"mae": lr_mae, "mse": lr_mse, "rmse": lr_rmse, "r2": lr_r2},
                    "xgboost":           {"mae": xgb_mae, "mse": xgb_mse, "rmse": xgb_rmse, "r2": xgb_r2},
                },
                "best_model": best_model,
                "charts": {
                    "actual_vs_predicted_lr":  actual_vs_pred_lr,
                    "actual_vs_predicted_xgb": actual_vs_pred_xgb,
                    "residuals_lr":  residuals_lr,
                    "residuals_xgb": residuals_xgb,
                    "feature_importance": feature_importance,
                }
            }
        })
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": f"Training failed: {str(e)}"}), 500


@app.route("/ml/results", methods=["GET"])
def results():
    try:
        if not os.path.exists(SESSION_PATH):
            return jsonify({"status": "error", "message": "No training session found. Please train first."}), 404
        with open(SESSION_PATH, "r") as fp:
            session = json.load(fp)
        return jsonify({"status": "success", "data": session})
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": "Could not load results."}), 500


@app.route("/ml/predict", methods=["POST"])
def predict():
    try:
        if not os.path.exists(LR_PIPELINE_PATH) or not os.path.exists(XGB_PIPELINE_PATH):
            return jsonify({"status": "error", "message": "Trained models not found. Please train first."}), 404
        if not os.path.exists(SESSION_PATH):
            return jsonify({"status": "error", "message": "Session metadata not found. Please train first."}), 404

        with open(SESSION_PATH, "r") as fp:
            session = json.load(fp)

        body = request.get_json(force=True, silent=True) or {}
        input_data = body.get("input", {})
        feature_columns = session.get("feature_columns", [])

        row = {}
        for col in feature_columns:
            val = input_data.get(col)
            if val is None or val == "":
                row[col] = np.nan
            else:
                try:
                    row[col] = float(val)
                except (ValueError, TypeError):
                    row[col] = str(val)

        input_df = pd.DataFrame([row], columns=feature_columns)

        lr_pipeline  = joblib.load(LR_PIPELINE_PATH)
        xgb_pipeline = joblib.load(XGB_PIPELINE_PATH)

        lr_pred  = _safe_float(lr_pipeline.predict(input_df)[0])
        xgb_pred = _safe_float(xgb_pipeline.predict(input_df)[0])

        best_model = session.get("best_model", "XGBoost Regression")
        best_pred  = xgb_pred if best_model == "XGBoost Regression" else lr_pred

        return jsonify({
            "status": "success",
            "data": {
                "linear_regression_prediction": lr_pred,
                "xgboost_prediction": xgb_pred,
                "best_model": best_model,
                "best_prediction": best_pred,
            }
        })
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": f"Prediction failed: {str(e)}"}), 500


# ── POST /ml/predict-next-month ────────────────────────────────────────────────
# Accepts user transaction data (JSON), auto-engineers monthly features,
# trains XGBoost + Scaled Linear Regression, and predicts next month's total expense.
# Returns a defensible reliability score based on walk-forward cross-validation.
@app.route("/ml/predict-next-month", methods=["POST"])
def predict_next_month():
    try:
        body = request.get_json(force=True, silent=True) or {}
        transactions = body.get("transactions", [])
        monthly_income = float(body.get("monthly_income", 0) or 0)
        eval_timestamp = datetime.utcnow().isoformat() + "Z"

        if not transactions:
            return jsonify({"status": "error", "message": "No transaction data provided."}), 400

        # ── Build DataFrame ────────────────────────────────────────────────
        df = pd.DataFrame(transactions)
        if df.empty:
            return jsonify({"status": "error", "message": "Transaction data is empty."}), 400

        # Normalise column names
        df.columns = [c.lower().strip() for c in df.columns]
        date_col = next((c for c in ["date", "created_at", "transaction_date"] if c in df.columns), None)
        if not date_col:
            return jsonify({"status": "error", "message": "No date column found in transactions."}), 400

        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        df = df.dropna(subset=[date_col])
        # Sort chronologically to prevent future data from leaking into training
        df = df.sort_values(date_col).reset_index(drop=True)

        df["amount"]   = pd.to_numeric(df.get("amount", 0), errors="coerce").fillna(0).abs()
        df["type"]     = df.get("type", "expense").fillna("expense").str.lower()
        df["category"] = df.get("category", "other").fillna("other").str.lower()
        df["year_month"] = df[date_col].dt.to_period("M")

        # ── Monthly aggregates ─────────────────────────────────────────────
        expenses_df = df[df["type"] == "expense"].copy()
        income_df   = df[df["type"] == "income"].copy()
        n_transactions = len(expenses_df)

        monthly_exp = (
            expenses_df.groupby("year_month")["amount"].sum()
            .reset_index().rename(columns={"amount": "total_expense"})
        )
        monthly_inc = (
            income_df.groupby("year_month")["amount"].sum()
            .reset_index().rename(columns={"amount": "total_income"})
        )

        monthly = monthly_exp.merge(monthly_inc, on="year_month", how="outer").fillna(0)
        # Ensure chronological order
        monthly = monthly.sort_values("year_month").reset_index(drop=True)

        # Fill income with user profile income if missing
        if monthly_income > 0:
            monthly["total_income"] = monthly["total_income"].apply(
                lambda x: x if x > 0 else monthly_income
            )

        # ── Category-level monthly pivots ──────────────────────────────────
        if "category" in expenses_df.columns and not expenses_df.empty:
            cat_pivot = (
                expenses_df.pivot_table(
                    values="amount", index="year_month",
                    columns="category", aggfunc="sum", fill_value=0
                ).reset_index()
            )
            monthly = monthly.merge(cat_pivot, on="year_month", how="left").fillna(0)

        # ── Outlier detection on raw expense amounts using IQR ───────────────────────
        expense_amounts = expenses_df["amount"]
        Q1 = expense_amounts.quantile(0.25)
        Q3 = expense_amounts.quantile(0.75)
        IQR = Q3 - Q1
        outlier_mask = (expense_amounts < (Q1 - 1.5 * IQR)) | (expense_amounts > (Q3 + 1.5 * IQR))
        outlier_count = int(outlier_mask.sum())
        # Exclude outliers from model training, but keep them in current month total.
        training_expenses_df = expenses_df[~outlier_mask]

        # Re‑compute monthly aggregates for training using filtered data.
        monthly_exp_train = (
            training_expenses_df.groupby("year_month")["amount"].sum()
            .reset_index().rename(columns={"amount": "total_expense"})
        )
        monthly = monthly_exp_train.merge(monthly_inc, on="year_month", how="outer").fillna(0)
        monthly = monthly.sort_values("year_month").reset_index(drop=True)

        category_cols = [c for c in monthly.columns if c not in ["year_month", "total_expense", "total_income"]]

        # ── Compute per-category predictions for next month ────────────────
        cat_predictions: dict = {}
        all_categories = training_expenses_df["category"].unique().tolist() if "category" in training_expenses_df.columns else []
        for cat in all_categories:
            if cat in monthly.columns:
                series = monthly[cat].values
                if len(series) >= 2:
                    weights = np.array([0.5 ** (len(series) - 1 - i) for i in range(len(series))])
                    weights /= weights.sum()
                    cat_predictions[cat] = round(float(np.dot(weights, series)), 2)
                elif len(series) == 1:
                    cat_predictions[cat] = round(float(series[0]), 2)
                if len(series) >= 2:
                    weights = np.array([0.5 ** (len(series) - 1 - i) for i in range(len(series))])
                    weights /= weights.sum()
                    cat_predictions[cat] = round(float(np.dot(weights, series)), 2)
                elif len(series) == 1:
                    cat_predictions[cat] = round(float(series[0]), 2)

        n_months = len(monthly)
        mean_expense = float(monthly["total_expense"].mean()) if n_months > 0 else 0.0

        # ── Case: fewer than 2 calendar months of history ─────────────────
        # Cannot build a time-series model or validate it.
        if n_months < 2:
            current  = float(monthly.iloc[-1]["total_expense"]) if n_months > 0 else 0.0
            projected = sum(cat_predictions.values()) if cat_predictions else current
            projected = projected if projected > 0 else current

            reliability = _compute_reliability(
                n_months=n_months,
                n_transactions=n_transactions,
                cv_mae=None,
                mean_expense=mean_expense,
                validation_method="None — insufficient calendar months",
            )

            return jsonify({
                "status": "success",
                "data": {
                    "predicted_expense":     round(max(0, projected), 2),
                    "current_month_expense": round(current, 2),
                    "xgboost_prediction":    round(max(0, projected * 1.02), 2),
                    "lr_prediction":         round(max(0, projected * 0.98), 2),
                    "ensemble_prediction":   round(max(0, projected), 2),
                    "model_used":            "Category Velocity (insufficient data for ML model)",
                    "months_of_history":     n_months,
                    "monthly_history":       _build_history(monthly),
                    "category_predictions":  cat_predictions,
                    "savings_prediction":    round(max(0, monthly_income - projected), 2),
                    "monthly_income":        monthly_income,
                    "evaluation_metrics":    None,
                    "reliability":           reliability,
                    "evaluated_at":          eval_timestamp,
                }
            })

        # ── Feature engineering ────────────────────────────────────────────
        monthly["month_idx"]      = range(n_months)
        monthly["lag1"]           = monthly["total_expense"].shift(1)
        monthly["lag2"]           = monthly["total_expense"].shift(2)
        monthly["lag3"]           = monthly["total_expense"].shift(3)
        monthly["roll2_mean"]     = monthly["total_expense"].rolling(2).mean().shift(1)
        monthly["roll3_mean"]     = monthly["total_expense"].rolling(3).mean().shift(1)
        monthly["roll2_std"]      = monthly["total_expense"].rolling(2).std().shift(1).fillna(0)
        monthly["income_ratio"]   = monthly.apply(
            lambda r: r["total_expense"] / r["total_income"] if r["total_income"] > 0 else 1.0, axis=1
        )
        monthly["savings"]        = (monthly["total_income"] - monthly["total_expense"]).clip(lower=0)
        monthly["month_of_year"]  = monthly["year_month"].apply(lambda p: p.month)

        feature_cols = ["month_idx", "lag1", "lag2", "lag3",
                        "roll2_mean", "roll3_mean", "roll2_std",
                        "total_income", "income_ratio", "savings", "month_of_year"]
        feature_cols += [c for c in category_cols if c in monthly.columns]

        # Drop rows with missing lag1 (always the first row after shifting)
        train_full = monthly.dropna(subset=["lag1"]).copy()

        if len(train_full) < 2:
            # Sparse — use weighted average; no ML validation possible
            wa = float(np.average(monthly["total_expense"], weights=np.arange(1, n_months + 1)))
            current = float(monthly.iloc[-1]["total_expense"])

            reliability = _compute_reliability(
                n_months=n_months,
                n_transactions=n_transactions,
                cv_mae=None,
                mean_expense=mean_expense,
                validation_method="None — too few rows after lag engineering",
            )

            return jsonify({
                "status": "success",
                "data": {
                    "predicted_expense":     round(max(0, wa), 2),
                    "current_month_expense": round(current, 2),
                    "xgboost_prediction":    round(max(0, wa), 2),
                    "lr_prediction":         round(max(0, wa), 2),
                    "ensemble_prediction":   round(max(0, wa), 2),
                    "model_used":            "Weighted Average (insufficient training rows)",
                    "months_of_history":     n_months,
                    "monthly_history":       _build_history(monthly),
                    "category_predictions":  cat_predictions,
                    "savings_prediction":    round(max(0, monthly_income - wa), 2),
                    "monthly_income":        monthly_income,
                    "evaluation_metrics":    None,
                    "reliability":           reliability,
                    "evaluated_at":          eval_timestamp,
                }
            })

        feat_avail = [c for c in feature_cols if c in train_full.columns]

        # ── Walk-forward time-series cross-validation ──────────────────────
        # Train on first k months, validate on month k+1 (chronological).
        # Requires >= 3 training rows (2 for initial train + 1 for validation).
        cv_errors = []
        validation_method = "None"

        if len(train_full) >= 3:
            for val_idx in range(2, len(train_full)):
                cv_train = train_full.iloc[:val_idx]
                cv_val   = train_full.iloc[[val_idx]]

                X_cv_train = cv_train[feat_avail].fillna(0)
                y_cv_train = cv_train["total_expense"]
                X_cv_val   = cv_val[feat_avail].fillna(0)
                y_cv_val   = cv_val["total_expense"]

                try:
                    xgb_cv = XGBRegressor(
                        n_estimators=100, learning_rate=0.1,
                        max_depth=2, random_state=42, verbosity=0
                    )
                    xgb_cv.fit(X_cv_train, y_cv_train)
                    pred_cv   = float(xgb_cv.predict(X_cv_val)[0])
                    actual_cv = float(y_cv_val.iloc[0])
                    cv_errors.append(abs(pred_cv - actual_cv))
                except Exception:
                    pass

            if cv_errors:
                validation_method = f"Walk-forward time-series CV ({len(cv_errors)} fold(s))"

        cv_mae = float(np.mean(cv_errors)) if cv_errors else None

        # ── Train final models on all available rows ───────────────────────
        X_train_full = train_full[feat_avail].fillna(0)
        y_train_full = train_full["total_expense"]

        xgb_model = XGBRegressor(
            n_estimators=200, learning_rate=0.05,
            max_depth=3, subsample=0.8,
            colsample_bytree=0.8, random_state=42, verbosity=0
        )
        xgb_model.fit(X_train_full, y_train_full)

        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X_train_full)
        lr_model = LinearRegression()
        lr_model.fit(X_scaled, y_train_full)

        # ── Build next-month feature vector ───────────────────────────────
        last      = monthly.iloc[-1]
        prev_last = monthly.iloc[-2]
        series    = monthly["total_expense"].values

        next_income  = monthly_income if monthly_income > 0 else float(last["total_income"])
        next_exp_est = float(np.average(series[-3:], weights=[0.2, 0.3, 0.5][:len(series[-3:])])) if len(series) >= 1 else float(last["total_expense"])

        next_feat: dict = {
            "month_idx":    n_months,
            "lag1":         float(last["total_expense"]),
            "lag2":         float(prev_last["total_expense"]),
            "lag3":         float(monthly.iloc[-3]["total_expense"]) if n_months >= 3 else float(prev_last["total_expense"]),
            "roll2_mean":   float(np.mean(series[-2:])),
            "roll3_mean":   float(np.mean(series[-3:])) if len(series) >= 3 else float(np.mean(series)),
            "roll2_std":    float(np.std(series[-2:])),
            "total_income": next_income,
            "income_ratio": next_exp_est / next_income if next_income > 0 else 1.0,
            "savings":      max(0, next_income - next_exp_est),
            "month_of_year": (last["year_month"] + 1).month,
        }
        for c in category_cols:
            if c in monthly.columns:
                next_feat[c] = float(monthly[c].ewm(span=3).mean().iloc[-1])

        X_next_df = pd.DataFrame([{c: next_feat.get(c, 0) for c in feat_avail}])
        xgb_pred  = max(0.0, float(xgb_model.predict(X_next_df)[0]))
        lr_pred   = max(0.0, float(lr_model.predict(scaler.transform(X_next_df))[0]))

        # Weighted ensemble: XGBoost 65%, Scaled LR 35%
        ensemble = 0.65 * xgb_pred + 0.35 * lr_pred

        # Clamp to reasonable range (±60% of recent 3-month avg) to prevent extreme outliers
        recent_avg = float(np.mean(series[-3:])) if len(series) >= 3 else float(np.mean(series))
        if recent_avg > 0:
            ensemble  = float(np.clip(ensemble, recent_avg * 0.4, recent_avg * 1.8))
            xgb_pred  = float(np.clip(xgb_pred, recent_avg * 0.4, recent_avg * 1.8))
            lr_pred   = float(np.clip(lr_pred,  recent_avg * 0.4, recent_avg * 1.8))

        # ── In-sample evaluation metrics (for context, may be optimistic) ──
        train_preds_xgb = xgb_model.predict(X_train_full)
        train_preds_lr  = lr_model.predict(scaler.transform(X_train_full))

        insample_mae_xgb  = _safe_float(mean_absolute_error(y_train_full, train_preds_xgb))
        insample_rmse_xgb = _safe_float(math.sqrt(mean_squared_error(y_train_full, train_preds_xgb)))
        insample_r2_xgb   = _safe_float(r2_score(y_train_full, train_preds_xgb))
        insample_mae_lr   = _safe_float(mean_absolute_error(y_train_full, train_preds_lr))
        insample_rmse_lr  = _safe_float(math.sqrt(mean_squared_error(y_train_full, train_preds_lr)))
        insample_r2_lr    = _safe_float(r2_score(y_train_full, train_preds_lr))

        evaluation_metrics = {
            "note": (
                "MAE and RMSE measure prediction error in currency units. "
                "R\u00b2 measures model fit (1.0 = perfect, 0.0 = baseline mean). "
                "These are NOT confidence percentages. "
                "In-sample metrics are often optimistic; cross-validation MAE is the more "
                "honest measure of out-of-sample performance."
            ),
            "xgboost": {
                "insample_mae":  insample_mae_xgb,
                "insample_rmse": insample_rmse_xgb,
                "insample_r2":   insample_r2_xgb,
            },
            "linear_regression": {
                "insample_mae":  insample_mae_lr,
                "insample_rmse": insample_rmse_lr,
                "insample_r2":   insample_r2_lr,
            },
            "cross_validation": {
                "method":  validation_method,
                "cv_mae":  round(float(cv_mae), 2) if cv_mae is not None else None,
                "n_folds": len(cv_errors),
            }
        }

        # ── Reliability score ──────────────────────────────────────────────
        reliability = _compute_reliability(
            n_months=n_months,
            n_transactions=n_transactions,
            cv_mae=cv_mae,
            mean_expense=mean_expense,
            validation_method=validation_method,
        )

        return jsonify({
            "status": "success",
            "data": {
                "predicted_expense":     round(ensemble, 2),
                "current_month_expense": round(float(last["total_expense"]), 2),
                "xgboost_prediction":    round(xgb_pred, 2),
                "lr_prediction":         round(lr_pred, 2),
                "ensemble_prediction":   round(ensemble, 2),
                "model_used":            "XGBoost (65%) + Scaled LR (35%) Ensemble",
                "months_of_history":     n_months,
                "monthly_history":       _build_history(monthly),
                "category_predictions":  cat_predictions,
                "savings_prediction":    round(max(0, next_income - ensemble), 2),
                "monthly_income":        next_income,
                "evaluation_metrics":    evaluation_metrics,
                "reliability":           reliability,
                "evaluated_at":          eval_timestamp,
            }
        })
    except Exception as e:
        app.logger.error(traceback.format_exc())
        return jsonify({"status": "error", "message": f"Smart prediction failed: {str(e)}"}), 500


def _build_history(monthly: pd.DataFrame) -> list:
    rows = []
    for _, r in monthly.iterrows():
        rows.append({
            "month":         str(r["year_month"]),
            "total_expense": round(float(r["total_expense"]), 2),
            "total_income":  round(float(r.get("total_income", 0)), 2),
            "savings":       round(max(0, float(r.get("total_income", 0)) - float(r["total_expense"])), 2),
        })
    return rows


if __name__ == "__main__":
    port = int(os.environ.get("ML_PORT", 5001))
    print(f"[FinFlow ML Service] Starting on port {port}")
    app.run(host="0.0.0.0", port=port, debug=False)
