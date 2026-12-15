# 打包态端到端验证：关闭后重开，窗口是否回到上次的位置
# 目录版 / 单文件版都能用（单文件版要等 bootloader 解压完、GUI 子进程起来）
# 用法： pwsh -NoProfile -File tests\verify_packaged_window.ps1
#        pwsh -NoProfile -File tests\verify_packaged_window.ps1 -Src "...\delivery\PDFModify-单文件"
param(
    [string]$Src = "D:\DouBao\PDFModify\delivery\PDFModify",
    [string]$Tmp = "$env:TEMP\pm_win_test"
)

$ErrorActionPreference = "Stop"
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinPos {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
}
"@

function Stop-All() {
    Get-Process PDFModify -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
}

# 单文件版：bootloader 父进程没有窗口，GUI 子进程才是目标，所以按"有窗口的同名进程"找
function Wait-Window([int]$timeoutSec = 25) {
    $end = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $end) {
        $w = Get-Process PDFModify -ErrorAction SilentlyContinue |
             Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
        if ($w) { return $w }
        Start-Sleep -Milliseconds 400
    }
    return $null
}

function Get-Rect([IntPtr]$h) {
    $r = New-Object WinPos+RECT
    [void][WinPos]::GetWindowRect($h, [ref]$r)
    return $r
}

function Close-App($w) {
    [void][WinPos]::PostMessage($w.MainWindowHandle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)   # WM_CLOSE
    for ($i = 0; $i -lt 40; $i++) {
        if (-not (Get-Process PDFModify -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Milliseconds 300
    }
    Stop-All
    return $false
}

Stop-All
if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force }
Copy-Item $Src $Tmp -Recurse
$exe = Join-Path $Tmp "PDFModify.exe"
$cfg = Join-Path $Tmp "config\settings.json"

# ---------- 第一次：挪到固定位置 ----------
Start-Process -FilePath $exe | Out-Null
$w1 = Wait-Window
if (-not $w1) { Write-Output "FAIL 第一次启动没拿到窗口"; Stop-All; exit 1 }
$h1 = $w1.MainWindowHandle

[void][WinPos]::SetWindowPos($h1, [IntPtr]::Zero, 300, 170, 900, 680, 0x0014)
Start-Sleep -Milliseconds 1000
$r1 = Get-Rect $h1

# ---------- 关闭（走正常关窗流程，触发 closeEvent 落盘） ----------
if (-not (Close-App $w1)) { Write-Output "FAIL 第一次进程没正常退出" }
Start-Sleep -Milliseconds 800

$json = Get-Content $cfg -Raw -Encoding UTF8
$saved = ($json | ConvertFrom-Json).window_rect
Write-Output ("配置里的位置: " + ($saved -join ", "))
$savedOk = ($saved.Count -eq 4 -and [math]::Abs($saved[0] - $r1.L) -le 24 -and
            [math]::Abs($saved[1] - $r1.T) -le 40 -and
            [math]::Abs($saved[2] - ($r1.R - $r1.L)) -le 40)
if ($savedOk) { Write-Output "OK  关闭时把位置写进了配置" } else { Write-Output "FAIL 配置里的位置和实际窗口对不上" }

# ---------- 第二次：应该原样回来 ----------
Start-Process -FilePath $exe | Out-Null
$w2 = Wait-Window
if (-not $w2) { Write-Output "FAIL 第二次启动没拿到窗口"; Stop-All; exit 1 }
$r2 = Get-Rect $w2.MainWindowHandle
$dx = [math]::Abs($r2.L - $r1.L)
$dy = [math]::Abs($r2.T - $r1.T)
Write-Output ("第一次窗口 ($($r1.L),$($r1.T)) 大小 $($r1.R-$r1.L)x$($r1.B-$r1.T)")
Write-Output ("第二次窗口 ($($r2.L),$($r2.T)) 大小 $($r2.R-$r2.L)x$($r2.B-$r2.T)")
if ($dx -le 8 -and $dy -le 8) { Write-Output "OK  重开后回到上次的位置" } else { Write-Output "FAIL 重开后位置偏了 $dx,$dy" }

Close-App $w2 | Out-Null
Start-Sleep -Milliseconds 400
Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Output "done"