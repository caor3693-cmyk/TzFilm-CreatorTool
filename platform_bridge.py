"""OpenCLI commands used by the local platform dashboard."""

import hashlib
import json
import secrets
import os
import re
import shutil
import subprocess
import threading
import tempfile
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path


SITES = {
    "douyin": "抖音创作者中心",
    "weixin": "微信公众号后台",
    "xiaohongshu": "小红书创作服务平台",
}
OPERATIONS = {
    "douyin": {"draft": "draft", "schedule": "publish"},
    "weixin": {"draft": "create-draft"},
    "xiaohongshu": {"draft": "publish", "publish": "publish"},
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
VIDEO_EXTS = {".mp4", ".mov"}
PHOTO_COVERS = {".jpg", ".jpeg", ".png"}
MAX_MEDIA = 1024 * 1024 * 1024
MAX_IMAGE = 32 * 1024 * 1024
MAX_METADATA = 128 * 1024
FIELD_LIMITS = {"douyin": (30, 1000), "weixin": (64, 12000), "xiaohongshu": (20, 1000)}
BEIJING = timezone(timedelta(hours=8))
_SUBMISSION_LOCK = threading.Lock()
DAEMON_LOCK = threading.Lock()
PROFILE_LOCKS = {}
BACKGROUND_WINDOWS = {}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class BridgeError(Exception):
    def __init__(self, status, message, reason=None):
        super().__init__(message)
        self.status = status
        self.reason = reason

    def payload(self):
        return {"message": str(self), "reason": self.reason}


def launcher():
    portable = Path(__file__).resolve().parent.parent / "tools" / "opencli"
    configured = os.environ.get("TZFILM_OPENCLI")
    installed = shutil.which("opencli")
    if configured:
        installed = shutil.which(configured) or configured
    elif (portable / "opencli.cmd").is_file() and os.name == "nt":
        installed = str(portable / "opencli.cmd")
    if not installed:
        raise BridgeError(503, "请先安装 OpenCLI，并将它加入 PATH。")

    executable = Path(installed).resolve()
    if os.name == "nt" and executable.suffix.lower() != ".exe":
        # Windows npm shims are batch files. Launch Node directly so text goes in
        # argv as data, including cmd metacharacters and multiline captions.
        if executable == portable / "opencli.cmd":
            entry = portable / "bin" / "node_modules" / "@jackwener" / "opencli" / "dist" / "src" / "main.js"
            nodes = sorted(portable.glob("runtime/node-*-win-*/node.exe"), reverse=True)
            node = nodes[0] if nodes else None
        else:
            entry = executable.parent / "node_modules" / "@jackwener" / "opencli" / "dist" / "src" / "main.js"
            node = shutil.which("node.exe")
        if node and entry.is_file():
            return [str(node), str(entry)]
        raise BridgeError(503, "找不到 OpenCLI 的 Node.js 入口，请检查本机安装。")
    return [str(executable)]


def command(args, *, timeout=75, write=False, platform=None, local_metrics=False, archive=False):
    try:
        base = launcher()
        installed = base
        profile = args[0].split("=", 1)[1] if args and args[0].startswith("--profile=") else None
        managed = os.name == "nt" and platform and profile and len(installed) == 2
        env = None
        if platform:
            env = {**os.environ, "OPENCLI_CLOSE_OWNED_TAB": "1", "OPENCLI_SITE_SESSION": "ephemeral",
                   "OPENCLI_SITE_SLOTS": ""}
            if not write:
                env["OPENCLI_WINDOW"] = "background"
            elif managed:
                # A user-confirmed submission may need a visible native control.
                env.setdefault("OPENCLI_WINDOW", "foreground")
        xhs_comments = "tzfilm-xiaohongshu" in args and not archive
        if local_metrics or archive or xhs_comments:
            if len(base) != 2:
                raise BridgeError(503, "抖音统计补充读取需要 Node.js 版 OpenCLI。")
            filename = "opencli_creator_archive.mjs" if archive else "opencli_douyin_metrics.mjs"
            if xhs_comments:
                filename = "opencli_xhs_comments.mjs"
            preload = Path(__file__).resolve().with_name(filename).as_uri()
            base = [base[0], "--import", preload, base[1]]
        elif write and platform == "douyin" and args[1:3] == ["douyin", "draft"] and len(base) == 2:
            preload = Path(__file__).resolve().with_name("opencli_douyin_upload.mjs").as_uri()
            base = [base[0], "--import", preload, base[1]]
        # An Edge adapter window only renders one active tab at a time.
        with PROFILE_LOCKS.setdefault(profile, threading.Lock()) if managed else nullcontext():
            if managed and not write:
                prepare_background_window(installed, profile, env)
            result = subprocess.run(
                [*base, *args], stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW, env=env,
            )
    except subprocess.TimeoutExpired:
        message = ("提交超时，请先去平台后台核对结果，再决定是否重试。" if write
                   else "读取超时，请保持浏览器打开后重试。")
        raise BridgeError(504, message) from None
    except OSError:
        raise BridgeError(503, "无法启动 OpenCLI，请检查本机安装。") from None
    try:
        reply = json.loads(result.stdout)
    except ValueError:
        reply = {}
    if isinstance(reply, dict) and not result.returncode and reply.get("ok") is True:
        return reply.get("data")

    error = reply.get("error", {}) if isinstance(reply, dict) else {}
    code = error.get("code") if isinstance(error, dict) else None
    detail = str(error.get("message", "")) if isinstance(error, dict) else ""
    if "tzfilm-douyin" in args and "search" in args:
        for reason in ("请先在已连接的桌面浏览器完成抖音搜索验证。", "抖音搜索结果未加载，请核对网页登录和验证状态。",
                       "当前搜索页未提供所选筛选条件。", "抖音没有显示所选筛选条件。", "未确认抖音已按所选条件更新结果。"):
            if reason in detail:
                raise BridgeError(422, reason)
    if platform == "xiaohongshu" and "xiaohongshu" in args:
        if code == "AUTH_REQUIRED" or "login_wall" in detail:
            raise BridgeError(401, "请在采集浏览器登录小红书网页版 www.xiaohongshu.com，再返回看台重试。")
        if code == "SECURITY_BLOCK" or "security_block" in detail:
            raise BridgeError(429, "小红书要求在网页版验证，请完成后再试。")
        if code == "EMPTY_RESULT":
            return []
        if "filter" in detail.lower():
            raise BridgeError(422, "小红书搜索未能应用所选筛选条件，请稍后重试。")
    if "tzfilm-xiaohongshu" in args:
        for reason in ("请在 Edge 登录小红书网页版。", "当前账号的笔记页未找到这条笔记。", "小红书要求验证登录或访问状态。",
                       "小红书评论页尚未读到末尾。", "回复框没有显示指定收件人。", "小红书没有打开指定笔记。"):
            if reason in detail:
                raise BridgeError(422, reason)
    if "Creating browser windows from extensions is not supported in Owl" in detail:
        raise BridgeError(503, "侧边栏浏览器已连接，但无法打开平台操作窗口。请在桌面 Edge 或 Chrome 中启用 OpenCLI，再切换浏览器。",
                          "unsupported_browser")
    if code == "BROWSER_CONNECT":
        raise BridgeError(503, "OpenCLI 未连上所选浏览器。请检查扩展和浏览器连接。")
    if code == "AUTH_REQUIRED" and platform:
        raise BridgeError(401, f"请在连接 OpenCLI 的浏览器中登录{SITES[platform]}。")
    if code == "EMPTY_RESULT" and platform in ("weixin", "xiaohongshu"):
        raise BridgeError(422, f"OpenCLI 未读到列表。请到{SITES[platform]}核对登录状态和列表内容。")
    if write and platform == "douyin" and "-32000" in detail and "Not allowed" in detail:
        raise BridgeError(502, "抖音草稿流程中的浏览器操作被拒绝。请先到抖音后台核对草稿，再按需要手动保存。")
    message = ("OpenCLI 未确认提交结果。请先到平台后台核对，再决定是否重试。" if write
               else "OpenCLI 读取失败，请在平台后台核对当前登录状态。")
    raise BridgeError(502, message)


def prepare_background_window(base, profile, env):
    helper = str(Path(__file__).with_name("opencli_background.mjs"))
    port = env.get("DY_DASH_PORT", "8790")
    previous = BACKGROUND_WINDOWS.get(profile, "")
    result = subprocess.run([base[0], helper, base[1], profile, port, previous],
                            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                            timeout=30, creationflags=NO_WINDOW, env=env)
    window_id = result.stdout.strip()
    if result.returncode or not window_id.isdecimal():
        raise BridgeError(503, "后台采集窗口未就绪，请确认所选浏览器已连接，并将工作台采集专窗留给后台同步。")
    BACKGROUND_WINDOWS[profile] = window_id


def profiles():
    with DAEMON_LOCK:
        status = command(["profile", "list"], timeout=10)
        if isinstance(status, dict) and not status.get("daemonRunning"):
            command(["daemon", "restart"], timeout=12)
            status = command(["profile", "list"], timeout=10)
    if not isinstance(status, dict) or not isinstance(status.get("profiles"), list):
        raise BridgeError(502, "OpenCLI 返回了无法识别的连接信息。")
    profiles = [
        {"id": entry["contextId"], "name": entry.get("alias") or f"浏览器 {number}",
         "default": entry.get("default") is True}
        for number, entry in enumerate(status["profiles"], 1)
        if isinstance(entry, dict) and entry.get("connected") is True and isinstance(entry.get("contextId"), str)
    ]
    return {"running": status.get("daemonRunning") is True, "profiles": profiles}


def profile_args(profile):
    if not profile:
        return []
    if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", profile):
        raise BridgeError(400, "请选择已连接的浏览器。")
    return ["--profile=" + profile]


def read_archive(platform, profile):
    if platform not in ("douyin", "xiaohongshu"):
        raise BridgeError(400, "请选择要读取的平台。")
    args = [*profile_args(profile), "tzfilm-" + platform, "archive", "-f", "json"]
    result = command(args, timeout=160, platform=platform, archive=True)
    if (not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict)
            or not isinstance(result[0].get("items"), list)):
        raise BridgeError(502, "平台未返回完整作品列表，保留上次同步的数据。")
    return result[0]


