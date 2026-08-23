import pandas as pd
import json

gold = pd.read_csv("gold_set.csv")

with open("profiles.json", "r") as f:
    data = json.load(f)

for profile in data["organizations"]:

    print("\n" + "=" * 70)
    print(profile["name"])
    print("Critical products:", profile["critical_products"])
    print("=" * 70)

    for _, row in gold.iterrows():

        is_critical = (
            row["product_name"] in profile["critical_products"]
        )

        print(
            f"{row['cve_id']:15} | "
            f"{row['product_name']:30} | "
            f"Critical: {is_critical}"
        )