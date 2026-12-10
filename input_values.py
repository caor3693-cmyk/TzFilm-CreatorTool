"""Shared conversions for user input and adapter responses."""

import re


def to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def cut(text, n):
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n] + "…"

def fmt_wan(n):
    if n is None:
        return "—"
    if n >= 10000:
        return f"{n / 10000:.1f}".rstrip("0").rstrip(".") + " 万"
    return str(n)

def share_link(iid):
    return f"https://www.iesdouyin.com/share/video/{iid}/" if iid else ""



def https_only(u):
    u = str(u or "")
    return u if (u.startswith("https://") and len(u) <= 1000) else ""


def compact_count(value):
    if value is None or value == "":
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([万亿wW]?)\+?", str(value or "0").replace(",", "").strip())
    if match:
        return round(float(match[1]) * {"万": 10000, "亿": 100000000, "w": 10000, "W": 10000, "": 1}[match[2]])
    return None
