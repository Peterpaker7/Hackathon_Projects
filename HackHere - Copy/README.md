# Pied Piper — Vulnerability Prioritization Decision Support System

## Problem

Security teams face hundreds of vulnerabilities but have limited resources. Not every vulnerability deserves equal attention. **Pied Piper** helps organisations determine **which vulnerabilities to fix first** by combining multiple risk signals into an explainable, organisation-aware prioritization.

## Solution

A decision-support dashboard that:
1. Ingests vulnerability data (CVSS, EPSS, CISA KEV status)
2. Applies **organisation-specific** weighted scoring based on the organisation's sector, risk appetite, and critical assets
3. Produces a **deterministic, explainable priority ranking**
4. Generates **evidence-based remediation recommendations**

## Architecture

```
USER → Browser (HTML/CSS/JS)
         ↓ HTTP fetch
       Flask API (Python)
         ↓
       Ranking Engine → Priority Score + Contributions
         ↓
       Explanation Engine → Evidence-Based Reasons
         ↓
       JSON Response → Frontend Rendering
```

## Risk Signals (3 signals)

| Signal | Source | Range | Description |
|--------|--------|-------|-------------|
| **CVSS** | NVD | 0–10 | Base severity score, normalised to 0–1 |
| **EPSS** | FIRST.org | 0–1 | Exploitation probability within 30 days |
| **CISA KEV** | CISA | Boolean | Known to be actively exploited in the wild |

## Prioritization Methodology

```
priority_score = (cvss/10 × cvss_weight) + (kev × kev_weight) + (epss × epss_weight)
```

- Weights are **per-organisation** (defined in `profiles.json`)
- Score is deterministic: same input always produces same output
- Ranking is by descending numeric score
- Ties use stable sort order

### Example Weight Profiles

| Organisation | CVSS | KEV | EPSS | Rationale |
|---|---|---|---|---|
| Global Retail Bank | 30% | 45% | 25% | Financial sector prioritises known exploited vulns |
| Agile Cloud Startup | 20% | 20% | 60% | Tech startup prioritises exploitation probability |
| Municipal Utility | 50% | 40% | 10% | Critical infrastructure prioritises severity |

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/` | API info |
| GET | `/health` | Health check (`{"status":"ok"}`) |
| GET | `/api/organizations` | List all organisation profiles |
| POST | `/api/rank` | Rank vulnerabilities for an org (`{"org_id":"ORG-001"}`) |

### POST `/api/rank` Response

```json
{
  "organization": "Global Retail Bank",
  "sector": "Financial Services",
  "risk_appetite": "Low",
  "weights": {"cvss_weight": 0.3, "cisa_kev_weight": 0.45, "first_epss_weight": 0.25},
  "vulnerability_count": 540,
  "results": [{
    "rank": 1,
    "cve_id": "CVE-2025-3368",
    "product": "Enterprise Router OS",
    "cvss": 8.9,
    "epss": 0.91983,
    "kev": true,
    "priority_score": 0.947,
    "is_critical_product": false,
    "contributions": {"cvss": 0.267, "kev": 0.45, "epss": 0.23},
    "reasons": ["Elevated technical severity (CVSS 8.9)", "CISA KEV confirms known exploitation", "..."],
    "remediation": "Immediate",
    "status": "Open"
  }]
}
```

## Data Files

| File | Description |
|------|-------------|
| `vulnerabilities.csv` | 540 sample vulnerabilities with CVSS, EPSS, KEV |
| `profiles.json` | 3 organisation profiles with weight configs |
| `gold_set.csv` | 5 reference vulnerabilities for evaluation |

## Setup & Run

```bash
# Install dependencies
pip install -r requirements.txt

# Start Flask backend
python Backend/app.py

# Open frontend in browser
# Open index.html directly (file://) or serve it
```

The backend runs at `http://127.0.0.1:5000`.

## Demo Workflow

1. Start the Flask backend
2. Open `index.html` in a browser
3. Select an organisation from the dropdown (top bar)
4. **Dashboard** shows: org profile, severity distribution, weight breakdown, top threat details
5. **Findings** shows: ranked vulnerability table with CVSS, EPSS, KEV, priority score, remediation action, and reasoning
6. **Recommendations** shows: evidence-based remediation cards with actionable guidance
7. Switch organisations to see how weights change the ranking

## Project Structure

```
HackHere/
├── Backend/
│   └── app.py              # Flask API server
├── index.html              # Frontend (single-page dashboard)
├── ranking_engine.py       # Weighted priority scoring
├── explanation.py          # Deterministic explanation generator
├── profiles.json           # Organisation profiles & weights
├── vulnerabilities.csv     # Vulnerability dataset
├── gold_set.csv            # Evaluation reference set
├── evaluate.py             # Ranking evaluation script
├── evaluate_gold.py        # Gold set evaluation script
├── test_ranking.py         # CLI ranking test
├── requirements.txt        # Python dependencies
└── README.md               # This file
```

## Limitations

- **Demo data**: Uses synthetic vulnerability data, not live threat feeds
- **No authentication**: Designed for local hackathon demonstration
- **No persistence**: Rankings are calculated on-the-fly per request
- All data is read-only from CSV/JSON files
