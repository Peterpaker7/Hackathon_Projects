import pandas as pd
import json

from ranking_engine import rank_vulnerabilities


# -----------------------------
# Load data
# -----------------------------

vulnerabilities = pd.read_csv("vulnerabilities.csv")
gold = pd.read_csv("gold_set.csv")

with open("profiles.json", "r") as f:
    data = json.load(f)

organizations = data["organizations"]


# -----------------------------
# Evaluate Bank + Startup
# -----------------------------

for profile in organizations:

    if profile["name"] not in [
        "Global Retail Bank",
        "Agile Cloud Tech Startup"
    ]:
        continue

    print("\n" + "=" * 70)
    print(f"EVALUATING: {profile['name']}")
    print("=" * 70)

    predicted = rank_vulnerabilities(
        vulnerabilities,
        profile,
        top_n=5
    )

    print("\nOUR TOP 5:")
    print(
        predicted[
            ["cve_id", "priority_score"]
        ].to_string(index=False)
    )

    print("\nGOLD SET:")

    rank_column = (
        "practitioner_rank_bank"
        if profile["name"] == "Global Retail Bank"
        else "practitioner_rank_startup"
    )

    print(
        gold[
            ["cve_id", rank_column]
        ].sort_values(rank_column)
        .to_string(index=False)
    )