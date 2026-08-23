import pandas as pd

vulnerabilities = pd.read_csv("vulnerabilities.csv")

gold_cves = [
    "CVE-2026-2222",
    "CVE-2025-1111",
    "CVE-2025-4444",
    "CVE-2024-3333",
    "CVE-2024-5555"
]

result = vulnerabilities[
    vulnerabilities["cve_id"].isin(gold_cves)
]

print("\nGOLD SET CVEs FOUND IN VULNERABILITY DATA")
print("=" * 70)

print(result.to_string(index=False))