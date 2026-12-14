"""Windows portable launcher and first-run setup."""

import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import tkinter as tk
import urllib.request
import webbrowser
import zipfile
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, ttk

import server


TOOLS = (
    ("BBDown", "https://github.com/nilaoda/BBDown/releases/download/1.6.3/BBDown_1.6.3_20240814_win-x64.zip",
     ("BBDown.exe",)),
    ("yt-dlp", "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe", ("yt-dlp.exe",)),
    ("FFmpeg", "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
     ("ffmpeg.exe", "ffprobe.exe")),
)


def download_tool(url, names, tools_dir, report):
    with tempfile.TemporaryDirectory(prefix=".setup-", dir=tools_dir) as directory:
        work = Path(directory)
        download = work / "download"
        with server._urlopen_with_proxy_fallback(url, {}, timeout=35) as response, download.open("wb") as output:
            total = int(response.headers.get("Content-Length") or 0)
            received = 0
            while chunk := response.read(512 * 1024):
                output.write(chunk)
                received += len(chunk)
                report(min(100, int(received * 100 / total)) if total else None)
        if url.endswith(".zip"):
            with zipfile.ZipFile(download) as archive:
                for name in names:
                    entry = next(member for member in archive.namelist() if PurePosixPath(member).name == name)
                    with archive.open(entry) as source, (work / name).open("wb") as output:
                        shutil.copyfileobj(source, output)
        else:
            download.rename(work / names[0])
        for name in names:
            with (work / name).open("rb") as binary:
                if binary.read(2) != b"MZ":
                    raise ValueError(f"{name} 不是 Windows 程序")
        for name in names:
            if not (tools_dir / name).exists():
                (work / name).replace(tools_dir / name)


def prepare_tools(tools_dir):
    missing = [(label, url, names) for label, url, names in TOOLS
               if not all((tools_dir / name).is_file() for name in names)]
    if not missing:
        return
    tools_dir.mkdir(parents=True, exist_ok=True)
    window = tk.Tk()
    window.title("视频下载器 · 首次准备")
    window.resizable(False, False)
    window.protocol("WM_DELETE_WINDOW", lambda: None)
    panel = ttk.Frame(window, padding=20)
    panel.pack()
    status = tk.StringVar(value="正在准备下载工具…")
    ttk.Label(panel, textvariable=status, wraplength=380).pack(anchor="w")
    ttk.Label(panel, text="工具从各项目的官方发布地址下载，只需准备一次。").pack(anchor="w", pady=(8, 12))
    progress = ttk.Progressbar(panel, length=380)
    progress.pack()
    updates = queue.Queue()

    def install():
        failures = []
        for label, url, names in missing:
            updates.put((f"正在下载 {label}…", 0))
            try:
                download_tool(url, names, tools_dir, lambda percent: updates.put((None, percent)))
            except Exception as exc:
                failures.append(label)
                server.log(f"下载 {label} 失败：{exc}")
        updates.put((None, failures))

    def refresh():
        while not updates.empty():
            title, value = updates.get_nowait()
            if isinstance(value, list):
                if value:
                    messagebox.showwarning("工具下载未完成",
                                           "未能准备 " + "、".join(value) + "。关闭下载器后重新打开可重试。",
                                           parent=window)
                window.destroy()
                return
            if title:
                status.set(title)
            if value is not None:
                progress["value"] = value
        window.after(80, refresh)

    threading.Thread(target=install, daemon=True).start()
    window.after(80, refresh)
    window.mainloop()


def file_dialog(mode, initial, result):
    window = tk.Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    start = initial if Path(initial).is_dir() else str(server.ROOT_DIR)
    try:
        if mode == "directory":
            folder = filedialog.askdirectory(parent=window, initialdir=start, title="选择视频保存文件夹")
            selected = [folder] if folder else []
        else:
            patterns = " ".join("*" + suffix for suffix in sorted(server.MP4_INPUTS))
            selected = filedialog.askopenfilenames(parent=window, initialdir=start, title="选择要转换的视频",
                                                   filetypes=[("视频文件", patterns), ("所有文件", "*.*")])
        Path(result).write_text(json.dumps(selected, ensure_ascii=False), encoding="utf-8")
    finally:
        window.destroy()


def existing_service(marker):
    try:
        url, pid = json.loads(marker.read_text(encoding="utf-8"))
        if not re.fullmatch(r"http://127\.0\.0\.1:87\d\d/", url):
            return None
        with server._DIRECT_OPENER.open(url + "api/state?compact=1", timeout=2) as response:
            if json.load(response).get("serverPid") == pid:
                return url
    except (OSError, ValueError, TypeError):
        pass
    return None


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--file-dialog" and sys.argv[2] in ("directory", "video"):
        file_dialog(*sys.argv[2:])
        return
    marker = server.APP_DIR / "service.json"
    if "--stop" in sys.argv:
        if url := existing_service(marker):
            request = urllib.request.Request(url + "api/shutdown", data=b"{}",
                                             headers={"Content-Type": "application/json"})
            with server._DIRECT_OPENER.open(request, timeout=5):
                pass
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    key = hashlib.sha256(str(server.ROOT_DIR).casefold().encode()).hexdigest()
    mutex = kernel.CreateMutexW(None, False, "Local\\VideoDownloader-" + key)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:
            if url := existing_service(marker):
                if "--no-browser" not in sys.argv:
                    webbrowser.open(url)
            return
        marker.unlink(missing_ok=True)
        server.setup_file_logging()
        prepare_tools(server.ROOT_DIR / "tools")
        server.BB_DOWN = server.find_tool("bbdown")
        server.YT_DLP = server.find_tool("ytdlp")
        server.FFMPEG = server.find_tool("ffmpeg")
        server.LOGIN = server.LoginManager()

        def on_listen(url):
            marker.write_text(json.dumps([url, os.getpid()]), encoding="utf-8")

        try:
            server.main(on_listen)
        finally:
            marker.unlink(missing_ok=True)
    finally:
        kernel.CloseHandle(mutex)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        messagebox.showerror("视频下载器", str(error))
        raise