def submission_metadata(data, *, preview=False):
    if not isinstance(data, dict):
        raise BridgeError(400, "投稿内容格式不正确。")
    platform, operation = data.get("platform"), data.get("operation")
    if not isinstance(platform, str) or not isinstance(operation, str) or operation not in OPERATIONS.get(platform, {}):
        raise BridgeError(400, "请选择平台支持的投稿操作。")
    if not data.get("profile") or (not preview and data.get("confirmed") is not True):
        raise BridgeError(400, "请选好浏览器并确认投稿。")
    profile_args(data["profile"])
    title, content = data.get("title"), data.get("content")
    title_limit, content_limit = FIELD_LIMITS[platform]
    if not isinstance(title, str) or not 1 <= js_length(title.strip()) <= title_limit or "\x00" in title:
        raise BridgeError(400, f"标题应为 1 至 {title_limit} 字。")
    if not isinstance(content, str) or js_length(content) > content_limit or "\x00" in content:
        raise BridgeError(400, f"正文不能超过 {content_limit} 字。")
    if platform != "douyin" and not content.strip():
        raise BridgeError(400, "请填写正文。")
    if platform == "douyin":
        if data.get("visibility") not in ("public", "friends", "private"):
            raise BridgeError(400, "请选择抖音可见范围。")
        if operation == "schedule":
            scheduled_time(data.get("schedule"))
    if platform == "xiaohongshu":
        topics = data.get("topics", "")
        if not isinstance(topics, str) or len(topics) > 200 or "\x00" in topics:
            raise BridgeError(400, "话题长度不能超过 200 字。")

    files = data.get("files")
    if not isinstance(files, list) or len(files) > 9:
        raise BridgeError(400, "请选择当前平台支持的素材。")
    if platform == "douyin":
        expected = ["video", "cover"] if len(files) == 2 else ["video"]
    elif platform == "weixin":
        expected = ["cover"] if files else []
    else:
        expected = ["image"] * max(len(files), 1)
    if len(files) != len(expected):
        raise BridgeError(400, "请按要求添加视频、封面或图文配图。")
    for entry, kind in zip(files, expected):
        if not isinstance(entry, dict) or entry.get("kind") != kind:
            raise BridgeError(400, "素材类型不正确。")
        ext, size = entry.get("ext"), entry.get("size")
        allowed = VIDEO_EXTS if kind == "video" else PHOTO_COVERS if kind == "cover" else IMAGE_EXTS
        if not isinstance(ext, str) or ext not in allowed or type(size) is not int or size <= 0:
            raise BridgeError(400, "素材为空或格式不受支持。")
        if size > (MAX_MEDIA if kind == "video" else MAX_IMAGE):
            raise BridgeError(413, "单个视频最多 1 GB，单张图片最多 32 MB。")
    return files


