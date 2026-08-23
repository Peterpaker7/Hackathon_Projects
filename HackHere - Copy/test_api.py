import requests

base = "http://127.0.0.1:5000"
tests = []

# Test 1: Health
r = requests.get(f"{base}/health")
tests.append(("Health", r.status_code == 200 and r.json()["status"] == "ok"))

# Test 2: Root
r = requests.get(f"{base}/")
tests.append(("Root", r.status_code == 200))

# Test 3: Orgs
r = requests.get(f"{base}/api/organizations")
orgs = r.json()
tests.append(("Orgs count=3", len(orgs) == 3))

# Test 4: Rank ORG-001
r = requests.post(f"{base}/api/rank", json={"org_id": "ORG-001"})
d = r.json()
tests.append(("Rank ORG-001", r.status_code == 200 and len(d["results"]) > 0))

# Test 5: Score ordering
scores = [v["priority_score"] for v in d["results"]]
tests.append(("Score descending", all(scores[i] >= scores[i+1] for i in range(len(scores)-1))))

# Test 6: Remediation field
tests.append(("Remediation exists", all("remediation" in v for v in d["results"])))

# Test 7: Reasons are lists
tests.append(("Reasons are lists", all(isinstance(v["reasons"], list) for v in d["results"])))

# Test 8: Rank ORG-002
r2 = requests.post(f"{base}/api/rank", json={"org_id": "ORG-002"})
tests.append(("Rank ORG-002", r2.status_code == 200))

# Test 9: Rank ORG-003
r3 = requests.post(f"{base}/api/rank", json={"org_id": "ORG-003"})
tests.append(("Rank ORG-003", r3.status_code == 200))

# Test 10: Invalid org
ri = requests.post(f"{base}/api/rank", json={"org_id": "INVALID"})
tests.append(("Invalid org 404", ri.status_code == 404))

# Test 11: Missing org_id
rm = requests.post(f"{base}/api/rank", json={})
tests.append(("Missing org_id 400", rm.status_code == 400))

# Test 12: Different orgs produce different rankings
d2 = r2.json()
tests.append(("Diff orgs diff scores", d["results"][0]["priority_score"] != d2["results"][0]["priority_score"]))

# Test 13: vulnerability_count field
tests.append(("Vuln count field", "vulnerability_count" in d))

# Test 14: Contributions sum relates to score
top = d["results"][0]
c = top["contributions"]
expected = round(c["cvss"] + c["kev"] + c["epss"], 4)
tests.append(("Contrib sums to score", abs(expected - top["priority_score"]) < 0.001))

for name, passed in tests:
    status = "PASS" if passed else "FAIL"
    print(f"  {status} | {name}")

passed = sum(1 for _, p in tests if p)
print(f"\n  {passed}/{len(tests)} tests passed")
