"""Normalize read-only Xiaohongshu search, note and discussion data for research."""
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

import platform_bridge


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


def number(value):
    if value is None or value == "":
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([万亿wW]?)\+?", str(value or "0").replace(",", "").strip())
    if match:
        return round(float(match[1]) * {"万": 10000, "亿": 100000000, "w": 10000, "W": 10000, "": 1}[match[2]])
    return None


def read(profile, action, *args):
    if not profile:
        raise platform_bridge.BridgeError(409, "先在平台接入里选择已登录小红书的桌面浏览器。")
    return platform_bridge.command([*platform_bridge.profile_args(profile), "xiaohongshu", action, *args, "-f", "json"],
                                   platform="xiaohongshu", timeout=150)


def search(profile, keyword, days, limit, sort="1", kind="all"):
    if keyword.startswith("-"):
        raise platform_bridge.BridgeError(400, "请输入关键词。")
    rows = read(profile, "search", keyword, "--limit=" + str(limit),
                "--sort=" + {"0": "comprehensive", "1": "most-liked", "2": "latest"}[sort],
                "--publish-time=" + {0: "anytime", 1: "day", 7: "week", 180: "half-year"}[days],
                "--note-type=" + {"all": "all", "video": "video", "image-text": "image"}[kind])
    result = {}
    for row in rows:
        link = row.get("url") or ""
        key = note_key(link)
        if key and key not in result:
            result[key] = {"id": key, "kind": "xhs", "title": row.get("title") or "", "author": row.get("author") or "",
                           "likes": number(row.get("likes")), "link": link, "cover": row.get("cover") or "",
                           "ctime": int(key[4:12], 16), "duration": None}
    return list(result.values())


def details(profile, link):
    if not signed_link(link):
        raise platform_bridge.BridgeError(422, "请从小红书网页版复制当前笔记的完整链接，或从选题库搜索结果选取。")
    return {r["field"]: r["value"] for r in read(profile, "note", link)}


def comments(profile, link):
    if not signed_link(link):
        raise platform_bridge.BridgeError(422, "笔记链接缺少访问参数，请重新搜索这篇笔记。")
    rows = read(profile, "comments", link, "--limit=50")
    result = []
    for i, row in enumerate(rows):
        text = row.get("text") or ""
        if text:
            key = hashlib.sha256(f"{i}|{row.get('userId')}|{text}".encode()).hexdigest()[:24]
            result.append({"cid": key, "text": text, "digg": number(row.get("likes")) or 0,
                           "ctime": 0, "nick": row.get("author") or "", "u": row.get("userId") or "", "replies": 0})
    return result
