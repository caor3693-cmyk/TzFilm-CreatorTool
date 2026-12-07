"""Shared conversions for user input and adapter responses."""


def to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def cut(text, n):
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n] + "…"
