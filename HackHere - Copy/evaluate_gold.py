import pandas as pd
import json

from ranking_engine import rank_vulnerabilities


# Load gold set
gold = pd.read_csv("gold_set.csv")

# Load profiles
with open("profiles.json", "r") as f:
    data = json.load(f)

organizations = data["organizations"]


for profile in organizations:

    print("\n" + "=" * 70)
    print(f"GOLD SET EVALUATION: {profile['name']}")
    print("=" * 70)

    ranked = rank_vulnerabilities(
        gold,
        profile,
        top_n=5
    )

    print(
        ranked[
            [
                "cve_id",
                "product_name",
                "cvss_base_score",
                "cisa_kev",
                "first_epss",
                "priority_score"
            ]
        ].to_string(index=False)
    )

    print("\nPRACTITIONER RANKING:")

    if profile["name"] == "Global Retail Bank":
        print(
            gold[
                ["cve_id", "practitioner_rank_bank"]
            ]
            .sort_values("practitioner_rank_bank")
            .to_string(index=False)
        )

    elif profile["name"] == "Agile Cloud Tech Startup":
        print(
            gold[
                ["cve_id", "practitioner_rank_startup"]
            ]
            .sort_values("practitioner_rank_startup")
            .to_string(index=False)
        )