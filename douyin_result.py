"""Decode the result envelope returned by the official Douyin CLI."""


def inner(d):
    x = d.get("data")
    if not isinstance(x, dict):
        return {}
    if isinstance(x.get("result"), dict):
        x = x["result"]
    return x


def biz_ok(d):
    x = inner(d)
    return bool(d.get("ok")) and x.get("err_no", 0) in (0, None) and x.get("error_code", 0) in (0, None)


def body(d):
    x = inner(d)
    v = x.get("data")
    return v if isinstance(v, (dict, list)) else x


def err_text(d):
    e = d.get("error") or {}
    if e:
        return f"{e.get('code', '')} {str(e.get('message', ''))[:160]}".strip()
    x = inner(d)
    return f"{x.get('err_no')} {x.get('err_msg') or x.get('description') or ''}".strip()
