import pandas as pd


def calculate_priority_score(row, profile):

    weights = profile["weight_modifiers"]

    # Normalize signals to 0-1
    cvss_signal = row["cvss_base_score"] / 10
    kev_signal = 1.0 if row["cisa_kev"] else 0.0
    epss_signal = row["first_epss"]

    # Individual contributions
    cvss_contribution = cvss_signal * weights["cvss_weight"]
    kev_contribution = kev_signal * weights["cisa_kev_weight"]
    epss_contribution = epss_signal * weights["first_epss_weight"]

    total_score = (
        cvss_contribution
        + kev_contribution
        + epss_contribution
    )

    return {
        "priority_score": total_score,
        "cvss_contribution": cvss_contribution,
        "kev_contribution": kev_contribution,
        "epss_contribution": epss_contribution
    }


def rank_vulnerabilities(vulnerabilities, profile, top_n=5):

    df = vulnerabilities.copy()

    scores = df.apply(
        lambda row: calculate_priority_score(row, profile),
        axis=1,
        result_type="expand"
    )

    df = pd.concat([df, scores], axis=1)

    df = df.sort_values(
        by="priority_score",
        ascending=False
    )

    return df.head(top_n)