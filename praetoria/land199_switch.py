"""Land 1.99 rule switch shared by first-party consumers."""

import os


def active() -> bool:
    return os.environ.get("CERES_LAND199", "").strip().lower() in {"1", "true"}
