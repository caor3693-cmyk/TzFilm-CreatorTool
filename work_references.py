"""Recognize supported work identifiers and stored platform links."""

import re
from urllib.parse import parse_qs, urlsplit


def share_link(iid):
    return f"https://www.iesdouyin.com/share/video/{iid}/" if iid else ""



def https_only(u):
    u = str(u or "")
    return u if (u.startswith("https://") and len(u) <= 1000) else ""


NOTE_ID = re.compile(r"xhs-[a-f0-9]{24}")


def note_key(link):
    try:
        u = urlsplit(str(link))
        if u.scheme != "https" or u.netloc not in ("www.xiaohongshu.com", "xiaohongshu.com"):
            return None
        match = re.fullmatch(r"/(?:explore|note|search_result|discovery/item|user/profile/[^/]+)/([a-f0-9]{24})/?", u.path)
        return "xhs-" + match[1] if match else None
    except ValueError:
        return None


def signed_link(link):
    return bool(note_key(link) and parse_qs(urlsplit(link).query).get("xsec_token"))
