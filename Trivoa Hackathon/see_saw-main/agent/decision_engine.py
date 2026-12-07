from agent.action_policy import ALLOWED_ACTIONS, validate_action


def evaluate_recommendation(report: dict):
    """Evaluate a report's recommended action using the unified action policy."""
    return validate_action(report)


__all__ = ["ALLOWED_ACTIONS", "evaluate_recommendation"]
