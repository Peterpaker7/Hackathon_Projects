def explain_vulnerability(row, profile):
    """
    Generate a deterministic explanation from the
    actual scoring signals.
    """

    weights = profile["weight_modifiers"]

    reasons = []

    # CVSS
    if row["cvss_base_score"] >= 9:
        reasons.append(
            f"High technical severity (CVSS {row['cvss_base_score']:.1f})"
        )
    elif row["cvss_base_score"] >= 7:
        reasons.append(
            f"Elevated technical severity (CVSS {row['cvss_base_score']:.1f})"
        )

    # KEV
    if row["cisa_kev"]:
        reasons.append(
            "CISA KEV confirms known exploitation"
        )

    # EPSS
    if row["first_epss"] >= 0.7:
        reasons.append(
            f"High exploitation probability (EPSS {row['first_epss']:.2f})"
        )
    elif row["first_epss"] >= 0.4:
        reasons.append(
            f"Moderate exploitation probability (EPSS {row['first_epss']:.2f})"
        )

    # Identify strongest weighted contribution
    contributions = {
        "CVSS": row["cvss_contribution"],
        "CISA KEV": row["kev_contribution"],
        "EPSS": row["epss_contribution"]
    }

    strongest_signal = max(
        contributions,
        key=contributions.get
    )

    reasons.append(
        f"{strongest_signal} has the strongest influence "
        f"for this organisation"
    )

    return reasons