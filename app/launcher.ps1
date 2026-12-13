# 视频下载器 - 启动脚本
# 由「启动下载器.bat」调用，一般不用手动运行。
# 作用：找到 Python -> 启动后台服务 -> 等它就绪 -> 打开浏览器

$ErrorActionPreference = 'Stop'

$app         = $PSScriptRoot
$serverScript = Join-Path $app 'server.py'
$logFile     = Join-Path $app '日志\server.log'
$ports       = 8791..8796

function Show-Message([string]$text, [string]$title, [string]$kind) {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
        [System.Windows.Forms.MessageBox]::Show($text, $title, 'OK', $kind) | Out-Null
    } catch {
        Write-Host $text
    }
}

function Test-Port([int]$port) {
    # 先用 TCP 快速探测端口是否在监听：端口没开时能立刻返回，
    # 不用等 HTTP 超时（否则每个端口要白等近 1 秒）
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync("127.0.0.1", $port)
        if (-not $task.Wait(150)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-Alive([int]$port) {
    if (-not (Test-Port $port)) { return $false }
    try {
        $req = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$port/api/state")
        $req.Timeout = 2000
        $req.ReadWriteTimeout = 2000
        $req.Proxy = $null
        $resp = $req.GetResponse()
        $stream = $resp.GetResponseStream()
        $reader = New-Object System.IO.StreamReader($stream)
        $body = $reader.ReadToEnd()
        $reader.Close()
        $resp.Close()
        return ($body -match '"ok"\s*:\s*true')
    } catch {
        return $false
    }
}

function Get-RunningUrl {
    foreach ($p in $ports) {
        if (Test-Alive $p) { return "http://127.0.0.1:$p/" }
    }
    return $null
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]

    # 1) py 启动器
    $pyCmd = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pyCmd) {
        try {
            $exe = & $pyCmd.Source -3 -c "import sys;print(sys.executable)" 2>$null
            if ($exe) { $candidates.Add([string]$exe) }
        } catch { }
    }

    # 2) PATH 里的 python
    foreach ($name in @('pythonw.exe', 'python.exe')) {
        $c = Get-Command $name -ErrorAction SilentlyContinue
        if ($c) { $candidates.Add($c.Source) }
    }

    # 3) 常见的用户级安装位置
    $roots = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python'),
        'C:\Python313', 'C:\Python312', 'C:\Python311',
        'C:\Program Files\Python313', 'C:\Program Files\Python312'
    )
    foreach ($root in $roots) {
        if (Test-Path $root) {
            Get-ChildItem $root -Filter 'pythonw.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue |
                ForEach-Object { $candidates.Add($_.FullName) }
        }
    }
    $c = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($c) {
        $w = Join-Path (Split-Path $c.Source -Parent) 'pythonw.exe'
        if (Test-Path $w) { $candidates.Add($w) }
    }

    foreach ($path in $candidates) {
        if (-not $path) { continue }
        if (-not (Test-Path $path)) { continue }
        # 尽量用 pythonw.exe：启动后不弹黑色控制台窗口
        $exeDir = Split-Path $path -Parent
        $w = Join-Path $exeDir 'pythonw.exe'
        if (Test-Path $w) { return $w }
        return $path
    }
    return $null
}

# ---- 1. 已经在运行？直接打开浏览器 ----
$running = Get-RunningUrl
if ($running) {
    Start-Process $running
    exit 0
}

# ---- 2. 检查服务脚本 ----
if (-not (Test-Path $serverScript)) {
    Show-Message "找不到程序文件：`n$serverScript`n`n请确认「下载器」文件夹完整。" '视频下载器' 'Error'
    exit 1
}

# ---- 3. 找 Python ----
$python = Find-Python
if (-not $python) {
    Show-Message "没有找到 Python。`n`n这个界面需要 Python 3 才能运行，请先安装 Python（python.org），安装时勾选 Add to PATH。" '视频下载器' 'Error'
    exit 1
}

# ---- 4. 启动后台服务 ----
try {
    if (-not (Test-Path (Split-Path $logFile -Parent))) {
        New-Item -ItemType Directory -Path (Split-Path $logFile -Parent) -Force | Out-Null
    }
    Start-Process -FilePath $python `
        -ArgumentList @("`"$serverScript`"", '--no-browser') `
        -WorkingDirectory $app `
        -WindowStyle Hidden
} catch {
    Show-Message "启动服务失败：`n$($_.Exception.Message)" '视频下载器' 'Error'
    exit 1
}

# ---- 5. 等它就绪 ----
$url = $null
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 300
    $url = Get-RunningUrl
    if ($url) { break }
}

if (-not $url) {
    $tail = ''
    if (Test-Path $logFile) {
        try { $tail = (Get-Content $logFile -Tail 20 -Encoding UTF8) -join "`r`n" } catch { }
    }
    Show-Message "界面服务没能启动。`n`n日志文件：`n$logFile`n`n最后几行：`n$tail" '视频下载器' 'Error'
    exit 1
}

# ---- 6. 打开浏览器 ----
Start-Process $url
exit 0