def preview_submission(data):
    files = submission_metadata(data, preview=True)
    platform, operation = data["platform"], data["operation"]
    if operation == "schedule":
        when = scheduled_time(data["schedule"])
        action = f"北京时间 {when:%Y-%m-%d %H:%M} 定时发布"
    else:
        action = "保存草稿" if operation == "draft" else "提交发布"
    return {"message": f"预检通过。{SITES[platform]} · {action} · {len(files)} 个素材。本次只检查表单。"}


def js_length(value):
    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def scheduled_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
        raise BridgeError(400, "请选择北京时间。")
    try:
        when = datetime.fromisoformat(value).replace(tzinfo=BEIJING)
    except ValueError:
        raise BridgeError(400, "请选择有效的北京时间。") from None
    delta = when - datetime.now(BEIJING)
    if not timedelta(hours=2) <= delta <= timedelta(days=14):
        raise BridgeError(400, "定时发布时间须在 2 小时至 14 天后，请给素材上传留出时间。")
    return when


def _topics(data):
    words = (item.strip().lstrip("#").strip() for item in re.split(r"[,，]", data.get("topics", "")))
    return ",".join(filter(None, words))


def _submission_identity(data, files):
    # Hash only what will be sent. Form-only fields and an old hidden schedule don't change the post.
    identity = {k: data[k] for k in ("profile", "platform", "operation", "content")}
    identity["title"] = data["title"].strip()
    identity["files"] = [(f["kind"], f["size"]) for f in files]
    if data["platform"] == "douyin":
        identity["visibility"] = data["visibility"]
        if data["operation"] == "schedule":
            identity["schedule"] = data["schedule"]
    elif data["platform"] == "xiaohongshu":
        identity["topics"] = _topics(data)
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode())


def submit(data, paths):
    platform, operation = data["platform"], data["operation"]
    title, content = data["title"].strip(), data["content"]
    args = [*profile_args(data["profile"]), platform, OPERATIONS[platform][operation],
            "-f", "json", "--title=" + title]
    when = None
    if platform == "douyin":
        args.extend(["--caption=" + content, "--visibility=" + data["visibility"]])
        if len(paths) == 2:
            args.append("--cover=" + paths[1])
        if operation == "schedule":
            when = scheduled_time(data["schedule"])
            args.append("--schedule=" + when.isoformat())
        args.extend(["--", paths[0]])
    elif platform == "weixin":
        if paths:
            args.append("--cover-image=" + paths[0])
        args.extend(["--", content])
    else:
        args.append("--images=" + ",".join(paths))
        topics = _topics(data)
        if topics:
            args.append("--topics=" + topics)
        if operation == "draft":
            args.append("--draft=true")
        args.extend(["--", content])
    if os.name == "nt" and js_length(subprocess.list2cmdline([*launcher(), *args])) > 32000:
        raise BridgeError(400, "正文超出 Windows 命令长度，请缩短后重试。")
    rows = command(args, timeout=420, write=True, platform=platform)
    row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    status = str(row.get("status", "")).removeprefix("✅").strip()
    if when and re.fullmatch(r"[0-9]{16,20}", str(row.get("aweme_id", ""))):
        return {"message": f"抖音已确认定时提交，预计北京时间 {when:%Y-%m-%d %H:%M}。",
                "url": f"https://www.douyin.com/video/{row['aweme_id']}"}
    if operation == "draft" and (status in ("draft saved", "暂存成功", "草稿已保存") or status.startswith("草稿已保存，")):
        return {"message": f"OpenCLI 已报告草稿保存，可到{SITES[platform]}查看。"}
    if platform == "xiaohongshu" and operation == "publish" and status == "发布成功":
        return {"message": "OpenCLI 已报告投稿成功，请在小红书创作服务平台查看审核和发布状态。"}
    raise BridgeError(502, "OpenCLI 没有返回可确认的回执。请先到平台后台核对，再决定是否重试。")


def _submit_once(data_dir, data, paths, digest):
    """Keep a durable pending marker before handing control to a platform."""
    directory = Path(data_dir) / "pending-submissions"
    directory.mkdir(exist_ok=True)
    marker = directory / (digest + ".pending")
    retry = data.pop("retry_of", None)
    if marker.exists():
        prior = marker.read_text(encoding="ascii")
        if not prior or retry != prior:
            return 409, {"reason": "receipt_unknown", "retry_of": prior,
                         "message": "上次相同投稿的结果未确认。请到平台后台核对，确认未提交后再试。"}
    elif retry is not None:
        return 409, {"message": "投稿内容或处理状态已变化，请重新预检。"}
    attempt = secrets.token_hex(16)
    # Use a complete staging file even when rotating the id on an acknowledged retry.
    staged = Path(paths[0]).parent if paths else directory
    temp = staged / (attempt + ".tmp")
    temp.write_text(attempt, encoding="ascii")
    temp.replace(marker)
    try:
        result = submit(data, paths)
    except BridgeError as exc:
        if exc.status in (502, 504):
            return exc.status, {"message": str(exc), "reason": "receipt_unknown", "retry_of": attempt}
        marker.unlink(missing_ok=True)
        raise
    marker.unlink(missing_ok=True)
    return result


def receive_submission(data_dir, stream, connection, total, content_type):
    """Validate and stage the confirmed upload, then pass it to the platform once."""
    if total > 4 + MAX_METADATA + MAX_MEDIA + 9 * MAX_IMAGE:
        return 413, {"message": "投稿素材过大。"}
    if total < 4 or content_type != "application/octet-stream":
        return 400, {"message": "投稿内容格式不正确。"}
    if not _SUBMISSION_LOCK.acquire(blocking=False):
        return 409, {"message": "另一条投稿还在处理，请等它结束。"}
    previous_timeout = connection.gettimeout()
    try:
        # Four bytes for the UTF-8 JSON length, then metadata and raw files.
        connection.settimeout(30)
        header_size = int.from_bytes(stream.read(4), "big")
        if not 0 < header_size <= min(total - 4, MAX_METADATA):
            return 400, {"message": "投稿内容格式不正确。"}
        data = json.loads(stream.read(header_size))
        files = submission_metadata(data)
        digest = _submission_identity(data, files)
        if sum(file["size"] for file in files) != total - 4 - header_size:
            return 400, {"message": "素材长度不正确。"}
        with tempfile.TemporaryDirectory(prefix="opencli-upload-", dir=data_dir) as folder:
            paths = []
            for index, file in enumerate(files, 1):
                path = os.path.join(folder, f"{file['kind']}-{index}{file['ext']}")
                remaining = file["size"]
                with open(path, "wb") as output:
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            return 400, {"message": "素材传输已中断，请重新选择文件。"}
                        output.write(chunk)
                        digest.update(chunk)
                        remaining -= len(chunk)
                paths.append(path)
            connection.settimeout(previous_timeout)
            return _submit_once(data_dir, data, paths, digest.hexdigest())
    except BridgeError as error:
        return error.status, error.payload()
    except ValueError:
        return 400, {"message": "投稿内容格式不正确。"}
    except TimeoutError:
        return 408, {"message": "素材传输超时，请重试。"}
    except OSError:
        return 500, {"message": "本机无法暂存素材，请检查磁盘空间和工作台目录权限。"}
    finally:
        connection.settimeout(previous_timeout)
        _SUBMISSION_LOCK.release()
