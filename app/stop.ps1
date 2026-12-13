# 视频下载器 - 关闭脚本
# 由「关闭下载器.bat」调用：找到正在运行的服务进程并结束它。
# 用两种方式定位进程，确保能关干净（之前只按端口找会漏）。

$found = $false

# 方式一：按监听端口找
$ports = 8791..8796
foreach ($p in $ports) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
        if ($conn) {
            $procId = $conn.OwningProcess
            if ($procId) {
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                $found = $true
            }
        }
    } catch {
        # 忽略单个端口查询失败
    }
}

# 方式二：按命令行找（更可靠：即使端口被改、或进程卡死也能找到）
try {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*server.py*' } |
        ForEach-Object {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            $found = $true
        }
} catch {
    # 没有 WMI 时忽略
}

Start-Sleep -Seconds 2

# 验证是否真的关掉了
$still = $false
foreach ($p in $ports) {
    $conn = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    if ($conn) { $still = $true }
}

if ($still) {
    Write-Host "警告：仍有服务在运行，可能被其他程序占用。请稍后重试。"
} elseif ($found) {
    Write-Host "视频下载器已关闭。"
} else {
    Write-Host "视频下载器当前没有在运行。"
}
Start-Sleep -Seconds 1
