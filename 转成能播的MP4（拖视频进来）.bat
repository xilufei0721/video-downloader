@echo off
setlocal enabledelayedexpansion
title 转成 Windows 能播的 MP4

if "%~1"=="" goto usage

set "FF="
for %%P in (ffmpeg.exe) do if exist "%%~$PATH:P" set "FF=%%~$PATH:P"
if not defined FF if exist "D:\ytdlp\ffmpeg.exe" set "FF=D:\ytdlp\ffmpeg.exe"
if not defined FF (
  echo [错误] 找不到 ffmpeg，请把 ffmpeg 加入 PATH。
  goto end
)

for %%F in (%*) do (
  set "IN=%%~fF"
  set "OUT=%%~dpnF_windows.mp4"
  if /i "%%~xF"==".mp4" (
    echo.
    echo [跳过] 已经是 mp4 文件: %%~nxF
  ) else (
    echo.
    echo [转换中] %%~nxF
    "!FF!" -y -hide_banner -loglevel error -stats -i "!IN!" -vf "scale='min(1920,iw)':-2:flags=lanczos" -c:v h264_nvenc -preset p6 -rc vbr -cq 23 -b:v 0 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart "!OUT!"
    if not exist "!OUT!" (
      echo [重试] 显卡编码不可用，改用 CPU 编码，会慢一些...
      "!FF!" -y -hide_banner -loglevel error -stats -i "!IN!" -vf "scale='min(1920,iw)':-2:flags=lanczos" -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart "!OUT!"
    )
    if exist "!OUT!" (echo [完成] %%~nF_windows.mp4) else (echo [失败] %%~nxF)
  )
)

:end
echo.
echo 按任意键关闭...
pause >nul
exit /b

:usage
echo.
echo   用法：把下载好的视频文件（webm / mkv / 4K 等）拖到本文件图标上。
echo   会自动转成 Windows 播放器能直接播放的 MP4：
echo     H.264 + AAC，最高 1080P，所有 Windows 播放器都能放。
echo.
echo   一次可以拖多个文件，转换结果在原文件旁边，名字后多 _windows。
echo.
echo 按任意键关闭...
pause >nul
exit /b