
import pandas as pd


def analyze_shipments(df):
    required_columns = [
        "shipment_id",
        "origin",
        "destination",
        "status",
        "expected_delivery",
        "actual_delivery"
    ]

    missing_columns = [
        col for col in required_columns if col not in df.columns
    ]

    if missing_columns:
        return {
            "error": "Required shipment columns are missing",
            "missing_columns": missing_columns
        }

    data = df.copy()

    for col in ["shipment_id", "origin", "destination", "status"]:
        data[col] = data[col].fillna("").astype(str).str.strip()

    data["expected_delivery"] = pd.to_datetime(
        data["expected_delivery"], errors="coerce"
    )
    data["actual_delivery"] = pd.to_datetime(
        data["actual_delivery"], errors="coerce"
    )

    duplicate_rows = int(data.duplicated().sum())

    missing_cells = int(
        data[required_columns].replace("", pd.NA).isna().sum().sum()
    )

    delivered = data[data["status"].str.lower() == "delivered"]

    valid_deliveries = delivered[
        delivered["actual_delivery"].notna()
        & delivered["expected_delivery"].notna()
    ]

    late_deliveries = valid_deliveries[
        valid_deliveries["actual_delivery"]
        > valid_deliveries["expected_delivery"]
    ]

    delayed = data[data["status"].str.lower() == "delayed"]

    total_valid = len(valid_deliveries)

    on_time_rate = (
        round(
            (total_valid - len(late_deliveries)) / total_valid * 100,
            2
        )
        if total_valid else None
    )

    alerts = []
    risk_predictions = []

    today = pd.Timestamp.now().normalize()

    for _, row in data.iterrows():
        status = row["status"].lower()
        expected = row["expected_delivery"]
        actual = row["actual_delivery"]

        risk_score = 10
        reasons = []
        recommendations = []

        if status == "delayed":
            risk_score = 95
            reasons.append("Shipment is already marked as delayed")
            recommendations.append("Contact carrier and arrange recovery")

        elif status == "delivered":
            if pd.notna(actual) and pd.notna(expected):
                delay_days = (actual.normalize() - expected.normalize()).days

                if delay_days > 0:
                    risk_score = 100
                    reasons.append(f"Delivered {delay_days} day(s) late")
                else:
                    risk_score = 0
                    reasons.append("Shipment delivered on time")

            else:
                risk_score = 30
                reasons.append("Delivery date information is incomplete")

        elif pd.isna(expected):
            risk_score = 60
            reasons.append("Expected delivery date is missing")
            recommendations.append("Verify the delivery commitment")

        elif expected.normalize() < today:
            risk_score = 90
            reasons.append("Expected delivery date has passed")
            recommendations.append("Investigate possible delivery failure")

        elif expected.normalize() == today:
            risk_score = 65
            reasons.append("Shipment is due today")
            recommendations.append("Monitor final-mile delivery")

        elif status == "in transit":
            risk_score = 15
            reasons.append("Shipment is currently in transit")
            recommendations.append("Continue tracking shipment progress")

        else:
            risk_score = 35
            reasons.append("Shipment status requires verification")
            recommendations.append("Confirm latest shipment status")

        if risk_score >= 70:
            risk_level = "High"
        elif risk_score >= 40:
            risk_level = "Medium"
        else:
            risk_level = "Low"

        prediction = {
            "shipment_id": row["shipment_id"],
            "origin": row["origin"],
            "destination": row["destination"],
            "status": row["status"],
            "risk_score": risk_score,
            "risk_level": risk_level,
            "reason": "; ".join(reasons),
            "recommended_action": "; ".join(recommendations)
        }

        risk_predictions.append(prediction)

        if risk_level in ["High", "Medium"]:
            alerts.append({
                "shipment_id": row["shipment_id"],
                "risk": risk_level,
                "reason": prediction["reason"]
            })

    return {
        "total_shipments": int(len(data)),
        "delayed_shipments": int(len(delayed)),
        "late_deliveries": int(len(late_deliveries)),
        "on_time_delivery_rate": on_time_rate,
        "duplicate_rows": duplicate_rows,
        "missing_cells": missing_cells,
        "alerts": alerts,
        "risk_predictions": risk_predictions
    }
