from pathlib import Path
import sys

from flask import Flask, jsonify, request
from flask_cors import CORS

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import json

from ranking_engine import rank_vulnerabilities
from explanation import explain_vulnerability


app = Flask(__name__)
CORS(app)


# ============================================================
# LOAD DATA
# ============================================================

vulnerabilities = pd.read_csv(PROJECT_ROOT / "vulnerabilities.csv")

with open(PROJECT_ROOT / "profiles.json", "r") as f:
    profile_data = json.load(f)

organizations = profile_data["organizations"]


# ============================================================
# HEALTH CHECK
# ============================================================

@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "status": "running",
        "message": "HackHere Vulnerability Prioritization API"
    })

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


# ============================================================
# ORGANISATIONS
# ============================================================

@app.route("/api/organizations", methods=["GET"])
def get_organizations():

    result = []

    for org in organizations:

        result.append({
            "org_id": org["org_id"],
            "name": org["name"],
            "sector": org["sector"],
            "risk_appetite": org["risk_appetite"],
            "critical_products": org["critical_products"],
            "weights": org["weight_modifiers"]
        })

    return jsonify(result)


# ============================================================
# RANK VULNERABILITIES
# ============================================================

@app.route("/api/rank", methods=["POST"])
def rank():

    body = request.get_json()

    if not body or "org_id" not in body:

        return jsonify({
            "error": "org_id is required"
        }), 400


    org_id = body["org_id"]


    # Find organisation
    profile = next(
        (
            org for org in organizations
            if org["org_id"] == org_id
        ),
        None
    )


    if profile is None:

        return jsonify({
            "error": "Organisation not found"
        }), 404


    top_n = body.get("top_n", 5)

    # Run ranking engine
    top5 = rank_vulnerabilities(
        vulnerabilities,
        profile,
        top_n=top_n
    )

    results = _build_results(top5, profile)

    return jsonify({
        "organization": profile["name"],
        "sector": profile["sector"],
        "risk_appetite": profile["risk_appetite"],
        "weights": profile["weight_modifiers"],
        "vulnerability_count": len(vulnerabilities),
        "results": results
    })


def _build_results(df, profile):
    """Convert ranked DataFrame rows into JSON-safe result list."""
    results = []
    for rank_num, (_, row) in enumerate(df.iterrows(), start=1):
        reasons = explain_vulnerability(row, profile)
        is_critical = (
            row["product_name"] in profile["critical_products"]
        )

        cvss_val = float(row["cvss_base_score"]) if pd.notna(row["cvss_base_score"]) else 0.0
        epss_val = float(row["first_epss"]) if pd.notna(row["first_epss"]) else 0.0
        kev_val = bool(row["cisa_kev"]) if pd.notna(row["cisa_kev"]) else False

        # Determine remediation priority from score
        score = round(float(row["priority_score"]), 4)
        if score >= 0.85:
            remediation = "Immediate"
        elif score >= 0.65:
            remediation = "Urgent"
        elif score >= 0.4:
            remediation = "Scheduled"
        else:
            remediation = "Monitor"

        results.append({
            "rank": rank_num,
            "cve_id": row["cve_id"],
            "product": row["product_name"],
            "cvss": cvss_val,
            "epss": epss_val,
            "kev": kev_val,
            "priority_score": score,
            "is_critical_product": is_critical,
            "contributions": {
                "cvss": round(float(row["cvss_contribution"]), 4),
                "kev": round(float(row["kev_contribution"]), 4),
                "epss": round(float(row["epss_contribution"]), 4)
            },
            "reasons": reasons,
            "remediation": remediation,
            "status": "Open"
        })
    return results


# ============================================================
# RUN SERVER
# ============================================================

if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )