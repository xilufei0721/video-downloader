#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视频下载器 —— 本地网页界面后端
=====================================================
把 BBDown（哔哩哔哩专用）和 yt-dlp（通用视频站）包装成一个
方便点击使用的网页界面。

只使用 Python 标准库，不需要 pip 安装任何东西。

启动方式：由「启动下载器.bat」拉起，一般不用手动运行。
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import shlex
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from download_history import DownloadHistory

# ---------------------------------------------------------------- 路径常量

ASSET_DIR = Path(__file__).resolve().parent
PORTABLE = getattr(sys, "frozen", False)
ROOT_DIR = Path(sys.executable).resolve().parent if PORTABLE else ASSET_DIR.parent
APP_DIR = ROOT_DIR / "data" if PORTABLE else ASSET_DIR
UI_DIR = ASSET_DIR / "ui"
CONFIG_PATH = APP_DIR / "app.json"
LOG_DIR = APP_DIR / "日志"
SERVER_LOG = LOG_DIR / "server.log"
HISTORY = DownloadHistory(APP_DIR / "download-history.sqlite3")
DEFAULT_DOWNLOAD_DIR = ROOT_DIR / "下载的文件"
DEFAULT_PORT = 8791

IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0

# BBDown 输出 UTF-8；yt-dlp 输出系统代码页（中文 Windows 是 GBK）——实测结论
BB_ENCODING = "utf-8"
YT_ENCODING = "gbk" if IS_WINDOWS else "utf-8"

VIDEO_EXTS = {".mp4", ".mkv", ".flv", ".m4a", ".mp3", ".aac", ".wav",
              ".flac", ".ts", ".mov", ".webm", ".avi", ".wmv", ".m4v"}

# ---------------------------------------------------------------- 全局日志


def setup_file_logging():
    """pythonw 启动时没有控制台，把输出写到日志文件，避免 print 报错。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None or sys.stderr is None:
            f = open(SERVER_LOG, "a", encoding="utf-8", buffering=1)
            sys.stdout = f
            sys.stderr = f
    except Exception:
        pass


def log(msg: str):
    try:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
    except Exception:
        pass


# ---------------------------------------------------------------- 配置


def load_config() -> dict:
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


CONFIG = load_config()


def save_config():
    try:
        CONFIG_PATH.write_text(
            json.dumps(CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        log("保存配置失败: " + traceback.format_exc())


def _clean_dir(value, fallback=None) -> str:
    """清洗保存目录：空值或含替换字符（编码损坏）时回退到默认目录，
    避免乱码路径被写进配置、又生成乱码文件夹。"""
    text = str(value or "").strip()
    if not text or "\ufffd" in text:
        return str(fallback or DEFAULT_DOWNLOAD_DIR)
    return text


def _repair_damaged_paths():
    """历史版本的配置可能用错编码写入了中文路径（变成「锟斤拷」这类替换字符），
    这种路径没法用，检测到就回退到默认下载目录。"""
    changed = False

    def damaged(value):
        return isinstance(value, str) and "\ufffd" in value

    if damaged(CONFIG.get("download_dir")):
        CONFIG["download_dir"] = str(DEFAULT_DOWNLOAD_DIR)
        changed = True
    options = CONFIG.get("options")
    if isinstance(options, dict):
        for key in ("bbdown", "ytdlp", "anich", "silver"):
            block = options.get(key)
            if isinstance(block, dict) and damaged(block.get("dir")):
                block["dir"] = str(DEFAULT_DOWNLOAD_DIR)
                changed = True
    if changed:
        save_config()
        log("配置里的保存路径编码已损坏，已回退到默认下载目录")


_repair_damaged_paths()


# ---------------------------------------------------------------- 工具探测


def _candidates(kind: str):
    """按优先级给出候选路径。"""
    if PORTABLE:
        name = {"bbdown": "BBDown.exe", "ytdlp": "yt-dlp.exe", "ffmpeg": "ffmpeg.exe"}[kind]
        return [ROOT_DIR / "tools" / name]
    if kind == "bbdown":
        return [
            CONFIG.get("bbdown"),
            r"D:\BBDown\BBDown.exe",
            r"D:\BBDown.exe",
            r"C:\BBDown\BBDown.exe",
            str(ROOT_DIR / "BBDown.exe"),
            shutil.which("BBDown"),
            shutil.which("BBDown.exe"),
        ]
    if kind == "ytdlp":
        return [
            CONFIG.get("ytdlp"),
            r"D:\ytdlp\yt-dlp.exe",
            r"D:\yt-dlp\yt-dlp.exe",
            str(ROOT_DIR / "yt-dlp.exe"),
            shutil.which("yt-dlp"),
            shutil.which("yt-dlp.exe"),
            shutil.which("ytdlp"),
        ]
    if kind == "ffmpeg":
        return [
            CONFIG.get("ffmpeg"),
            r"D:\ytdlp\ffmpeg.exe",
            r"D:\ffmpeg\bin\ffmpeg.exe",
            shutil.which("ffmpeg"),
            shutil.which("ffmpeg.exe"),
        ]
    return []


def find_tool(kind: str):
    for p in _candidates(kind):
        if not p:
            continue
        try:
            path = Path(p)
            if path.is_file():
                return path
        except OSError:
            continue
    return None


BB_DOWN = find_tool("bbdown")
YT_DLP = find_tool("ytdlp")
FFMPEG = find_tool("ffmpeg")

TOOL_VERSIONS: dict = {}


def decode_any(raw: bytes) -> str:
    """按 UTF-8 / GBK 依次尝试解码，两个工具的输出来源编码不一致。"""
    if not raw:
        return ""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def decode_chunk(raw: bytes):
    """逐行解码子进程输出。

    实测：BBDown 在 -info 时输出 UTF-8、实际下载时输出 GBK；yt-dlp 输出系统
    代码页。所以不能固定单一编码，这里按行自动判断。
    """
    raw = raw.rstrip(b"\r\n")
    if not raw:
        return []
    text = decode_any(raw)
    return [p for p in text.replace("\r", "\n").split("\n") if p.strip()]


def tool_version(kind: str):
    if kind in TOOL_VERSIONS:
        return TOOL_VERSIONS[kind]
    exe = {"bbdown": BB_DOWN, "ytdlp": YT_DLP, "ffmpeg": FFMPEG}.get(kind)
    ver = ""
    if exe:
        try:
            # BBDown 的 --version 不输出内容，版本号在 --help 里（且是 GBK 编码）
            args = ["--help"] if kind == "bbdown" else ["--version"]
            proc = subprocess.run(
                [str(exe)] + args, capture_output=True, timeout=20,
                stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
            out = decode_any((proc.stdout or b"") + (proc.stderr or b""))
            if kind == "bbdown":
                m = re.search(r"BBDown\s+version\s+([\d.]+)", out, re.I)
                if not m:
                    m = re.search(r"version\s+([\d.]+)", out, re.I)
                ver = m.group(1) if m else ""
            elif kind == "ytdlp":
                m = re.search(r"^\d{4}\.\d{2}\.\d{2}", out, re.M)
                ver = m.group(0) if m else ""
            else:
                m = re.search(r"ffmpeg version (\S+)", out)
                ver = m.group(1) if m else ""
        except Exception:
            ver = ""
    TOOL_VERSIONS[kind] = ver
    return ver


# ---------------------------------------------------------------- BBDown 登录态


def bbdown_dir() -> Path:
    if BB_DOWN:
        return BB_DOWN.parent
    if PORTABLE:
        return ROOT_DIR / "tools"
    return Path(r"D:\BBDown")


def bbdown_data_paths():
    d = bbdown_dir()
    return [d / "BBDown.data", APP_DIR / "BBDown.data"]


def bbdown_tv_data() -> Path:
    """TV 端登录凭证（扫码登录 TV 接口时生成）。"""
    return bbdown_dir() / "BBDownTV.data"


BB_LOGIN_COMMANDS = {"tv": "logintv", "web": "login"}
BB_LOGIN_LABELS = {"tv": "TV", "web": "网页"}


def bbdown_credential_signature(mode: str):
    """Only recognize credentials that the installed BBDown actually loads."""
    path = bbdown_tv_data() if mode == "tv" else bbdown_dir() / "BBDown.data"
    try:
        with path.open(encoding="utf-8-sig", errors="ignore") as file:
            content = file.read(16384)
            info = os.fstat(file.fileno())
    except OSError:
        return None
    pattern = (r"^access_token=([A-Za-z0-9_-]{16,})\s*$" if mode == "tv"
               else r"(?:^|[;\r\n])\s*SESSDATA=([^;\s]{12,})(?=\s*(?:;|$))")
    if re.search(pattern, content):
        return info.st_mtime_ns, info.st_size
    return None


def bbdown_login_mode():
    return next((mode for mode in BB_LOGIN_COMMANDS if bbdown_credential_signature(mode)), None)


def bbdown_logged_in() -> bool:
    return bbdown_login_mode() is not None


def login_token_hint() -> str:
    """登录数据文件的路径，便于排查。"""
    if bbdown_login_mode() == "tv":
        return str(bbdown_tv_data())
    return str(bbdown_dir() / "BBDown.data")


# ---------------------------------------------------------------- AniCh 番剧
#
# AniCh 是一个第三方番剧聚合 App，这里直接对接它的公开接口（protobuf 协议），
# 把原 AniChDownloader.exe 的能力搬到网页上：搜索番剧 → 看剧集 → 解析线路 → 下载。
# 接口有多个备用节点，请求时自动轮换；返回的播放地址做过 base64 混淆，
# 必须先解码才能拿到真正的 http(s) 地址。

ANICH_BASE_URLS = [
    "https://anich.sends.eu.org",
    "https://api.500403.xyz",
    "https://ani.emmmm.eu.org",
    "https://api.emmmm.eu.org.cdn.cloudflare.net",
    "https://api.emmmm.eu.org",
]
ANICH_UA = "cx.xs.open Android 1.0.0"                     # 接口要求的 App UA
ANICH_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
ANICH_TIMEOUT = 10

# 接口结果缓存：同一个关键词 / 同一部番剧短时间内不重复请求，来回点击才不会卡
ANICH_CACHE: dict = {}
ANICH_CACHE_TTL = 300
ANICH_CACHE_MAX = 400
ANICH_CACHE_LOCK = threading.Lock()

# 接口可用状态（后台线程定时探测，网页只读这个缓存，不会因为探测卡住页面）
ANICH_STATUS = {"ok": None, "version": "检测中", "api": ANICH_BASE_URLS[0],
                "checked": False, "error": ""}


# ---------------- protobuf 最小解码 ----------------
# AniCh 接口返回的是 protobuf 二进制（不是 JSON），这里只需要读字段，不需要装完整库。

def _pb_varint(buf, pos):
    """读一个 varint（可变长整数）。"""
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("varint 被截断")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def _pb_len_delimited(buf, pos):
    """读一个「长度 + 内容」字段（字符串 / 嵌套消息）。"""
    length, pos = _pb_varint(buf, pos)
    end = pos + length
    if end > len(buf):
        raise ValueError("长度字段被截断")
    return buf[pos:end], end


def _pb_decode(buf):
    """把 protobuf 字节流解成 {字段号: [(wire_type, 值), ...]}。"""
    fields = {}
    pos = 0
    while pos < len(buf):
        key, pos = _pb_varint(buf, pos)
        field_num = key >> 3
        wire_type = key & 7
        if wire_type == 0:
            value, pos = _pb_varint(buf, pos)
        elif wire_type == 1:
            value = buf[pos:pos + 8]
            pos += 8
        elif wire_type == 2:
            value, pos = _pb_len_delimited(buf, pos)
        elif wire_type == 5:
            value = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"不支持的 wire type: {wire_type}")
        fields.setdefault(field_num, []).append((wire_type, value))
    return fields


def _pb_first(fields, num, default=None):
    """取字段第一个值，按 wire type 自动转 int / float / str。"""
    entries = fields.get(num)
    if not entries:
        return default
    wire_type, value = entries[0]
    if wire_type == 0:
        return value
    if wire_type == 1:
        return struct.unpack("<d", value)[0]
    if wire_type == 5:
        return struct.unpack("<f", value)[0]
    if wire_type == 2:
        return value.decode("utf-8", "replace")
    return default


def _pb_bool(fields, num, default=None):
    entries = fields.get(num)
    if not entries:
        return default
    return bool(entries[0][1])


def anich_deobfuscate(value):
    """AniCh 新版会把播放地址做混淆：在标准 base64 里插入 'A0'。
    先去掉 'A0' 再解码，解出来以 http 开头才采用，否则原样返回。"""
    if not isinstance(value, str) or not value:
        return value
    candidates = []
    fixed = value.replace("A0", "0")
    if fixed != value:
        candidates.append(fixed)
    candidates.append(value)
    for candidate in candidates:
        try:
            text = base64.b64decode(candidate + "=" * (-len(candidate) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if re.match(r"^https?://", text.strip()):
            return text.strip()
    return value


# ---------------- 消息解析 ----------------
# 字段号来自 AniCh 的 protobuf 定义；解析尽量宽容，字段变动时不至于直接崩。

_ANICH_VOD_KEYS = ("url", "sort", "type", "caption", "title")
_ANICH_LIST_KEYS = ("id", "title", "episode", "episodes_total", "status", "date", "image", "tagline")
_ANICH_EP_KEYS = ("status", "sort", "airdate", "duration", "sites", "rating", "image", "title", "overview")


def _anich_parse_vod_item(buf):
    # 1=url(混淆base64) 2=sort 4=caption 5=type 8=title
    fields = _pb_decode(buf)
    return {
        "url": anich_deobfuscate(_pb_first(fields, 1)),
        "sort": _pb_first(fields, 2),
        "type": _pb_first(fields, 5),
        "caption": _pb_first(fields, 4),
        "title": _pb_first(fields, 8),
    }


def _anich_parse_list_item(buf):
    # 1=id 2=title 3=episode 4=episodes_total 5=status 6=date(double) 7=image 8=tagline
    fields = _pb_decode(buf)
    return {
        "id": _pb_first(fields, 1),
        "title": _pb_first(fields, 2),
        "episode": _pb_first(fields, 3),
        "episodes_total": _pb_first(fields, 4),
        "status": _pb_first(fields, 5),
        "date": _pb_first(fields, 6),
        "image": _pb_first(fields, 7),
        "tagline": _pb_first(fields, 8),
    }


def _anich_parse_site(buf):
    fields = _pb_decode(buf)
    return {"site": _pb_first(fields, 1), "id": _pb_first(fields, 2)}


def _anich_parse_episode(buf):
    # 1=status 2=sort 3=airdate 4=duration 5=sites(重复) 6=rating 7=image 8=title 9=overview
    fields = _pb_decode(buf)
    return {
        "status": _pb_bool(fields, 1),
        "sort": _pb_first(fields, 2),
        "airdate": _pb_first(fields, 3),
        "duration": _pb_first(fields, 4),
        "sites": [_anich_parse_site(v) for wt, v in fields.get(5, []) if wt == 2],
        "rating": _pb_first(fields, 6),
        "image": _pb_first(fields, 7),
        "title": _pb_first(fields, 8),
        "overview": _pb_first(fields, 9),
    }


def _anich_extract(fields, parser, known_keys):
    """从 repeated 字段里提取条目；优先字段 1，取不到再宽容地扫其它嵌套字段。"""
    def take(num):
        out = []
        for wire_type, value in fields.get(num, []):
            if wire_type != 2:
                continue
            try:
                item = parser(value)
            except Exception:
                continue
            if item and any(item.get(k) is not None for k in known_keys):
                out.append(item)
        return out

    items = take(1)
    if not items:
        for num in sorted(fields):
            if num != 1:
                items.extend(take(num))
    return items


def _anich_parse_bangumi_list(buf):
    fields = _pb_decode(buf)
    return (_anich_extract(fields, _anich_parse_list_item, _ANICH_LIST_KEYS),
            _pb_first(fields, 2), _pb_first(fields, 3))


def _anich_parse_episode_list(buf):
    return _anich_extract(_pb_decode(buf), _anich_parse_episode, _ANICH_EP_KEYS)


def _anich_parse_vod(buf):
    raw = buf
    if raw[:1] == b"[":
        try:
            arr = json.loads(raw.decode("utf-8", "replace"))
            raw = bytes(int(x) & 0xFF for x in arr)
        except Exception:
            pass
    return _anich_extract(_pb_decode(raw), _anich_parse_vod_item, _ANICH_VOD_KEYS)


# ---------------- 网络请求 ----------------

# 关掉梯子后，Windows 的「系统代理」常常还指向 127.0.0.1:7890 这类已经没人监听的端口。
# urllib 默认会继续走这个代理，于是所有请求都报「连接失败」。所以发请求前先确认代理端口
# 还能连上：连不上就绕过代理直连；代理可用但请求失败时，也再直连试一次。
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_PROXY_CHECK_LOCK = threading.Lock()
_PROXY_CHECK = {"key": "", "at": 0.0, "ready": True}


def _active_proxy_url():
    """返回当前 https 请求会使用的代理地址；没有配置代理时返回空字符串。"""
    proxies = urllib.request.getproxies()
    for name in ("https", "http", "all"):
        value = proxies.get(name)
        if value:
            return value if "://" in value else "http://" + value
    return ""


def _proxy_port_open(proxy_url, timeout=0.6):
    """只连一下代理端口，判断代理软件（梯子）是否还在运行。"""
    try:
        parsed = urllib.parse.urlsplit(proxy_url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not host:
            return True
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def system_proxy_ready():
    """系统代理是否还能用；没配代理时算可用（此时本来就直接连）。结果缓存 3 秒。"""
    proxy = _active_proxy_url()
    if not proxy:
        return True
    now = time.time()
    with _PROXY_CHECK_LOCK:
        if _PROXY_CHECK["key"] == proxy and now - _PROXY_CHECK["at"] < 3:
            return _PROXY_CHECK["ready"]
    ready = _proxy_port_open(proxy)
    with _PROXY_CHECK_LOCK:
        _PROXY_CHECK.update({"key": proxy, "at": now, "ready": ready})
    return ready


def _urlopen_with_proxy_fallback(url, headers, timeout):
    """按系统代理请求网址；代理已失效时自动绕过代理直连。
    注意每次尝试都要新建 Request：走代理时 urllib 会把 Request.host 改成代理地址。"""
    if system_proxy_ready():
        try:
            req = urllib.request.Request(url, headers=dict(headers))
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception:
            pass
    req = urllib.request.Request(url, headers=dict(headers))
    return _DIRECT_OPENER.open(req, timeout=timeout)


def _anich_fetch_once(url, headers, timeout):
    """先走 urllib；彻底连不上时用系统 curl 兜底（个别节点会挑客户端指纹）。
    返回 (HTTP 状态码或 None, body)。"""
    try:
        with _urlopen_with_proxy_fallback(url, headers, timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        except Exception:
            return exc.code, b""
    except Exception:
        pass

    curl = shutil.which("curl")
    if curl:
        try:
            cmd = [curl, "-sS", "-L", "--connect-timeout", str(timeout),
                   "--max-time", str(timeout * 2), "-w", "\n%{http_code}",
                   "-A", str(headers.get("User-Agent", ""))]
            # curl 本来不读 Windows 系统代理（只读环境变量）；代理已失效时再明确禁用它
            if not system_proxy_ready():
                cmd += ["--noproxy", "*"]
            cmd.append(url)
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=timeout * 2 + 4, creationflags=CREATE_NO_WINDOW)
            if proc.returncode == 0:
                body, _, tail = proc.stdout.rpartition(b"\n")
                try:
                    code = int(tail.strip())
                except ValueError:
                    code = None
                if code is not None:
                    return code, body
        except Exception:
            pass
    return None, b""


def anich_api_get(path, timeout=ANICH_TIMEOUT):
    """请求 AniCh 接口：节点 × UA 变体轮换，拿到 200 就返回；全失败抛 RuntimeError。"""
    variants = [
        {"User-Agent": ANICH_UA, "Accept": "*/*"},
        {"User-Agent": ANICH_BROWSER_UA, "Accept": "*/*",
         "Referer": "https://anich.emmmm.eu.org/",
         "Origin": "https://anich.emmmm.eu.org"},
    ]
    tried = 0
    not_found = 0
    last_error = ""
    for base in ANICH_BASE_URLS:
        url = base.rstrip("/") + path
        for headers in variants:
            tried += 1
            code, body = _anich_fetch_once(url, headers, timeout)
            if code == 200:
                ANICH_STATUS["api"] = base
                ANICH_STATUS.update({"ok": True, "version": "API 可用",
                                     "checked": True, "error": ""})
                return body
            if code == 404:
                not_found += 1
                break
            last_error = f"{base}: HTTP {code}" if code else f"{base}: 连接失败"
    if not_found:
        raise RuntimeError("接口返回 404：番剧 ID 或集数可能不存在")
    proxy = _active_proxy_url()
    if proxy and not system_proxy_ready():
        raise RuntimeError(
            f"AniCh 接口请求失败（{last_error or '所有节点都连不上'}。"
            f"系统代理 {proxy} 连不上，已自动尝试直连仍失败），请重新开启梯子后再试")
    raise RuntimeError(f"AniCh 接口请求失败（{last_error or '所有节点都连不上'}），稍后再试")


def _anich_cached(key, producer):
    """带过期时间的简易缓存；请求失败不缓存。"""
    now = time.time()
    with ANICH_CACHE_LOCK:
        hit = ANICH_CACHE.get(key)
        if hit and now - hit[0] < ANICH_CACHE_TTL:
            return hit[1]
    data = producer()
    with ANICH_CACHE_LOCK:
        if len(ANICH_CACHE) >= ANICH_CACHE_MAX:
            oldest = sorted(ANICH_CACHE, key=lambda k: ANICH_CACHE[k][0])[:60]
            for k in oldest:
                ANICH_CACHE.pop(k, None)
        ANICH_CACHE[key] = (now, data)
    return data


# ---------------- 小工具 ----------------

def _anich_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _anich_fmt_date(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, (int, float)):
        return str(value)
    if value > 1e11:          # 毫秒时间戳
        value = value / 1000.0
    try:
        return time.strftime("%Y-%m-%d", time.localtime(value))
    except Exception:
        return ""


def _anich_quality(caption):
    """从线路标题里提取画质，例如「第01集 · 1080P」→ 1080P。"""
    text = caption or ""
    m = re.search(r"(4K|2K|1080[Pp]|720[Pp]|480[Pp]|360[Pp]|原画)", text)
    if not m:
        return ""
    return m.group(1).upper()


def _anich_is_video_url(url):
    """过滤掉图片 / 文本等不是视频的「线路」（接口里混了不少广告图和占位文件）。"""
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u.lower().startswith(("http://", "https://")):
        return False
    if len(u) > 4000:
        return False
    low = u.lower()
    tail = low.split("?", 1)[0].split("#", 1)[0]
    for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
                ".txt", ".json", ".js", ".css", ".html", ".xml",
                ".zip", ".rar", ".7z", ".gz"):
        if tail.endswith(ext):
            return False
    for marker in ("survey-image-", "tplv-", "/feedback/", "image.image"):
        if marker in low:
            return False
    # 部分线路的地址在接口里就是坏的（含未转义的 } 结尾，请求必 400），直接剔掉
    if "}" in u:
        return False
    return True


def _anich_encode_url(url):
    """URL 里有中文等非 ASCII 字符时先转义，否则 urllib 会直接抛编码错误。"""
    try:
        return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%")
    except Exception:
        return url


# 实测稳定 / 实测容易失效的线路域名，用来排序：能下的排前面，用户少踩坑
_ANICH_HOST_GOOD = (("emmmm.eu.org", 45), ("girigirilove.com", 45), ("31dm.com", 40),
                    ("sends.eu.org", 38), ("moedot.net", 30), ("rrcdnbf5.com", 25))
# 黑名单优先于白名单：v-cdn.emmmm.eu.org 实测被 WAF 拦截（HTTP 403），
# 虽然域名带 emmmm，也不能再给它加分、排到推荐第一位。
_ANICH_HOST_BAD = (("v-cdn.emmmm.eu.org", -120),
                   ("yximgs.com", -55), ("kwai.net", -55), ("xhscdn.com", -45),
                   ("akamaized.net", -35), ("byteimg.com", -25), ("ibyteimg.com", -25))


def _anich_line_score(line):
    """给线路打分：CDN 是否稳定、直链还是 HLS、画质高低。分数高的排前面。"""
    score = 0
    host = ""
    path = ""
    try:
        parsed = urllib.parse.urlparse(_anich_encode_url(line.get("url") or ""))
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
    except Exception:
        host = ""
    for key, penalty in _ANICH_HOST_BAD:
        if host.endswith(key):
            score += penalty
            break
    else:
        for key, bonus in _ANICH_HOST_GOOD:
            if host.endswith(key):
                score += bonus
                break
    if line.get("kind") == "file":
        score += 30
    if path.endswith(".mp4"):
        score += 20          # 真正的 MP4 直链最省事，优先于 HLS/占位线路
    quality = line.get("quality") or ""
    if quality == "1080P":
        score += 18
    elif quality in ("原画", ""):
        score += 12
    elif quality == "720P":
        score += 8
    elif quality == "4K":
        score -= 4
    elif quality == "480P":
        score -= 10
    return score


def _anich_is_placeholder_playlist(head):
    """识别源站占位播放列表：通常只有一段约 10 秒、指向 tip.ts 的提示视频。"""
    text = head.decode("utf-8", "replace")
    if "tip.ts" in text or "/tip." in text:
        return True
    durations = [float(x) for x in re.findall(r"#EXTINF:([0-9.]+)", text)]
    return (len(durations) == 1 and durations[0] <= 15.0
            and "#EXT-X-ENDLIST" in text and "#EXT-X-STREAM-INF" not in text)


def _anich_stream_kind(head):
    """按文件头判断响应内容：hls / video / page / unknown。
    有些 CDN 会把播放列表或错误页标成 video/mp4，所以不能只信 Content-Type。"""
    data = head[:64]
    stripped = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    lowered = stripped.lower()
    if stripped.startswith(b"#EXTM3U"):
        return "hls"
    if lowered.startswith((b"<!doctype", b"<html", b"<?xml", b"{")):
        return "page"
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "video"
    if data[:4] in (b"\x1a\x45\xdf\xa3", b"RIFF") or data[:3] == b"FLV":
        return "video"
    if data[:1] == b"\x47":          # MPEG-TS
        return "video"
    return "unknown"


def _anich_probe_line(line, timeout=10):
    """快速探测一条线路是否真能下（只取 2KB 文件头 / 播放列表开头）。"""
    url = _anich_encode_url(line.get("url") or "")
    if not url:
        return False
    headers = {"User-Agent": ANICH_BROWSER_UA, "Referer": "https://anich.emmmm.eu.org/"}
    if line.get("kind") != "hls":
        headers["Range"] = "bytes=0-2047"
    try:
        with _urlopen_with_proxy_fallback(url, headers, timeout) as resp:
            head = resp.read(2048)
            ctype = (resp.headers.get("Content-Type") or "").lower()
            kind = _anich_stream_kind(head)
            if kind == "hls":
                if _anich_is_placeholder_playlist(head):
                    return False
                # 只有 URL 本身就标成 HLS 的线路才交给 yt-dlp；直链下载器不处理 m3u8
                return line.get("kind") == "hls"
            if kind == "video":
                return True
            if kind == "page":
                return False
            if ctype.startswith("video/"):
                return True
            if ctype == "application/octet-stream" and b"ftyp" in head[:64]:
                return True
            return False
    except Exception:
        return False


def _anich_direct_mp4(line):
    """是否为可直接下载的 MP4 直链（HLS 线路不参与测速）。"""
    if line.get("kind") == "hls":
        return False
    try:
        path = urllib.parse.urlparse(_anich_encode_url(line.get("url") or "")).path.lower()
    except Exception:
        return False
    return path.endswith(".mp4")


def _anich_speed_probe(line, sample_bytes=1024 * 1024, max_seconds=2.5, timeout=4):
    """快速测一条 MP4 直链的下载速度（字节/秒）；不可用或不是视频返回 0。
    只读前 1MB、最多测 2.5 秒，避免选线本身耗时太久。"""
    url = _anich_encode_url(line.get("url") or "")
    if not url or not _anich_direct_mp4(line):
        return 0
    headers = {"User-Agent": ANICH_BROWSER_UA, "Accept": "*/*",
               "Range": f"bytes=0-{sample_bytes - 1}"}
    try:
        with _urlopen_with_proxy_fallback(url, headers, timeout=timeout) as resp:
            head = resp.read(256)
            if _anich_stream_kind(head) != "video":
                return 0
            got = len(head)
            started = time.time()
            while got < sample_bytes and time.time() - started < max_seconds:
                chunk = resp.read(65536)
                if not chunk:
                    break
                got += len(chunk)
            elapsed = max(time.time() - started, 0.001)
            return got / elapsed
    except Exception:
        return 0


def _anich_auto_order(task, candidates):
    """自动选线：对评分靠前的 MP4 直链做一次短测速。
    只有某条线路明显更快（至少 2 倍）时才改用它，否则保持评分顺序（不轻易降画质）。
    没测出速度的（超时、403、占位线路等）不会排到前面。"""
    pool = [line for line in candidates[:6] if _anich_direct_mp4(line)][:3]
    if len(pool) < 2:
        return candidates
    task["stage"] = "正在测速选线"
    task["indeterminate"] = True
    add_log(task, "正在测速选择较快的线路…")
    speeds = {}
    for line in pool:
        if task["cancel"]:
            raise RuntimeError("已取消")
        speeds[id(line)] = _anich_speed_probe(line)
        add_log(task, f"  线路 {line.get('index')} 速度约 {speeds[id(line)] / 1024:.0f}KB/s")
    measured = [line for line in pool if speeds.get(id(line), 0) > 0]
    if not measured:
        add_log(task, "测速未得到有效结果，按默认评分选线")
        return candidates
    baseline = pool[0]                       # 评分最高的 MP4 候选
    baseline_speed = speeds.get(id(baseline), 0)
    fastest = max(measured, key=lambda line: speeds[id(line)])
    fastest_speed = speeds[id(fastest)]
    if fastest is baseline:
        add_log(task, f"测速完成，线路 {baseline.get('index')} 最快，按默认顺序下载")
        return candidates
    if baseline_speed > 0 and fastest_speed < baseline_speed * 2.0:
        add_log(task, f"测速完成，线路 {fastest.get('index')} 优势不明显"
                      f"（{fastest_speed / 1024:.0f}KB/s vs {baseline_speed / 1024:.0f}KB/s），保持默认顺序")
        return candidates
    add_log(task, f"测速完成，线路 {fastest.get('index')} 明显更快"
                  f"（约 {fastest_speed / 1024:.0f}KB/s vs 默认 {baseline_speed / 1024:.0f}KB/s），优先使用")
    return [fastest] + [line for line in candidates if line is not fastest]


# ---------------- 业务接口 ----------------

def anich_search(keyword, skip=0):
    keyword = (keyword or "").strip()
    if not keyword:
        raise RuntimeError("请输入番剧名称")

    def produce():
        path = "/bangumi/search?" + urllib.parse.urlencode({"keyword": keyword, "skip": skip})
        items, _prev, nxt = _anich_parse_bangumi_list(anich_api_get(path))
        out = []
        for item in items:
            bid = _anich_int(item.get("id"))
            if bid is None:
                continue
            out.append({
                "id": bid,
                "title": (item.get("title") or "").strip() or f"番剧 {bid}",
                "episode": _anich_int(item.get("episode")),
                "episodesTotal": _anich_int(item.get("episodes_total")),
                "status": str(item.get("status") or "").strip().lower(),
                "date": _anich_fmt_date(item.get("date")),
                "image": item.get("image") or "",
                "tagline": (item.get("tagline") or "").strip(),
            })
        return {"items": out, "next": _anich_int(nxt) or 0}

    data = _anich_cached(("search", keyword, skip), produce)
    return {"items": data["items"], "hasMore": bool(data["next"]), "skip": skip}


def anich_episodes(bid):
    bid = _anich_int(bid)
    if bid is None:
        raise RuntimeError("番剧 ID 无效")

    def produce():
        return _anich_parse_episode_list(anich_api_get(f"/bangumi/episodes/{bid}"))

    items = _anich_cached(("episodes", bid), produce)
    out = []
    for item in items:
        episode = _anich_int(item.get("sort"))
        if episode is None:
            continue
        sites = []
        for s in (item.get("sites") or [])[:24]:
            name = str(s.get("site") or "").strip()
            sid = str(s.get("id") or "").strip()
            if name and name != "bili_cid":      # bili_cid 是给 BBDown 的内部 cid，页面上不显示
                sites.append({"site": name, "id": sid})
        out.append({
            "sort": episode,
            "title": (item.get("title") or "").strip(),
            "duration": _anich_int(item.get("duration")) or 0,
            "airdate": _anich_fmt_date(item.get("airdate")),
            "overview": (item.get("overview") or "").strip(),
            "image": item.get("image") or "",
            "sites": sites,
        })
    out.sort(key=lambda x: x["sort"])
    return out


def anich_lines(bid, episode):
    bid = _anich_int(bid)
    episode = _anich_int(episode)
    if bid is None or episode is None:
        raise RuntimeError("番剧 ID 或集数无效")

    def produce():
        return _anich_parse_vod(anich_api_get(f"/vod/{bid}/{episode}"))

    raw = _anich_cached(("vod", bid, episode), produce)
    raw.sort(key=lambda x: (x.get("sort") is None, x.get("sort") or 0))
    lines = []
    skipped = 0
    for item in raw:
        url = item.get("url") if isinstance(item.get("url"), str) else ""
        url = (url or "").strip()
        if not _anich_is_video_url(url):
            skipped += 1
            continue
        caption = (item.get("caption") or "").strip()
        parsed = urlparse(url)
        # The signed query can change between search, download and retry.
        identity = json.dumps([item.get("sort"), caption, item.get("type"),
                               parsed.netloc.lower(), parsed.path], ensure_ascii=False)
        line = {
            "index": len(lines) + 1,
            "key": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
            "caption": caption,
            "quality": _anich_quality(caption),
            "type": (item.get("type") or "").strip(),
            "kind": "hls" if ".m3u8" in url.lower() else "file",
            "url": url,
        }
        line["score"] = _anich_line_score(line)
        lines.append(line)
    recommended = None
    if lines:
        recommended = max(lines, key=lambda item: item["score"])["index"]
    return {"total": len(raw), "lines": lines, "skipped": skipped,
            "recommended": recommended}


def anich_auto_line(bid, episode):
    """自动挑一条最稳的线路：先按域名/画质排序，再对前几条做快速探测，
    选第一个真能下的（这样「整季下载」不会一上来就踩到坏线路）。"""
    data = anich_lines(bid, episode)
    lines = data["lines"]
    if not lines:
        raise RuntimeError("这一集没有可用线路，换一集试试")
    for line in sorted(lines, key=lambda item: item["score"], reverse=True)[:6]:
        if _anich_probe_line(line):
            return line
    return max(lines, key=lambda item: item["score"])


def anich_probe_loop():
    """后台探测接口可用性，结果只写缓存，不影响网页响应速度。"""
    while True:
        try:
            anich_api_get("/bangumi/search?" + urllib.parse.urlencode({"keyword": "a", "skip": 0}),
                          timeout=8)
            ANICH_STATUS.update({"ok": True, "version": "API 可用",
                                 "checked": True, "error": ""})
        except Exception as exc:
            ANICH_STATUS.update({"ok": False, "version": "不可用",
                                 "checked": True, "error": str(exc)[:160]})
            log(f"AniCh 接口探测失败：{exc}")
        time.sleep(300 if ANICH_STATUS.get("ok") else 120)


# ---------------------------------------------------------------- 链接识别

RE_BV = re.compile(r"^(?:BV[0-9A-Za-z]{10}|av\d+|ep\d+|ss\d+|au\d+)$", re.I)


def normalize_url(raw: str) -> str:
    u = (raw or "").strip()
    u = u.strip("<>\"' \t\r\n")
    m = re.search(r"(https?://[^\s'\"<>]+)", u)
    return m.group(1) if m else u


def detect_platform(url: str) -> str:
    u = url.lower()
    if "bilibili.com" in u or "b23.tv" in u or "bili2233.cn" in u:
        return "bilibili"
    if RE_BV.match(u.strip()):
        return "bilibili"
    return "generic"


def is_safe_target(url: str) -> bool:
    u = url.strip()
    return bool(re.match(r"^https?://\S+$", u)) or bool(RE_BV.match(u))


# ---------------------------------------------------------------- 命令行构建

# BBDown 的清晰度名称（按优先级从高到低）
BBDOWN_QUALITY = {
    "2160": "4K 超清,1080P 60帧,1080P 高码率,1080P 高清,720P 高清,480P 清晰,360P 流畅",
    "1080": "1080P 60帧,1080P 高码率,1080P 高清,720P 高清,480P 清晰,360P 流畅",
    "720": "720P 高清,480P 清晰,360P 流畅",
    "480": "480P 清晰,360P 流畅",
    "360": "360P 流畅",
}
BBDOWN_API_FLAGS = {
    "-tv": "TV", "--use-tv-api": "TV",
    "-app": "APP", "--use-app-api": "APP",
    "-intl": "INTL", "--use-intl-api": "INTL",
}


def ytdlp_format(quality: str) -> str:
    if quality in ("best", "", None):
        return "bv*+ba/b"
    h = quality
    return (f"bv*[height<=?{h}]+ba/b[height<=?{h}]/bv*+ba/b")


def build_bbdown_cmd(job: dict):
    exe = BB_DOWN
    if not exe:
        raise RuntimeError("找不到 BBDown.exe，请在 app.json 里填写 bbdown 路径")
    outdir = job["dir"]
    cmd = [str(exe), job["url"], "--work-dir", outdir]
    if FFMPEG:
        cmd += ["--ffmpeg-path", str(FFMPEG)]

    try:
        extra = shlex.split(job.get("extra") or "", posix=True)
    except ValueError as exc:
        raise RuntimeError(f"附加参数格式不正确：{exc}") from exc

    # TV tokens apply to TV requests. Paid course URLs are handled by the web API.
    explicit_api = any(flag.split("=", 1)[0] in BBDOWN_API_FLAGS for flag in extra)
    if not explicit_api and "/cheese/" not in job["url"].lower() and bbdown_login_mode() == "tv":
        cmd.append("--use-tv-api")

    if job.get("kind") == "audio":
        cmd.append("--audio-only")
    else:
        q = job.get("quality", "best")
        if q in BBDOWN_QUALITY:
            cmd += ["-q", BBDOWN_QUALITY[q]]
        enc = (job.get("encoding") or "").strip()
        if enc:
            cmd += ["-e", enc]

    page = (job.get("page") or "").strip()
    if page:
        cmd += ["-p", page]

    cmd.extend(extra)
    return cmd


def build_ytdlp_cmd(job: dict):
    exe = YT_DLP
    if not exe:
        raise RuntimeError("找不到 yt-dlp.exe，请在 app.json 里填写 ytdlp 路径")
    outdir = job["dir"]
    cmd = [
        str(exe),
        "--newline", "--no-colors", "--no-warnings", "--progress",
        "--windows-filenames", "--no-overwrites",
        "--no-simulate",
        "--print", "before_dl:__TITLE__%(title)s",
        "--print", "after_move:__FILE__%(filepath)s",
        "-P", outdir,
        "-o", "%(title)s.%(ext)s",
    ]
    if FFMPEG:
        cmd += ["--ffmpeg-location", str(FFMPEG.parent)]
    else:
        cmd += ["--ffmpeg-location", "ffmpeg"]

    # 并发分片下载：单连接很容易被网站限速，多连接能明显改善
    # 尤其是代理线路波动大时，能把低谷时段用别的连接补回来
    try:
        threads = int(job.get("threads") or 8)
    except (TypeError, ValueError):
        threads = 8
    threads = max(1, min(16, threads))
    if threads > 1:
        cmd += ["--concurrent-fragments", str(threads)]

    if job.get("kind") == "audio":
        fmt = job.get("audio_format") or "mp3"
        cmd += ["-x", "--audio-format", fmt, "--audio-quality", "0"]
    else:
        container = (job.get("container") or "auto").strip().lower()
        if container == "mp4-h264":
            # 兼容优先：强制 H.264 视频 + AAC 音频，Windows 自带播放器无需任何解码扩展。
            # YouTube 的 H.264 最高只到 1080P，再高的分辨率只有 VP9/AV1。
            cmd += ["-f",
                    "bv*[height<=1080][vcodec^=avc1]+ba[acodec^=mp4a]"
                    "/b[height<=1080][ext=mp4]"
                    "/bv*[height<=1080]+ba"
                    "/bv*+ba/b"]
            cmd += ["--merge-output-format", "mp4"]
        else:
            cmd += ["-f", ytdlp_format(job.get("quality", "best"))]
            # 只指定容器时，编码不变（YouTube 高清仍是 VP9/AV1），部分播放器仍可能不支持
            if container in ("mp4", "mkv", "webm"):
                cmd += ["--merge-output-format", container]

    browser = (job.get("browser") or "none").strip().lower()
    if browser and browser != "none":
        cmd += ["--cookies-from-browser", browser]

    if job.get("no_playlist"):
        cmd.append("--no-playlist")

    if not system_proxy_ready():
        cmd += ["--proxy", ""]          # 系统代理已失效（比如刚关掉梯子），直接连

    extra = (job.get("extra") or "").strip()
    if extra:
        try:
            cmd += shlex.split(extra, posix=True)
        except ValueError as exc:
            raise RuntimeError(f"附加参数格式不正确：{exc}")

    cmd.append(job["url"])
    return cmd


# ---------------------------------------------------------------- 任务管理

TASKS: list[dict] = []
TASKS_LOCK = threading.Lock()
NEXT_ID = [1]
MAX_TASKS = 120
FINISHED = frozenset(("done", "error", "canceled"))

STATUS_TEXT = {
    "queued": "排队中",
    "parsing": "解析中",
    "downloading": "下载中",
    "converting": "转换中",
    "merging": "合并中",
    "done": "已完成",
    "error": "失败",
    "canceled": "已取消",
}


def new_task(url: str, engine: str, platform: str, opts: dict) -> dict:
    return {
        "id": f"t{NEXT_ID[0]}",
        "historyId": uuid.uuid4().hex,
        "url": url,
        "engine": engine,
        "platform": platform,
        "title": "",
        "status": "queued",
        "stage": "排队中",
        "progress": None,
        "indeterminate": True,
        "speed": "",
        "eta": "",
        "size": "",
        "file": "",
        "error": "",
        "opts": opts,
        "log": deque(maxlen=400),
        "started": time.time(),
        "ended": None,
        "proc": None,
        "cancel": False,
    }


def add_log(task: dict, line: str):
    line = line.rstrip("\r\n")
    if not line.strip():
        return
    # BBDown 会打印很长的流地址：只压缩 URL 本身，保留命令和参数，方便排错
    if len(line) > 260:
        line = re.sub(r"(https?://\S{50})\S+", r"\1…", line)
    if len(line) > 420:
        line = line[:420] + " …"
    task["log"].append(line)


def task_public(task: dict, include_log=True) -> dict:
    """任务的可序列化快照。调用方负责保证并发安全（不要在持锁时调用）。"""
    progress = task["progress"]
    if progress is not None:
        progress = round(max(0.0, min(100.0, progress)), 1)
    opts = task["opts"]
    return {
        "id": task["id"],
        "url": task["url"],
        "engine": task["engine"],
        "platform": task["platform"],
        "title": task["title"],
        "status": task["status"],
        "statusText": STATUS_TEXT.get(task["status"], task["status"]),
        "stage": "正在取消" if task["cancel"] and task["status"] not in FINISHED else task["stage"],
        "progress": progress,
        "indeterminate": task["indeterminate"],
        "speed": task["speed"],
        "eta": task["eta"],
        "size": task["size"],
        "file": task["file"],
        "error": task["error"],
        "dir": opts.get("dir", ""),
        "quality": opts.get("quality", ""),
        "biliApi": task.get("biliApi", ""),
        "kind": opts.get("kind", ""),
        "mp4Codec": opts.get("mp4_codec", ""),
        "compatibleMp4": bool(opts.get("compatible_mp4")),
        "caption": opts.get("caption", ""),
        "cover": opts.get("cover", ""),
        "started": task["started"],
        "ended": task["ended"],
        "log": list(task["log"])[-60:] if include_log else [],
    }


def archive_task(task):
    record = task_public(task, include_log=False)
    record["historyId"] = task["historyId"]
    record.pop("log", None)
    record["options"] = dict(task["opts"])
    if task["engine"] == "anich":
        # Resolve a fresh episode URL on retry instead of storing a temporary CDN URL.
        record["url"] = ""
        record["options"].pop("url", None)
    HISTORY.add(record)


def find_task(tid: str):
    with TASKS_LOCK:
        for t in TASKS:
            if t["id"] == tid:
                return t
    return None


def newest_output(outdir: Path, since: float, title: str = ""):
    """找任务期间产生的最新音视频文件；没找到新的就按标题匹配已有文件。"""
    best = None
    best_mtime = 0.0
    fallback = None
    fallback_mtime = 0.0
    key = (title or "")[:10]
    try:
        for p in outdir.rglob("*"):
            try:
                if not p.is_file():
                    continue
                if p.suffix.lower() not in VIDEO_EXTS:
                    continue
                if ".part" in p.name or ".ytdl" in p.name:
                    continue
                m = p.stat().st_mtime
                if m >= since - 10 and m > best_mtime:
                    best, best_mtime = p, m
                if key and key in p.name and m > fallback_mtime:
                    fallback, fallback_mtime = p, m
            except OSError:
                continue
    except OSError:
        pass
    return best or fallback


def kill_process(proc):
    """杀掉整棵进程树（ffmpeg 子进程也要一起结束）。"""
    if not proc or proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ---------------------------------------------------------------- BBDown 执行

RE_BB_TITLE = re.compile(r"视频标题:\s*(.+?)\s*$")
RE_BB_TOTAL_PAGES = re.compile(r"共计\s*(\d+)\s*个分P")
RE_BB_DOWNLOAD_PAGE = re.compile(r"开始下载P(\d+)(视频|音频)")
RE_BB_PAGE_INFO = re.compile(r"-\s*P(\d+):\s*\[(\d+)\]\s*\[(.*?)\]\s*\[(.*?)\]")


def parse_bbdown_line(task: dict, line: str):
    if "互动视频" in line and "修改为默认下载" in line:
        task["biliApi"] = "Web"
    m = RE_BB_TITLE.search(line)
    if m and not task["title"]:
        task["title"] = m.group(1).strip()

    m = RE_BB_TOTAL_PAGES.search(line)
    if m:
        task["pages_total"] = max(1, int(m.group(1)))

    if "开始解析" in line:
        task["status"] = "parsing"
        task["stage"] = "解析视频信息"
        task["indeterminate"] = True

    m = RE_BB_DOWNLOAD_PAGE.search(line)
    if m:
        page_no = int(m.group(1))
        part = m.group(2)
        total = task.get("pages_total") or 1
        task["status"] = "downloading"
        task["indeterminate"] = False
        base = (page_no - 1) / total * 100.0
        span = 100.0 / total
        frac = 0.30 if part == "视频" else 0.65
        task["progress"] = base + span * frac
        task["stage"] = (f"下载视频 {page_no}/{total}" if part == "视频"
                         else f"下载音频 {page_no}/{total}")

    if "合并视频分片" in line or "合并音频分片" in line:
        task["stage"] = "合并分片"

    if "开始合并音视频" in line:
        task["status"] = "merging"
        task["stage"] = "合并音视频"
        task["indeterminate"] = False
        total = task.get("pages_total") or 1
        task["progress"] = max(task["progress"] or 0, (total - 0.5) / total * 100.0)

    if "任务完成" in line:
        task["stage"] = "完成"

    if "错误" in line or "失败" in line or "ERROR" in line.upper():
        task["error"] = line.strip()[:300]


def run_bbdown(task: dict, job: dict):
    exe = BB_DOWN
    if not exe:
        raise RuntimeError("找不到 BBDown.exe")
    outdir = Path(job["dir"])
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = build_bbdown_cmd(job)
    task["biliApi"] = next((BBDOWN_API_FLAGS[arg] for arg in cmd[2:] if arg in BBDOWN_API_FLAGS), "Web")

    task["status"] = "parsing"
    task["stage"] = "启动 BBDown"
    add_log(task, "▶ " + " ".join(cmd))

    started = time.time()
    proc = subprocess.Popen(
        cmd, cwd=str(exe.parent),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        bufsize=0, creationflags=CREATE_NO_WINDOW)
    task["proc"] = proc
    if task["cancel"]:
        kill_process(proc)

    for raw in iter(proc.stdout.readline, b""):
        if task["cancel"]:
            kill_process(proc)
            break
        for line in decode_chunk(raw):
            add_log(task, line)
            parse_bbdown_line(task, line)

    code = proc.wait()
    try:
        proc.stdout.close()
    except Exception:
        pass
    task["proc"] = None

    if task["cancel"]:
        task["status"] = "canceled"
        task["stage"] = "已取消"
        task["indeterminate"] = True
        return

    if code != 0:
        raise RuntimeError(task["error"] or f"BBDown 退出码 {code}")

    if task["stage"] == "完成" or code == 0:
        out = newest_output(outdir, started, task.get("title", ""))
        if out:
            task["file"] = str(out)
            task["size"] = human_size(out.stat().st_size)
        task["progress"] = 100.0
        task["indeterminate"] = False
        task["status"] = "converting" if job.get("_prepare_mp4") else "done"
        task["stage"] = "准备输出 MP4" if job.get("_prepare_mp4") else "已完成"


# ---------------------------------------------------------------- yt-dlp 执行

RE_YT_PROGRESS = re.compile(
    r"\[download\]\s+(?P<pct>\d+(?:\.\d+)?)%\s+of\s+~?\s*(?P<size>[\d.]+\s*[KMGT]?i?B)"
    r"(?:\s+at\s+(?P<speed>\S+))?"
    r"(?:\s+ETA\s+(?P<eta>[\d:]+))?")
RE_YT_ITEM = re.compile(r"Downloading item (\d+) of (\d+)")
RE_YT_DEST = re.compile(r"\[download\] Destination:\s*(.+)$")
RE_YT_MERGE = re.compile(r'\[Merger\] Merging formats into "(.+)"')
RE_YT_AUDIO = re.compile(r"\[ExtractAudio\] Destination:\s*(.+)$")


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024:
            return f"{num:.0f}{unit}" if unit == "B" else f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}PB"


def parse_ytdlp_line(task: dict, line: str):
    if "__TITLE__" in line:
        t = line.split("__TITLE__", 1)[1].strip()
        if t:
            task["title"] = t
        return
    if "__FILE__" in line:
        f = line.split("__FILE__", 1)[1].strip()
        if f:
            task["file"] = f
        return

    m = RE_YT_ITEM.search(line)
    if m:
        task["batch_index"] = int(m.group(1))
        task["batch_total"] = int(m.group(2))
        if not task["title"]:
            task["title"] = f"第 {m.group(1)} 个视频"

    m = RE_YT_PROGRESS.search(line)
    if m:
        pct = float(m.group("pct"))
        task["status"] = "downloading"
        task["indeterminate"] = False
        idx = task.get("batch_index") or 1
        total = task.get("batch_total") or 1
        if total > 1:
            task["progress"] = ((idx - 1) + pct / 100.0) / total * 100.0
            task["stage"] = f"下载第 {idx}/{total} 个"
        else:
            task["progress"] = pct
            task["stage"] = "下载中"
        task["size"] = m.group("size").strip()
        sp = m.group("speed")
        if sp and sp.lower() not in ("unknown", "unknown b/s"):
            task["speed"] = sp
        eta = m.group("eta")
        if eta and eta.lower() != "unknown":
            task["eta"] = eta
        return

    m = RE_YT_DEST.search(line)
    if m:
        task["status"] = "downloading"
        task["stage"] = "下载中"

    m = RE_YT_AUDIO.search(line)
    if m:
        task["status"] = "converting"
        task["stage"] = "转换音频"
        task["file"] = m.group(1).strip()

    m = RE_YT_MERGE.search(line)
    if m:
        task["status"] = "merging"
        task["stage"] = "合并音视频"
        task["file"] = m.group(1).strip()

    if line.startswith("ERROR:"):
        task["error"] = line.strip()[:400]
    elif "ERROR:" in line and not task["error"]:
        task["error"] = line.strip()[:400]


def run_ytdlp(task: dict, job: dict):
    exe = YT_DLP
    if not exe:
        raise RuntimeError("找不到 yt-dlp.exe")
    outdir = Path(job["dir"])
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = build_ytdlp_cmd(job)

    task["status"] = "parsing"
    task["stage"] = "解析视频信息"
    add_log(task, "▶ " + " ".join(cmd))

    started = time.time()
    proc = subprocess.Popen(
        cmd, cwd=str(outdir),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        bufsize=0, creationflags=CREATE_NO_WINDOW)
    task["proc"] = proc
    if task["cancel"]:
        kill_process(proc)

    for raw in iter(proc.stdout.readline, b""):
        if task["cancel"]:
            kill_process(proc)
            break
        for line in decode_chunk(raw):
            add_log(task, line)
            parse_ytdlp_line(task, line)

    code = proc.wait()
    try:
        proc.stdout.close()
    except Exception:
        pass
    task["proc"] = None

    if task["cancel"]:
        task["status"] = "canceled"
        task["stage"] = "已取消"
        return
    if code != 0:
        raise RuntimeError(task["error"] or f"yt-dlp 退出码 {code}")

    if not task["file"]:
        out = newest_output(outdir, started, task.get("title", ""))
        if out:
            task["file"] = str(out)
    if task["file"] and Path(task["file"]).is_file():
        try:
            task["size"] = human_size(Path(task["file"]).stat().st_size)
        except OSError:
            pass
    task["progress"] = 100.0
    task["indeterminate"] = False
    task["status"] = "converting" if job.get("_prepare_mp4") else "done"
    task["stage"] = "准备输出 MP4" if job.get("_prepare_mp4") else "已完成"


# ---------------------------------------------------------------- AniCh 下载执行
#
# 线路分两类：
#   file —— 普通视频直链（mp4 等），用 urllib 流式下载，带进度 / 速度 / 剩余时间；
#   hls  —— m3u8 播放列表，交给 yt-dlp 拉取分片再合并成 mp4。
# 两种都会存到「保存目录/番剧名/第01集 标题.mp4」，避免和别的视频混在一起。


def _anich_safe_name(name, fallback="未命名"):
    """过滤 Windows 文件名里的非法字符，太长就截断。"""
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "")).strip(" .")
    return text[:120] or fallback


def _anich_episode_label(job):
    episode = _anich_int(job.get("episode"))
    label = f"第{episode:02d}集" if episode is not None else "第?集"
    ep_title = (job.get("epTitle") or "").strip()
    if ep_title:
        label += " " + ep_title
    return label


def _anich_eta(seconds):
    seconds = int(max(0, seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


def _anich_output_dir(job):
    base = Path(_clean_dir(job.get("dir") or DEFAULT_DOWNLOAD_DIR))
    series = _anich_safe_name(job.get("seriesTitle"), f"番剧{job.get('id')}")
    target = base / series
    target.mkdir(parents=True, exist_ok=True)
    return target


class _AnichRangeUnsupported(RuntimeError):
    pass


_SEGMENT_MIN_TOTAL = 8 * 1024 * 1024
_SEGMENT_UNIT = 4 * 1024 * 1024


def _anich_http_error_message(exc):
    if exc.code == 403:
        return "这条线路被源站拒绝访问（HTTP 403），请换一条线路"
    return f"这条线路请求失败（HTTP {exc.code}），请换一条线路"


def _anich_parallel_download(task, url, headers, total, tmp_path, started):
    """多连接分段下载（需要服务器支持 Range）；返回时 tmp_path 已写满 total 字节。
    服务器不支持 Range 时抛 _AnichRangeUnsupported，让调用方退回单连接。"""
    workers = max(4, min(16, total // _SEGMENT_UNIT))
    with open(tmp_path, "wb") as fh:
        fh.truncate(total)
    lock = threading.Lock()
    state = {"done": 0, "error": None}
    stop = threading.Event()

    def worker(start, end):
        pos = start
        failures = 0
        failure_message = ""
        while pos < end and not stop.is_set():
            if task["cancel"]:
                stop.set()
                return
            req_headers = dict(headers)
            req_headers["Range"] = f"bytes={pos}-{end - 1}"
            try:
                with _urlopen_with_proxy_fallback(url, req_headers, timeout=20) as resp:
                    if getattr(resp, "status", 200) != 206:
                        raise _AnichRangeUnsupported("服务器不支持分段下载")
                    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)",
                                     resp.headers.get("Content-Range") or "")
                    if not match or int(match.group(1)) != pos:
                        raise _AnichRangeUnsupported("服务器分段响应异常")
                    with open(tmp_path, "r+b") as fh:
                        fh.seek(pos)
                        while pos < end and not stop.is_set():
                            if task["cancel"]:
                                stop.set()
                                return
                            chunk = resp.read(1 << 16)
                            if not chunk:
                                raise RuntimeError("连接提前中断")
                            if pos + len(chunk) > end:
                                chunk = chunk[:end - pos]
                            fh.write(chunk)
                            pos += len(chunk)
                            with lock:
                                state["done"] += len(chunk)
                    failures = 0
            except _AnichRangeUnsupported as exc:
                with lock:
                    if state["error"] is None:
                        state["error"] = ("range", str(exc))
                stop.set()
                return
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 403, 404):
                    with lock:
                        if state["error"] is None:
                            state["error"] = ("fatal", _anich_http_error_message(exc))
                    stop.set()
                    return
                failures += 1
                failure_message = f"HTTP {exc.code}"
            except Exception as exc:
                failures += 1
                failure_message = str(exc) or "连接中断"
            if failures >= 5:
                with lock:
                    if state["error"] is None:
                        state["error"] = ("fatal", failure_message or "连接中断")
                stop.set()
                return
            if failures:
                time.sleep(min(2.0, 0.4 * failures))

    segment_size = total // workers
    segments = []
    for i in range(workers):
        start = i * segment_size
        end = total if i == workers - 1 else (i + 1) * segment_size
        if end > start:
            segments.append((start, end))
    threads = [threading.Thread(target=worker, args=seg, daemon=True) for seg in segments]
    for thread in threads:
        thread.start()
    last_emit = 0.0
    while any(thread.is_alive() for thread in threads):
        if task["cancel"]:
            stop.set()
        time.sleep(0.2)
        now = time.time()
        if now - last_emit >= 0.4:
            last_emit = now
            with lock:
                done = state["done"]
            speed = done / max(now - started, 0.001)
            task["size"] = human_size(total)
            task["speed"] = human_size(speed) + "/s"
            task["progress"] = done * 100.0 / total
            task["indeterminate"] = False
            task["stage"] = f"下载中 {human_size(done)}/{human_size(total)}"
            task["eta"] = _anich_eta((total - done) / speed) if speed > 0 else ""
    for thread in threads:
        thread.join()
    if task["cancel"]:
        raise RuntimeError("已取消")
    with lock:
        error = state["error"]
        done = state["done"]
    if error:
        kind, message = error
        if kind == "range":
            raise _AnichRangeUnsupported(message)
        raise RuntimeError(message)
    if done < total:
        raise RuntimeError(f"下载不完整（{human_size(done)}/{human_size(total)}），请换一条线路重试")


def _anich_stream_download(task, url, headers, tmp_path, started):
    """单连接下载（小文件、服务器不支持分段时使用）；结束前会校验内容是视频。"""
    try:
        with _urlopen_with_proxy_fallback(url, headers, timeout=30) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "mpegurl" in ctype or "m3u8" in ctype:
                raise RuntimeError("这条线路返回的是 HLS 播放列表，不是 MP4 视频，请换一条线路")
            if ctype.startswith("text/") or "json" in ctype or "html" in ctype:
                raise RuntimeError("这条线路返回的是网页/文本，不是视频，请换一条线路")
            total = int(resp.headers.get("Content-Length") or 0)
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            add_log(task, f"已连接：HTTP {resp.status}，"
                          f"{human_size(total) if total else '大小未知'}")
            done = 0
            last_emit = 0.0
            head = b""
            with open(tmp_path, "wb") as fh:
                while True:
                    if task["cancel"]:
                        raise RuntimeError("已取消")
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    if len(head) < 4096:
                        head += chunk[:4096 - len(head)]
                    fh.write(chunk)
                    done += len(chunk)
                    now = time.time()
                    if now - last_emit >= 0.4:
                        last_emit = now
                        elapsed = max(now - started, 0.001)
                        speed = done / elapsed
                        task["size"] = human_size(total or done)
                        task["speed"] = human_size(speed) + "/s"
                        if total:
                            task["progress"] = done * 100.0 / total
                            task["indeterminate"] = False
                            task["stage"] = f"下载中 {human_size(done)}/{human_size(total)}"
                            task["eta"] = _anich_eta((total - done) / speed) if speed > 0 else ""
                        else:
                            task["indeterminate"] = True
                            task["stage"] = f"下载中 {human_size(done)}"
        # 有些 CDN 会把播放列表/错误页标成 video/mp4 或 application/octet-stream，
        # 不能只看 Content-Type，必须检查真正下到的内容，避免再出现 143 字节的「假 mp4」。
        if total and not encoding and done < total:
            raise RuntimeError(f"下载不完整（{human_size(done)}/{human_size(total)}），请换一条线路重试")
        kind = _anich_stream_kind(head)
        if kind == "hls":
            tip = "（占位提示视频，说明这条线路已失效）" if _anich_is_placeholder_playlist(head) else ""
            raise RuntimeError(f"这条线路返回的是 HLS 播放列表{tip}，不是 MP4 视频，请换一条线路")
        if kind == "page":
            raise RuntimeError("这条线路返回的是网页/错误页，不是视频，请换一条线路")
        if kind != "video":
            raise RuntimeError("这条线路下载到的不是视频文件，请换一条线路")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_anich_http_error_message(exc)) from exc


def run_anich_direct(task, job):
    """普通视频直链下载（mp4 等）。大文件先做 Range 预检，再分段多连接下载加速。"""
    url = job["url"]
    outdir = _anich_output_dir(job)
    out_path = outdir / (_anich_safe_name(_anich_episode_label(job), "视频") + ".mp4")
    tmp_path = str(out_path) + "." + task["historyId"] + ".part"

    task["status"] = "downloading"
    task["stage"] = "连接线路"
    task["indeterminate"] = True
    add_log(task, f"▶ 直链下载：{url[:180]}")

    headers = {"User-Agent": ANICH_BROWSER_UA, "Accept": "*/*"}
    url_encoded = _anich_encode_url(url)
    started = time.time()
    add_log(task, "正在连接线路…")
    try:
        segmented = False
        total = 0
        probe_headers = dict(headers)
        probe_headers["Range"] = "bytes=0-65535"
        try:
            with _urlopen_with_proxy_fallback(url_encoded, probe_headers, timeout=30) as probe:
                ctype = (probe.headers.get("Content-Type") or "").lower()
                if "mpegurl" in ctype or "m3u8" in ctype:
                    raise RuntimeError("这条线路返回的是 HLS 播放列表，不是 MP4 视频，请换一条线路")
                if ctype.startswith("text/") or "json" in ctype or "html" in ctype:
                    raise RuntimeError("这条线路返回的是网页/文本，不是视频，请换一条线路")
                status = getattr(probe, "status", 200)
                encoding = (probe.headers.get("Content-Encoding") or "").lower()
                match = re.match(r"bytes\s+0-\d+/(\d+)",
                                 probe.headers.get("Content-Range") or "")
                if status == 206 and match:
                    total = int(match.group(1))
                elif status == 200:
                    total = int(probe.headers.get("Content-Length") or 0)
                head = probe.read(4096)
                kind = _anich_stream_kind(head)
                if kind == "hls":
                    tip = "（占位提示视频，说明这条线路已失效）" if _anich_is_placeholder_playlist(head) else ""
                    raise RuntimeError(f"这条线路返回的是 HLS 播放列表{tip}，不是 MP4 视频，请换一条线路")
                if kind == "page":
                    raise RuntimeError("这条线路返回的是网页/错误页，不是视频，请换一条线路")
                if kind != "video":
                    raise RuntimeError("这条线路下载到的不是视频文件，请换一条线路")
                segmented = status == 206 and total >= _SEGMENT_MIN_TOTAL and not encoding
        except urllib.error.HTTPError as exc:
            raise RuntimeError(_anich_http_error_message(exc)) from exc
        if segmented:
            add_log(task, f"已连接：HTTP 206，{human_size(total)}，使用多连接分段下载（最多 16 连接）")
            try:
                _anich_parallel_download(task, url_encoded, headers, total, tmp_path, started)
            except _AnichRangeUnsupported as exc:
                add_log(task, f"分段下载不可用（{exc}），改用单连接下载…")
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
                _anich_stream_download(task, url_encoded, headers, tmp_path, started)
        else:
            _anich_stream_download(task, url_encoded, headers, tmp_path, started)
        if task["cancel"]:
            raise RuntimeError("已取消")
        os.replace(tmp_path, out_path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    task["file"] = str(out_path)
    try:
        task["size"] = human_size(out_path.stat().st_size)
    except OSError:
        pass
    task["speed"] = ""
    task["eta"] = ""
    task["progress"] = 100.0
    task["indeterminate"] = False
    task["status"] = "converting" if job.get("_prepare_mp4") else "done"
    task["stage"] = "准备输出 MP4" if job.get("_prepare_mp4") else "已完成"


def run_anich_hls(task, job):
    """m3u8 线路：交给 yt-dlp 拉分片、合并成 mp4。"""
    exe = YT_DLP
    if not exe:
        raise RuntimeError("这条是 HLS(m3u8) 线路，需要 yt-dlp.exe 才能下载；"
                           "没找到 yt-dlp，请换一条 MP4 直链线路")
    outdir = _anich_output_dir(job)
    base = _anich_safe_name(_anich_episode_label(job), "视频")

    # 注意：这里不能用 --print —— yt-dlp 的 --print 会隐含 --quiet，
    # 把 [download] 进度行一起吞掉，任务就会一直卡在「准备下载」。
    cmd = [str(exe), "--newline", "--no-colors", "--no-warnings", "--no-playlist",
           "--windows-filenames", "--no-simulate", "--concurrent-fragments", "8",
           "-P", str(outdir), "-o", base + ".%(ext)s",
           "--merge-output-format", "mp4",
           "--add-header", "User-Agent: " + ANICH_BROWSER_UA]
    if FFMPEG:
        cmd += ["--ffmpeg-location", str(FFMPEG.parent)]
    if not system_proxy_ready():
        cmd += ["--proxy", ""]          # 系统代理已失效，让 yt-dlp 直接连
    cmd.append(job["url"])

    task["status"] = "downloading"
    task["stage"] = "准备下载 HLS"
    task["indeterminate"] = True
    add_log(task, "▶ " + " ".join(cmd))

    started = time.time()
    proc = subprocess.Popen(
        cmd, cwd=str(outdir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, bufsize=0, creationflags=CREATE_NO_WINDOW)
    task["proc"] = proc
    if task["cancel"]:
        kill_process(proc)

    for raw in iter(proc.stdout.readline, b""):
        if task["cancel"]:
            kill_process(proc)
            break
        for line in decode_chunk(raw):
            add_log(task, line)
            m = RE_YT_DEST.search(line)
            if m:
                task["file"] = m.group(1).strip()
                task["status"] = "downloading"
                task["stage"] = "下载中"
            m = RE_YT_MERGE.search(line)
            if m:
                task["file"] = m.group(1).strip()
                task["status"] = "merging"
                task["stage"] = "合并音视频"
            m = RE_YT_PROGRESS.search(line)
            if m:
                task["progress"] = float(m.group("pct"))
                task["indeterminate"] = False
                task["stage"] = "下载中"
                size = m.group("size")
                if size:
                    task["size"] = size.strip()
                speed = m.group("speed")
                if speed and speed.lower() not in ("unknown", "unknown b/s"):
                    task["speed"] = speed
                eta = m.group("eta")
                if eta and eta.lower() != "unknown":
                    task["eta"] = eta
            if "ERROR:" in line and not task["error"]:
                task["error"] = line.strip()[:300]

    code = proc.wait()
    try:
        proc.stdout.close()
    except Exception:
        pass
    task["proc"] = None

    if task["cancel"]:
        task["status"] = "canceled"
        task["stage"] = "已取消"
        return
    if code != 0:
        raise RuntimeError(task["error"] or f"yt-dlp 退出码 {code}")

    if not task["file"]:
        out = newest_output(outdir, started, "")
        if out:
            task["file"] = str(out)
    if task["file"] and Path(task["file"]).is_file():
        try:
            task["size"] = human_size(Path(task["file"]).stat().st_size)
        except OSError:
            pass
    task["progress"] = 100.0
    task["indeterminate"] = False
    task["status"] = "converting" if job.get("_prepare_mp4") else "done"
    task["stage"] = "准备输出 MP4" if job.get("_prepare_mp4") else "已完成"


def _anich_run_one(task, job, line):
    """按某一条具体线路执行下载（file / hls 分派）。"""
    sub = dict(job)
    sub["url"] = line["url"]
    sub["kind"] = line.get("kind") or ("hls" if ".m3u8" in str(line["url"]).lower() else "file")
    sub["caption"] = line.get("caption") or ""
    if sub["kind"] == "hls":
        run_anich_hls(task, sub)
    else:
        run_anich_direct(task, sub)


def run_anich(task, job):
    """AniCh 任务入口。

    1) 没带线路地址的（整季 / 多集下载）自动挑一条；
    2) 下载失败时自动换下一条线路重试（最多 5 条），别让一条坏线路直接报废整个任务。
    """
    if job.get("lineKey"):
        task.update(status="parsing", stage="读取指定线路", indeterminate=True)
        data = anich_lines(job["id"], job["episode"])
        match = next((line for line in data["lines"] if line["key"] == job["lineKey"]), None)
        if match is None:
            raise RuntimeError("指定线路已变化或下线，请返回番剧页重新选择")
        if task["cancel"]:
            raise RuntimeError("已取消")
        _anich_run_one(task, job, match)
        return

    job = dict(job)
    if not job.get("url"):
        # 自动选线前要先请求线路接口；这一步可能受源站响应影响，
        # 先更新状态，避免任务一直显示「排队中」让人以为没开始。
        task["status"] = "parsing"
        task["stage"] = "正在获取线路"
        task["indeterminate"] = True
    candidates = []
    if job.get("url"):
        candidates.append({
            "url": job["url"],
            "kind": job.get("kind") or "",
            "caption": job.get("caption") or "",
            "type": "",
            "quality": "",
            "score": 0,
        })
    # 从接口再拿这一集的线路做备用候选（接口结果有缓存，很快，不会再请求一次）
    try:
        data = anich_lines(job.get("id"), job.get("episode"))
        preferred = job.get("lineIndex")
        for line in sorted(data["lines"], key=lambda item: (item["index"] == preferred, item["score"]), reverse=True):
            if any(c.get("url") == line["url"] for c in candidates):
                continue
            candidates.append(line)
    except Exception as exc:
        add_log(task, f"获取备用线路失败：{exc}")
    if not candidates:
        raise RuntimeError("这一集没有可用线路，换一集试试")

    if not job.get("url"):
        task["status"] = "parsing"
        task["stage"] = "自动选择线路"
        task["indeterminate"] = True
        candidates = _anich_auto_order(task, candidates)

    limit = min(5, len(candidates))
    last_error = None
    for attempt in range(limit):
        if task["cancel"]:
            raise RuntimeError("已取消")
        line = candidates[attempt]
        if attempt:
            task["status"] = "parsing"
            task["stage"] = f"换线路重试（第 {attempt + 1} 条）"
            task["indeterminate"] = True
            add_log(task, f"⟳ 换线路重试：{line.get('caption') or line['url'][:80]}")
        else:
            add_log(task, f"线路：{line.get('caption') or line['url'][:80]}"
                          f"（{line.get('kind') or '自动'}）")
        try:
            _anich_run_one(task, job, line)
            return
        except Exception as exc:
            if task["cancel"]:
                raise
            last_error = exc
            add_log(task, f"✖ 这条线路下载失败：{exc}")
    if last_error:
        raise last_error


def create_anich_tasks(jobs):
    """批量创建 AniCh 下载任务，并马上开线程跑。"""
    created = []
    with TASKS_LOCK:
        while len(TASKS) > MAX_TASKS:
            for i, t in enumerate(TASKS):
                if t["status"] in ("done", "error", "canceled"):
                    TASKS.pop(i)
                    break
            else:
                break
        for job in jobs:
            task = new_task(job.get("url") or "", "anich", "anich", job)
            task["id"] = f"t{NEXT_ID[0]}"
            NEXT_ID[0] += 1
            task["title"] = job.get("taskTitle") or ""
            TASKS.append(task)
            created.append(task["id"])
    for tid in created:
        threading.Thread(target=run_task, args=(tid,), daemon=True).start()
    return created


# ---------------------------------------------------------------- 任务线程

MP4_ENCODERS = {
    "h264": ("-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p"),
    "hevc": ("-c:v", "libx265", "-preset", "fast", "-crf", "24", "-tag:v", "hvc1"),
    "av1": ("-c:v", "libsvtav1", "-preset", "8", "-crf", "32"),
}
MP4_INPUTS = {".mp4", ".mkv", ".flv", ".ts", ".mov", ".webm", ".m4v", ".avi"}


def publish_media(source: Path, directory: Path, name: str) -> Path:
    """Reserve a fresh output name before moving the finished file into place."""
    stem = Path(name).stem
    for copy in range(1000):
        target = directory / (name if copy == 0 else f"{stem} ({copy + 1}).mp4")
        try:
            with target.open("xb"):
                pass
        except FileExistsError:
            continue
        try:
            source.replace(target)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    raise RuntimeError("存在过多同名视频，无法保存")


def convert_mp4(task: dict, source: Path, target: Path, codec: str, *, compatible=False):
    encoding = MP4_ENCODERS.get(codec, ("-c:v", "copy"))
    audio = "copy" if codec == "copy" else "aac"
    playback_limits = [
        "-vf", "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-fpsmax", "30", "-profile:v", "high", "-level:v", "4.1",
        "-ac", "2", "-b:a", "160k",
    ] if compatible else []
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-i", str(source), "-map", "0:V:0", "-map", "0:a?",
           *encoding, "-c:a", audio, *playback_limits, "-movflags", "+faststart", str(target)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    task["proc"] = proc
    if task["cancel"]:
        kill_process(proc)
    _, error = proc.communicate()
    task["proc"] = None
    if task["cancel"]:
        raise RuntimeError("已取消")
    if proc.returncode != 0:
        detail = error.decode("utf-8", errors="replace").strip()
        message = "无法保留源编码封装为 MP4，可改选 H.264" if codec == "copy" else "MP4 转码失败"
        raise RuntimeError(f"{message}：{detail[-350:]}")


def run_mp4_download(task, job, download):
    directory = Path(job["dir"])
    directory.mkdir(parents=True, exist_ok=True)
    codec = job["mp4_codec"]
    with tempfile.TemporaryDirectory(prefix=".mp4-", dir=directory) as temp:
        work = Path(temp)
        source_dir = work / "source"
        download(task, {**job, "dir": str(source_dir), "container": "auto", "_prepare_mp4": True})
        # Paths reported by the downloader are temporary until the final file is moved.
        task["file"] = ""
        if task["cancel"]:
            return
        sources = sorted(p for p in source_dir.rglob("*") if p.suffix.lower() in MP4_INPUTS and p.is_file())
        if not sources:
            raise RuntimeError("下载结束，但没有找到可输出的视频")
        stage = "正在转换为兼容 MP4" if job.get("compatible_mp4") else (
            "封装 MP4" if codec == "copy" else f"正在转码为 {codec.upper()}")
        task.update(status="converting", stage=stage,
                    speed="", eta="", indeterminate=True)
        outputs = []
        for index, source in enumerate(sources):
            if task["cancel"]:
                return
            prepared = source
            if codec != "copy" or source.suffix.lower() != ".mp4":
                if not FFMPEG:
                    raise RuntimeError("输出此 MP4 需要安装 ffmpeg")
                prepared = work / f"{index}.mp4"
                convert_mp4(task, source, prepared, codec, compatible=job.get("compatible_mp4", False))
            target_dir = directory / source.relative_to(source_dir).parent
            outputs.append((prepared, target_dir, source.stem + ".mp4"))
        if task["cancel"]:
            return
        for prepared, target_dir, name in outputs:
            if task["cancel"]:
                return
            target_dir.mkdir(parents=True, exist_ok=True)
            task["file"] = str(publish_media(prepared, target_dir, name))
        task.update(status="done", stage="已完成", progress=100.0, indeterminate=False,
                    size=human_size(Path(task["file"]).stat().st_size))


def run_local_conversion(task, job):
    source = Path(job["inputFile"])
    if not source.is_file():
        raise RuntimeError("找不到原视频，可能已移动或删除")
    if not FFMPEG:
        raise RuntimeError("转换视频需要安装 ffmpeg")
    directory = source.parent
    task.update(status="converting", stage="正在转换为兼容 MP4", indeterminate=True)
    with tempfile.TemporaryDirectory(prefix=".mp4-", dir=directory) as temp:
        converted = Path(temp) / "video.mp4"
        convert_mp4(task, source, converted, "h264", compatible=True)
        if task["cancel"]:
            return
        output = publish_media(converted, directory, source.stem + "_windows.mp4")
        task.update(status="done", stage="已完成", progress=100.0, indeterminate=False,
                    file=str(output), size=human_size(output.stat().st_size))


def queue_local_conversions(paths):
    created = []
    with TASKS_LOCK:
        for source in paths:
            options = {"dir": str(source.parent), "inputFile": str(source),
                       "mp4_codec": "h264", "compatible_mp4": True}
            task = new_task("", "ffmpeg", "local", options)
            task["title"] = source.name
            NEXT_ID[0] += 1
            TASKS.append(task)
            created.append(task["id"])
    if created:
        def run_batch():
            for tid in created:
                run_task(tid)
        threading.Thread(target=run_batch, daemon=True).start()
    return created


def run_task(tid: str):
    task = find_task(tid)
    if not task:
        return
    # 选项里补上本次任务自己的链接（多个链接会共用同一份选项）
    job = dict(task["opts"])
    job["url"] = task["url"]
    try:
        if task["cancel"]:
            return
        task["started"] = time.time()
        download = {"bbdown": run_bbdown, "anich": run_anich,
                    "ytdlp": run_ytdlp, "ffmpeg": run_local_conversion}[task["engine"]]
        if task["engine"] != "ffmpeg" and job.get("mp4_codec") and job.get("kind") != "audio":
            run_mp4_download(task, job, download)
        else:
            download(task, job)
    except Exception as exc:
        if task["cancel"]:
            task["status"] = "canceled"
            task["stage"] = "已取消"
        else:
            task["status"] = "error"
            task["stage"] = "失败"
            task["error"] = str(exc)[:500]
            add_log(task, f"✖ {exc}")
    finally:
        with TASKS_LOCK:
            if task["cancel"] and task["status"] != "done":
                task["status"], task["stage"] = "canceled", "已取消"
            task["ended"] = time.time()
            task["proc"] = None
        try:
            archive_task(task)
        except (OSError, sqlite3.Error) as exc:
            log(f"保存下载历史失败：{exc}")
        log(f"任务 {tid} 结束: {task['status']} {task['title'][:40]}")


def create_tasks(entries: list, options: dict):
    created = []
    mode = options.get("mode", "auto")
    with TASKS_LOCK:
        while len(TASKS) > MAX_TASKS:
            # 丢掉最老的已完成任务
            for i, t in enumerate(TASKS):
                if t["status"] in ("done", "error", "canceled"):
                    TASKS.pop(i)
                    break
            else:
                break
        for url in entries:
            platform = detect_platform(url)
            if mode == "bbdown":
                engine = "bbdown"
            elif mode == "ytdlp":
                engine = "ytdlp"
            else:
                engine = "bbdown" if platform == "bilibili" else "ytdlp"
            task = new_task(url, engine, platform, options)
            task["id"] = f"t{NEXT_ID[0]}"
            NEXT_ID[0] += 1
            TASKS.append(task)
            created.append(task["id"])
    for tid in created:
        threading.Thread(target=run_task, args=(tid,), daemon=True).start()
    return created


# ---------------------------------------------------------------- 登录


class LoginManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.active = False
        self.message = ""
        self.scan_mode = "tv"
        self.qrcode_path = bbdown_dir() / "qrcode.png"
        self.started_at = 0.0

    def start(self, mode="tv"):
        with self.lock:
            if not isinstance(mode, str) or mode not in BB_LOGIN_COMMANDS:
                return False, "登录方式无效"
            if not BB_DOWN:
                self.message = "找不到 BBDown.exe"
                return False, self.message
            self.stop_locked()
            self.scan_mode = mode
            before = bbdown_credential_signature(mode)
            try:
                self.qrcode_path.unlink(missing_ok=True)
                self.proc = subprocess.Popen(
                    [str(BB_DOWN), BB_LOGIN_COMMANDS[mode]],
                    cwd=str(BB_DOWN.parent),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW)
            except Exception as exc:
                self.message = f"启动登录失败：{exc}"
                return False, self.message
            self.active = True
            self.message = f"正在获取 {BB_LOGIN_LABELS[mode]} 二维码…"
            self.started_at = time.time()
            threading.Thread(target=self._watch, args=(self.proc, mode, before), daemon=True).start()
            return True, self.message

    def stop_locked(self):
        if self.proc and self.proc.poll() is None:
            kill_process(self.proc)
        self.proc = None
        self.active = False

    def cancel(self):
        with self.lock:
            self.cancel_locked()

    def cancel_locked(self):
        self.stop_locked()
        self.message = "已取消登录"
        try:
            self.qrcode_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _watch(self, proc, mode, before):
        while True:
            time.sleep(1.0)
            with self.lock:
                if proc is not self.proc:
                    return
                if proc.poll() is not None:
                    after = bbdown_credential_signature(mode)
                    if after and after != before:
                        self.message = f"{BB_LOGIN_LABELS[mode]} 扫码登录成功"
                    elif mode == "web":
                        self.message = "网页扫码未写入可用登录凭证，请改用 TV 扫码"
                    else:
                        self.message = "未收到新的 TV 登录凭证。请重取二维码，并在手机上确认登录"
                    self.active = False
                    self.proc = None
                    return
                if time.time() - self.started_at > 300:
                    self.message = "二维码已超时，请重新点「登录」"
                    self.stop_locked()
                    return
                if self.qrcode_path.is_file() and self.message.startswith("正在获取"):
                    self.message = f"请用哔哩哔哩 App 扫描 {BB_LOGIN_LABELS[mode]} 二维码，并在手机上确认"

    def state(self):
        with self.lock:
            has_qr = self.active and self.qrcode_path.is_file()
            qr_ts = 0.0
            if has_qr:
                try:
                    qr_ts = self.qrcode_path.stat().st_mtime
                except OSError:
                    has_qr = False
            mode = bbdown_login_mode()
            return {
                "active": self.active,
                "hasQr": has_qr,
                "qrTime": qr_ts,
                "message": self.message,
                "loggedIn": mode is not None,
                "credentialMode": mode,
                "scanMode": self.scan_mode,
            }


LOGIN = LoginManager()


# ---------------------------------------------------------------- 系统操作


def open_path(path: str, select: bool = False) -> bool:
    try:
        p = Path(path)
        if not p.exists():
            return False
        if select and p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)],
                             creationflags=CREATE_NO_WINDOW)
        else:
            target = p if p.is_dir() else p.parent
            os.startfile(str(target))  # type: ignore[attr-defined]
        return True
    except Exception:
        log("打开路径失败: " + traceback.format_exc())
        return False


def choose_directory(initial: str) -> str:
    """弹系统文件夹选择框（用 tkinter，子进程里跑，避免阻塞）。"""
    init = initial if initial and Path(initial).is_dir() else str(DEFAULT_DOWNLOAD_DIR)
    try:
        DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if PORTABLE:
        selected = portable_file_dialog("directory", init)
        return selected[0] if selected else ""
    # 子进程用 print 输出中文路径时，Windows 管道的默认编码是 GBK，
    # 父进程却按 UTF-8 解码，会得到一堆替换字符（之前「选目录后路径乱码」的根因）。
    # 让子进程输出 JSON（默认 ensure_ascii=True，纯 ASCII），父进程再 json.loads，彻底避开编码问题。
    code = (
        "import json, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "r = tk.Tk()\n"
        "r.withdraw()\n"
        "r.attributes('-topmost', True)\n"
        "p = filedialog.askdirectory(initialdir=%r, title='选择视频保存文件夹', mustexist=False)\n"
        "print(json.dumps(p or ''))\n"
    ) % init
    exe = sys.executable or "python"
    try:
        res = subprocess.run([exe, "-c", code], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=300,
                             creationflags=CREATE_NO_WINDOW)
        out = (res.stdout or "").strip()
        if not out:
            return ""
        try:
            return str(json.loads(out))
        except ValueError:
            return out
    except Exception:
        log("选择目录失败: " + traceback.format_exc())
        return ""


def choose_video_files(initial: str):
    start = Path(initial) if initial else DEFAULT_DOWNLOAD_DIR
    if PORTABLE:
        return [Path(name) for name in portable_file_dialog("video", str(start))]
    script = """
import json
import sys
import tkinter as tk
from tkinter import filedialog

root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
paths = filedialog.askopenfilenames(
    parent=root, initialdir=sys.argv[1], title="选择要转成兼容 MP4 的视频",
    filetypes=[("视频文件", sys.argv[2]), ("所有文件", "*.*")],
)
root.destroy()
print(json.dumps(list(paths)))
"""
    patterns = " ".join("*" + suffix for suffix in sorted(MP4_INPUTS))
    result = subprocess.run(
        [sys.executable, "-c", script, str(start if start.is_dir() else Path.home()), patterns],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, creationflags=CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError("无法打开本地视频选择窗口")
    return [Path(name) for name in json.loads(result.stdout)]


def portable_file_dialog(mode, initial):
    with tempfile.TemporaryDirectory(prefix="video-downloader-dialog-") as folder:
        result = Path(folder) / "selection.json"
        subprocess.run([sys.executable, "--file-dialog", mode, initial, str(result)],
                       check=True, timeout=300, creationflags=CREATE_NO_WINDOW)
        return json.loads(result.read_text(encoding="utf-8"))


def browsers_installed():
    found = []
    candidates = {
        "edge": [os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                 os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")],
        "chrome": [os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                   os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe")],
        "firefox": [os.path.expandvars(r"%ProgramFiles%\Mozilla Firefox\firefox.exe"),
                    os.path.expandvars(r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe")],
    }
    for name, paths in candidates.items():
        if any(p and os.path.exists(p) for p in paths):
            found.append(name)
    return found


# ---------------------------------------------------------------- HTTP

HOST = "127.0.0.1"
STATE_LOCK = threading.Lock()


def page_options() -> dict:
    """每个界面各自记住自己的选项，避免互相污染。"""
    root = CONFIG.get("options")
    if not isinstance(root, dict):
        root = {}
    return {name: root.get(name) or {} for name in ("bbdown", "ytdlp", "anich", "silver")}


def ui_version() -> str:
    """界面文件的版本标记。文件一改，浏览器就能知道要刷新。"""
    stamp = 0
    for rel in ("ui/silver.html", "ui/assets/silver.css", "ui/assets/silver.js", "ui/assets/silver-motion.js",
                "ui/bili.html", "ui/general.html", "ui/anich.html",
                "ui/assets/app.css", "ui/assets/app.js"):
        try:
            stamp = max(stamp, int((ASSET_DIR / rel).stat().st_mtime))
        except OSError:
            continue
    return str(stamp)


def build_state(compact=False) -> dict:
    with TASKS_LOCK:
        snapshot = ([task for i, task in enumerate(TASKS)
                     if i >= len(TASKS) - 60 or task["status"] not in FINISHED]
                    if compact else list(TASKS[-60:]))
    tasks = [task_public(t, include_log=not compact) for t in snapshot]
    tasks.reverse()  # 最新任务排前面
    with STATE_LOCK:
        return {
            "ok": True,
            "tools": {
                "bbdown": {"ok": bool(BB_DOWN), "path": str(BB_DOWN or ""),
                           "version": tool_version("bbdown")},
                "ytdlp": {"ok": bool(YT_DLP), "path": str(YT_DLP or ""),
                          "version": tool_version("ytdlp")},
                "ffmpeg": {"ok": bool(FFMPEG), "path": str(FFMPEG or ""),
                           "version": tool_version("ffmpeg")},
                "anich": dict(ANICH_STATUS),
            },
            "loggedIn": bbdown_logged_in(),
            "loginDataPath": login_token_hint(),
            "login": LOGIN.state(),
            "browsers": browsers_installed(),
            "defaultDir": str(DEFAULT_DOWNLOAD_DIR),
            "downloadDir": CONFIG.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR),
            "options": page_options(),
            "uiVersion": ui_version(),
            "tasks": tasks,
            "serverPid": os.getpid(),
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoDownloader/1.0"
    protocol_version = "HTTP/1.1"

    # 静音默认访问日志
    def log_message(self, fmt, *args):
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host))

    def _send(self, code: int, body: bytes, ctype: str):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass

    def _json(self, data, code: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    # ---------------- GET

    def do_GET(self):
        if not self._host_ok():
            self._json({"ok": False, "error": "forbidden"}, 403)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._serve_static("silver.html")
            return
        if path in ("/bili", "/bilibili"):
            self._serve_static("bili.html")
            return
        if path in ("/general", "/ytdlp"):
            self._serve_static("general.html")
            return
        if path in ("/anich", "/anich.html"):
            self._serve_static("anich.html")
            return
        if path.startswith("/assets/"):
            self._serve_static(path[len("/"):])
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path == "/api/state":
            self._json(build_state(compact=query.get("compact") == ["1"]))
            return
        if path == "/api/history":
            status = (query.get("status") or [""])[0]
            if status and status not in FINISHED:
                self._json({"ok": False, "error": "历史记录状态无效"}, 400)
                return
            limit = min(60, max(1, _anich_int((query.get("limit") or ["12"])[0]) or 12))
            offset = min(2147483647, max(0, _anich_int((query.get("offset") or ["0"])[0]) or 0))
            try:
                records, count, total = HISTORY.list(status, limit, offset)
                for record in records:
                    record.pop("options", None)
                self._json({"ok": True, "items": records, "count": count, "total": total})
            except (OSError, sqlite3.Error) as exc:
                log(f"读取下载历史失败：{exc}")
                self._json({"ok": False, "error": "无法读取下载历史"}, 500)
            return
        if path == "/api/qrcode.png":
            self._serve_qrcode()
            return
        if path == "/api/login/state":
            self._json({"ok": True, **LOGIN.state()})
            return
        if path == "/api/task/log":
            tid = (query.get("id") or [""])[0]
            task = find_task(tid)
            if not task:
                self._json({"ok": False, "error": "任务不存在"}, 404)
                return
            self._json({"ok": True, "log": list(task["log"])})
            return
        if path.startswith("/api/anich/"):
            self._handle_anich_get(path, query)
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def _handle_anich_get(self, path: str, query: dict):
        """AniCh 的 GET 接口：搜索番剧 / 剧集列表 / 线路列表。出错统一转成中文错误。"""
        def arg(name, default=""):
            return (query.get(name) or [default])[0]

        try:
            if path == "/api/anich/search":
                data = anich_search(arg("q"), _anich_int(arg("skip", "0")) or 0)
            elif path == "/api/anich/episodes":
                bid = _anich_int(arg("id"))
                if bid is None:
                    self._json({"ok": False, "error": "番剧 ID 无效"})
                    return
                data = {"id": bid, "items": anich_episodes(bid)}
            elif path == "/api/anich/lines":
                bid = _anich_int(arg("id"))
                episode = _anich_int(arg("ep"))
                if bid is None or episode is None:
                    self._json({"ok": False, "error": "番剧 ID 或集数无效"})
                    return
                data = {"id": bid, "episode": episode}
                data.update(anich_lines(bid, episode))
            else:
                self._json({"ok": False, "error": "not found"}, 404)
                return
            data["ok"] = True
            self._json(data)
        except Exception as exc:
            log(f"AniCh 接口出错：{exc}")
            self._json({"ok": False, "error": str(exc)})

    def _serve_static(self, rel: str):
        try:
            root = UI_DIR.resolve()
            target = (UI_DIR / rel).resolve()
            if root not in target.parents and target != root:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if not target.is_file():
                self._send(404, f"界面文件缺失：{rel}".encode("utf-8"),
                           "text/plain; charset=utf-8")
                return
            body = target.read_bytes()
        except OSError as exc:
            self._send(500, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",
                                                  "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self._send(200, body, ctype)

    def _serve_qrcode(self):
        try:
            with LOGIN.lock:
                body = LOGIN.qrcode_path.read_bytes() if LOGIN.active else None
            if not body:
                self._json({"ok": False, "error": "还没有二维码"}, 404)
                return
        except FileNotFoundError:
            self._json({"ok": False, "error": "还没有二维码"}, 404)
            return
        except OSError:
            self._json({"ok": False, "error": "读取二维码失败"}, 500)
            return
        self._send(200, body, "image/png")

    # ---------------- POST

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (not self._host_ok() or self.headers.get("Sec-Fetch-Site") == "cross-site"
                or origin and origin.lower() != "http://" + self.headers["Host"].lower()):
            self._json({"ok": False, "error": "forbidden"}, 403)
            return
        path = urlparse(self.path).path
        data = self._read_json()

        try:
            if path == "/api/start":
                self._json(self.handle_start(data))
            elif path == "/api/cancel":
                self._json(self.handle_cancel(data))
            elif path == "/api/retry":
                self._json(self.handle_retry(data))
            elif path == "/api/history/retry":
                record = HISTORY.get(str(data.get("id") or ""))
                if not record:
                    self._json({"ok": False, "error": "历史记录不存在"}, 404)
                else:
                    self._json(self.retry_task(record, record["options"], force_new=True))
            elif path == "/api/history/delete":
                record_id = data.get("id")
                if data.get("all") is True:
                    self._json({"ok": True, "count": HISTORY.remove(None)})
                elif isinstance(record_id, str) and record_id:
                    self._json({"ok": True, "count": HISTORY.remove(record_id)})
                else:
                    self._json({"ok": False, "error": "请选择要删除的历史记录"}, 400)
            elif path == "/api/history/open":
                record = HISTORY.get(str(data.get("id") or ""))
                target = (record.get("file") or record.get("dir")) if record else ""
                self._json({"ok": True} if target and open_path(target, select=bool(record.get("file")))
                           else {"ok": False, "error": "文件或文件夹已不存在"})
            elif path == "/api/clear":
                self._json(self.handle_clear(data))
            elif path == "/api/open":
                self._json(self.handle_open(data))
            elif path == "/api/choose-dir":
                self._json(self.handle_choose_dir(data))
            elif path == "/api/convert-local":
                self._json(self.handle_local_conversion(data))
            elif path == "/api/login/start":
                ok, msg = LOGIN.start(data.get("mode", "tv"))
                TOOL_VERSIONS.pop("bbdown", None)
                self._json({"ok": ok, "message": msg})
            elif path == "/api/login/cancel":
                LOGIN.cancel()
                self._json({"ok": True})
            elif path == "/api/login/logout":
                self._json(self.handle_logout())
            elif path == "/api/settings":
                self._json(self.handle_settings(data))
            elif path == "/api/anich/start":
                self._json(self.handle_anich_start(data))
            elif path == "/api/shutdown":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:
            log("请求出错: " + traceback.format_exc())
            self._json({"ok": False, "error": str(exc)}, 500)

    # ---------------- 业务处理

    def handle_start(self, data: dict):
        raw_urls = data.get("urls") or []
        if isinstance(raw_urls, str):
            raw_urls = raw_urls.splitlines()
        entries = []
        for item in raw_urls:
            for line in str(item).splitlines():
                u = normalize_url(line)
                if not u:
                    continue
                if not is_safe_target(u):
                    return {"ok": False, "error": f"无法识别的链接：{u[:80]}"}
                entries.append(u)
        if not entries:
            return {"ok": False, "error": "请先粘贴视频链接"}

        options = {
            "mode": data.get("mode") or "auto",
            "kind": data.get("kind") or "video",
            "quality": data.get("quality") or "best",
            "dir": _clean_dir(data.get("dir") or str(DEFAULT_DOWNLOAD_DIR)),
            "page": (data.get("page") or "").strip(),
            "encoding": (data.get("encoding") or "avc,hevc,av1").strip(),
            "browser": data.get("browser") or "none",
            "audio_format": data.get("audioFormat") or "mp3",
            "container": data.get("container") or "auto",
            "threads": data.get("threads") or "8",
            "extra": (data.get("extra") or "").strip(),
            "no_playlist": bool(data.get("noPlaylist")),
        }
        compatible = data.get("compatibleMp4") is True and options["kind"] == "video"
        if compatible:
            options.update(container="mp4", compatible_mp4=True)
        mp4_codec = "h264" if compatible else data.get("mp4Codec")
        if options["kind"] != "audio" and options["container"] == "mp4" and mp4_codec is not None:
            if not isinstance(mp4_codec, str) or mp4_codec not in ("copy", *MP4_ENCODERS):
                return {"ok": False, "error": "MP4 视频编码无效"}
            if mp4_codec != "copy" and not FFMPEG:
                return {"ok": False, "error": "选择此编码需要安装 ffmpeg"}
            options["mp4_codec"] = mp4_codec
        # 保存为下次默认（每个界面分开记）
        source = data.get("source") or "bbdown"
        if source not in ("bbdown", "ytdlp", "anich", "silver"):
            source = "bbdown"
        try:
            Path(options["dir"]).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"保存目录不可用：{exc}"}

        root = CONFIG.get("options")
        if not isinstance(root, dict):
            root = {}
        if not any(k in root for k in ("bbdown", "ytdlp", "anich", "silver")):
            root = {"bbdown": {}, "ytdlp": {}, "anich": {}}
        root[source] = options
        CONFIG["options"] = root
        CONFIG["download_dir"] = options["dir"]
        save_config()

        created = create_tasks(entries, options)
        return {"ok": True, "count": len(created), "ids": created,
                "engine": [{"url": e, "engine": ("bbdown" if (options["mode"] == "bbdown" or (options["mode"] == "auto" and detect_platform(e) == "bilibili")) else "ytdlp")} for e in entries]}

    def handle_anich_start(self, data: dict):
        """创建 AniCh 下载任务。picks 里 url 为空的表示让后端自动选线路（多集 / 整季）。"""
        bid = _anich_int(data.get("id"))
        if bid is None:
            return {"ok": False, "error": "番剧 ID 无效"}
        compatible = data.get("compatibleMp4") is True
        if compatible and not FFMPEG:
            return {"ok": False, "error": "兼容 MP4 需要安装 ffmpeg"}
        series_title = (data.get("title") or "").strip() or f"番剧 {bid}"
        cover = str(data.get("cover") or "").strip()[:2048]
        root = _clean_dir(data.get("dir") or CONFIG.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR))
        try:
            Path(root).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"保存目录不可用：{exc}"}

        raw_picks = data.get("picks")
        if not isinstance(raw_picks, list) or not raw_picks:
            return {"ok": False, "error": "请先选择要下载的集数"}

        jobs = []
        for pick in raw_picks[:300]:
            if not isinstance(pick, dict):
                continue
            episode = _anich_int(pick.get("episode"))
            if episode is None:
                continue
            url = str(pick.get("url") or "").strip()
            if url and not _anich_is_video_url(url):
                return {"ok": False, "error": "所选线路地址无效，请重新选择线路"}
            line_key = str(pick.get("lineKey") or "")
            if line_key and not re.fullmatch(r"[0-9a-f]{64}", line_key):
                return {"ok": False, "error": "线路标识无效，请重新选择线路"}
            ep_title = str(pick.get("epTitle") or "").strip()
            kind = str(pick.get("kind") or "").strip()
            if not kind:
                kind = "hls" if ".m3u8" in url.lower() else "file"
            label = _anich_episode_label({"episode": episode, "epTitle": ep_title})
            jobs.append({
                "id": bid,
                "seriesTitle": series_title,
                "episode": episode,
                "epTitle": ep_title,
                "url": url,
                "caption": str(pick.get("caption") or "").strip(),
                "lineIndex": _anich_int(pick.get("index")),
                "lineKey": line_key,
                "cover": cover,
                "kind": kind,
                "dir": root,
                "taskTitle": f"{series_title} · {label}",
            })
            if compatible:
                jobs[-1].update(mp4_codec="h264", compatible_mp4=True)
        if not jobs:
            return {"ok": False, "error": "没有有效的集数"}

        # 记住这次用的保存目录，下次打开页面直接回填
        opts_root = CONFIG.get("options")
        if not isinstance(opts_root, dict):
            opts_root = {}
        if not any(k in opts_root for k in ("bbdown", "ytdlp", "anich", "silver")):
            opts_root = {"bbdown": {}, "ytdlp": {}, "anich": {}}
        opts_root["anich"] = {"dir": root, "compatible_mp4": compatible}
        CONFIG["options"] = opts_root
        CONFIG["download_dir"] = root
        save_config()

        ids = create_anich_tasks(jobs)
        return {"ok": True, "count": len(ids), "ids": ids}

    def handle_cancel(self, data: dict):
        tid = data.get("id", "")
        if tid == "all":
            for t in list(TASKS):
                self.cancel_task(t)
            return {"ok": True}
        task = find_task(tid)
        if not task:
            return {"ok": False, "error": "任务不存在"}
        self.cancel_task(task)
        return {"ok": True}

    @staticmethod
    def cancel_task(task):
        with TASKS_LOCK:
            if task["status"] in FINISHED or task["cancel"]:
                return
            task["cancel"] = True
            task["stage"] = "正在取消"
            proc = task.get("proc")
        kill_process(proc)

    def handle_retry(self, data: dict):
        task = find_task(data.get("id", ""))
        if not task:
            return {"ok": False, "error": "任务不存在"}
        return self.retry_task(task, task["opts"])

    @staticmethod
    def retry_task(task, options, force_new=False):
        options = dict(options)
        # 老历史记录里可能存着乱码路径；重试/重新下载时一并修正，避免再建乱码文件夹
        options["dir"] = _clean_dir(options.get("dir") or CONFIG.get("download_dir"))
        if options.get("originalDir"):
            options["originalDir"] = _clean_dir(options["originalDir"])
        if force_new and task["engine"] != "ffmpeg":
            # Use a fresh directory when a successful download already exists.
            # The original output and concurrent retries can then coexist.
            if task["status"] == "done" or task.get("file"):
                target = Path(options.get("originalDir") or options["dir"])
                target.mkdir(parents=True, exist_ok=True)
                output = Path(tempfile.mkdtemp(prefix="重新下载-", dir=target))
                options.update(dir=str(output), originalDir=str(target))
        with TASKS_LOCK:
            tid = f"t{NEXT_ID[0]}"
            NEXT_ID[0] += 1
            fresh = new_task(task["url"], task["engine"], task["platform"], options)
            fresh["id"] = tid
            fresh["title"] = task["title"]
            TASKS.append(fresh)
        threading.Thread(target=run_task, args=(tid,), daemon=True).start()
        return {"ok": True, "id": tid}

    def handle_clear(self, data: dict):
        global TASKS
        engine = data.get("engine") or ""
        with TASKS_LOCK:
            TASKS = [t for t in TASKS
                     if not (t["status"] in ("done", "error", "canceled")
                             and (not engine or t["engine"] == engine))]
        return {"ok": True}

    def handle_open(self, data: dict):
        tid = data.get("id", "")
        path = data.get("path", "")
        if tid:
            task = find_task(tid)
            if task and task["file"]:
                return {"ok": open_path(task["file"], select=True)}
            if task and task["opts"].get("dir"):
                return {"ok": open_path(task["opts"]["dir"])}
            return {"ok": False, "error": "还没有生成文件"}
        target = path or str(DEFAULT_DOWNLOAD_DIR)
        return {"ok": open_path(target)}

    def handle_choose_dir(self, data: dict):
        current = data.get("current") or CONFIG.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
        chosen = choose_directory(current)
        return {"ok": True, "path": chosen}

    def handle_local_conversion(self, data: dict):
        if not FFMPEG:
            return {"ok": False, "error": "转换本地视频需要安装 ffmpeg"}
        paths = choose_video_files(str(data.get("current") or CONFIG.get("download_dir") or ""))
        if any(not path.is_file() or path.suffix.lower() not in MP4_INPUTS for path in paths):
            return {"ok": False, "error": "请选择可读取的 MP4、MKV、WebM 或其他支持的视频文件"}
        ids = queue_local_conversions(dict.fromkeys(paths))
        return {"ok": True, "count": len(ids), "ids": ids}

    def handle_logout(self):
        removed = []
        with LOGIN.lock:
            LOGIN.cancel_locked()
            paths = {*bbdown_data_paths(), bbdown_tv_data(), APP_DIR / "BBDownTV.data"}
            for p in paths:
                try:
                    p.unlink()
                    removed.append(str(p))
                except FileNotFoundError:
                    continue
                except OSError:
                    log(f"退出登录时无法删除 {p.name}")
            if bbdown_logged_in():
                LOGIN.message = "退出失败，BBDown 的登录凭证仍被占用或无法移除"
                return {"ok": False, "error": LOGIN.message}
            LOGIN.message = "已退出登录"
        TOOL_VERSIONS.pop("bbdown", None)
        return {"ok": True, "loggedIn": False, "removed": removed}

    def handle_settings(self, data: dict):
        if "downloadDir" in data:
            CONFIG["download_dir"] = _clean_dir(data["downloadDir"])
        if "options" in data and isinstance(data["options"], dict):
            options = data["options"]
            for block in options.values():
                if isinstance(block, dict) and "dir" in block:
                    block["dir"] = _clean_dir(block["dir"])
            CONFIG["options"] = options
        save_config()
        return {"ok": True}


# ---------------------------------------------------------------- 启动


def pick_port(start: int = DEFAULT_PORT, tries: int = 20) -> int:
    import socket
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((HOST, port))
                return port
            except OSError:
                continue
    raise RuntimeError("没有可用端口")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


_INSTANCE_MUTEX = None


def _acquire_instance_mutex():
    """同一个目录只允许一个服务实例（Windows 命名互斥量）。
    两个进程同时监听同一个端口时，页面请求会随机落到不同进程，
    任务和状态看起来时有时无；双击过快时最容易触发。"""
    global _INSTANCE_MUTEX
    if not IS_WINDOWS:
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        key = hashlib.sha256(str(ROOT_DIR).casefold().encode("utf-8")).hexdigest()[:32]
        handle = kernel32.CreateMutexW(None, False, "Local\\VideoDownloaderServer-" + key)
        if not handle:
            return True
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _INSTANCE_MUTEX = handle
        return True
    except Exception:
        log("单实例检查失败，继续启动：" + traceback.format_exc())
        return True


def main(on_listen=None):
    setup_file_logging()
    if not _acquire_instance_mutex():
        log("已有下载器服务在运行，本次启动取消")
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log("=" * 50)
    log("视频下载器启动")
    log(f"BBDown: {BB_DOWN}")
    log(f"yt-dlp: {YT_DLP}")
    log(f"ffmpeg: {FFMPEG}")

    try:
        DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    port = pick_port()
    httpd = Server((HOST, port), Handler)
    url = f"http://{HOST}:{port}/"
    log(f"服务地址: {url}")
    if on_listen:
        on_listen(url)

    # AniCh 接口可用性探测放到后台线程，不会拖慢界面打开速度
    threading.Thread(target=anich_probe_loop, daemon=True).start()

    if "--no-browser" not in sys.argv:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        LOGIN.cancel()
        for t in list(TASKS):
            kill_process(t.get("proc"))
        log("服务已退出")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        setup_file_logging()
        log("启动失败:\n" + traceback.format_exc())
        raise
