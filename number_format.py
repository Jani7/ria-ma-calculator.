"""Small, UI-independent helpers for whole-dollar and whole-count inputs."""


def parse_number(raw, default=None):
    """Parse the existing whole-number input syntax without raising on junk."""
    try:
        return int(float(str(raw).replace(",", "").replace("$", "").replace(" ", "").strip()))
    except (TypeError, ValueError, OverflowError):
        return default


def format_number(raw, kind="currency", default=None):
    """Return a whole number with separators, or *default* if it is invalid."""
    value = parse_number(raw, None)
    if value is None:
        return default
    return f"{value:,}"


def format_dollar_full(value):
    """Whole dollars with separators and the sign before the dollar sign."""
    return f"{'-' if value < 0 else ''}${abs(value):,.0f}"
