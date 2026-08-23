import pandas as pd
import json

from ranking_engine import rank_vulnerabilities
from explanation import explain_vulnerability


# Load vulnerability data
vulnerabilities = pd.read_csv("vulnerabilities.csv")

# Load organisation profiles
with open("profiles.json", "r") as f:
    data = json.load(f)

organizations = data["organizations"]


# Test every organisation
for profile in organizations:

    print("\n" + "=" * 60)
    print(profile["name"])
    print("=" * 60)

    top5 = rank_vulnerabilities(
        vulnerabilities,
        profile,
        top_n=5
    )

    # Print Top 5 table
    print(
        top5[
            [
                "cve_id",
                "product_name",
                "cvss_base_score",
                "cisa_kev",
                "first_epss",
                "cvss_contribution",
                "kev_contribution",
                "epss_contribution",
                "priority_score"
            ]
        ].to_string(index=False)
    )

    # -----------------------------
    # EXPLANATIONS
    # -----------------------------

    print("\nEXPLANATIONS")

    for _, row in top5.iterrows():

        print(f"\n{row['cve_id']} — {row['product_name']}")

        reasons = explain_vulnerability(row, profile)

        for reason in reasons:
            print(f"  • {reason}")