"""Read the Official Account draft box through the authorized WeChat API."""

import ctypes
import http.client
import ipaddress
import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from platform_bridge import BEIJING, BridgeError


class DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def windows_protect(payload, decrypt=False):
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(DataBlob)]
    transform.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(payload)
    source = DataBlob(len(payload), ctypes.addressof(buffer))
    output = DataBlob()
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def connection(path):
    if os.name == "nt" and path.is_file():
        try:
            data = json.loads(windows_protect(path.read_bytes(), decrypt=True))
            return data["appid"], data["secret"]
        except (OSError, ValueError, KeyError, TypeError):
            raise BridgeError(409, "无法读取本机保存的公众号凭据，请重新连接。", "weixin_setup") from None
    appid = os.environ.get("WECHAT_APP_ID", "").strip()
    secret = os.environ.get("WECHAT_APP_SECRET", "").strip()
    if appid and secret:
        return appid, secret
    raise BridgeError(409, "请先通过「连接公众号 API」授权读取草稿。", "weixin_setup")


def save_connection(path, appid, secret):
    if os.name != "nt":
        raise BridgeError(400, "此系统请用 WECHAT_APP_ID 和 WECHAT_APP_SECRET 配置公众号。")
    payload = windows_protect(json.dumps({"appid": appid, "secret": secret}).encode("utf-8"))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="weixin-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def api_post(path, data=None):
    request = http.client.HTTPSConnection("api.weixin.qq.com", timeout=20)
    try:
        request.request("GET" if data is None else "POST", path, None if data is None else json.dumps(data).encode("utf-8"),
                        {"Content-Type": "application/json; charset=utf-8"})
        response = request.getresponse()
        if response.status != 200:
            raise BridgeError(502, f"微信官方接口返回 HTTP {response.status}，请稍后重试。")
        data = json.loads(response.read(10 * 1024 * 1024))
    except (OSError, http.client.HTTPException, ValueError):
        raise BridgeError(502, "无法连接微信官方接口，请检查网络。") from None
    finally:
        request.close()
    if not isinstance(data, dict):
        raise BridgeError(502, "微信官方接口返回了无法识别的数据。")
    code = data.get("errcode", 0)
    if code:
        messages = {
            40013: "AppID 无效，请核对公众号基本配置。",
            40125: "AppSecret 无效，请核对所填凭据。",
            40164: "当前网络的公网 IP 未加入公众号的 API IP 白名单。",
            48001: "这个公众号未获该接口权限。",
            40001: "微信接口凭据失效，请重新连接公众号。",
            42001: "微信接口凭据已过期，请重新读取。",
            45009: "公众号 API 调用已达到平台限制，请稍后重试。",
        }
        number = str(code) if isinstance(code, int) else "未知"
        message = messages.get(code) if isinstance(code, int) else None
        if code == 40164 and isinstance(data.get("errmsg"), str):
            match = re.search(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", data["errmsg"])
            if match:
                try:
                    address = ipaddress.IPv4Address(match.group())
                    if address.is_global:
                        message = f"微信看到的公网 IP 是 {address}，请把它加入公众号的 API IP 白名单。"
                except ipaddress.AddressValueError:
                    pass
        raise BridgeError(502, f"{message or '微信官方接口拒绝了请求。'}（{number}）")
    return data


def access_token(appid, secret):
    token = api_post("/cgi-bin/stable_token", {
        "grant_type": "client_credential", "appid": appid, "secret": secret, "force_refresh": False,
    }).get("access_token")
    if not isinstance(token, str) or not token:
        raise BridgeError(502, "微信未返回接口调用凭据。")
    return token


def account_overview(appid, secret):
    token = access_token(appid, secret)
    suffix = "?" + urlencode({"access_token": token})
    metrics, errors = {}, {}
    for label, endpoint, body, fields in (
        ("永久素材", "/cgi-bin/material/get_materialcount", None,
         {"image_count": "图片素材", "video_count": "视频素材", "voice_count": "语音素材", "news_count": "图文素材"}),
        ("已发表内容", "/cgi-bin/freepublish/batchget", {"offset": 0, "count": 1, "no_content": 1}, {"total_count": "已发表内容"}),
    ):
        try:
            response = api_post(endpoint + suffix, body)
            metrics.update({name: response[key] for key, name in fields.items() if type(response.get(key)) is int})
        except BridgeError as exc:
            errors[label] = str(exc)
    end = datetime.now(BEIJING).date() - timedelta(days=1)
    period = {"begin_date": str(end), "end_date": str(end)}
    try:
        rows = api_post("/datacube/getusercumulate" + suffix, period).get("list") or []
        values = [r["cumulate_user"] for r in rows if r.get("ref_date") == str(end) and type(r.get("cumulate_user")) is int]
        if values:
            metrics["昨日累计关注"] = sum(values)
        else:
            errors["关注人数"] = "微信尚无昨日记录。"
    except BridgeError as exc:
        errors["关注人数"] = str(exc)
    try:
        report = api_post("/datacube/getbizsummary" + suffix, period)
        rows = report.get("list") or []
        values = next((row["detail"] for row in rows if isinstance(row, dict)
                       and row.get("ref_date") == str(end) and isinstance(row.get("detail"), dict)), {})
        fields = {"read_user": "昨日阅读人数", "share_user": "昨日分享人数", "comment_count": "昨日留言条数"}
        content = {name: values[key] for key, name in fields.items() if type(values.get(key)) is int}
        metrics.update(content)
        if not content:
            errors["阅读与分享"] = "微信未返回可展示的昨日汇总指标。"
    except BridgeError as exc:
        errors["阅读与分享"] = str(exc)
    return {"metrics": metrics, "errors": errors, "day": str(end)}


def read_drafts(appid, secret):
    token = access_token(appid, secret)
    # WeChat includes article titles under content.news_item. Keep only the
    # titles and update times after reading the response.
    payload = api_post("/cgi-bin/draft/batchget?" + urlencode({"access_token": token}),
                       {"offset": 0, "count": 10, "no_content": 0})
    if not isinstance(payload.get("item"), list):
        if payload.get("total_count") == 0:
            return {"items": [], "total": 0}
        raise BridgeError(502, "微信草稿列表的返回格式无法识别。")
    items = []
    for draft in payload["item"]:
        if not isinstance(draft, dict):
            raise BridgeError(502, "微信草稿列表的返回格式无法识别。")
        content = draft.get("content") or {}
        articles = content.get("news_item", []) if isinstance(content, dict) else []
        titles = [part["title"] for part in articles
                  if isinstance(part, dict) and isinstance(part.get("title"), str) and part["title"].strip()]
        timestamp = draft.get("update_time", 0)
        try:
            date = datetime.fromtimestamp(int(timestamp), BEIJING).strftime("%Y-%m-%d %H:%M") if timestamp else ""
        except (OSError, OverflowError, TypeError, ValueError):
            date = ""
        items.append({"Title": " / ".join(titles) or "微信未返回标题", "Time": date})
    total = payload.get("total_count")
    return {"items": items, "total": total if isinstance(total, int) else len(items)}


def connect_and_read(path, data):
    appid, secret = data.get("appid"), data.get("secret")
    if not isinstance(appid, str) or not re.fullmatch(r"wx[a-zA-Z0-9]{16}", appid.strip()):
        raise BridgeError(400, "请填写公众号的 AppID。")
    if not isinstance(secret, str) or not re.fullmatch(r"[a-zA-Z0-9]{32}", secret.strip()):
        raise BridgeError(400, "请填写公众号的 AppSecret。")
    result = read_drafts(appid.strip(), secret.strip())
    try:
        save_connection(path, appid.strip(), secret.strip())
    except OSError:
        raise BridgeError(500, "公众号读取成功，但本机无法保存连接凭据。") from None
    return result
