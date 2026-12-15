param(
    [string]$Exe = "D:\DouBao\PDFModify\delivery\PDFModify\PDFModify.exe",
    [string]$Pdf = "D:\DouBao\PDFModify\tests\samples\sample_A.pdf",
    [string]$Out = "D:\DouBao\PDFModify\tests\shots\P1_packaged.png",
    [int]$WaitMs = 3500,
    [int]$Width = 1500,
    [int]$Height = 940
)

# 用 PrintWindow 直接抓窗口内容：不依赖"把窗口抢到前台"，
# 后台进程调 SetForegroundWindow 会被 Windows 拦住（抓到的会是别的程序）。
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Drawing.Common -ErrorAction SilentlyContinue
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PwCap {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
}
"@

$argsList = @()
if ($Pdf) { $argsList += $Pdf }
$proc = Start-Process -FilePath $Exe -ArgumentList $argsList -PassThru
Start-Sleep -Milliseconds $WaitMs

$proc.Refresh()
for ($i = 0; $i -lt 24 -and $proc.MainWindowHandle -eq 0; $i++) {
    Start-Sleep -Milliseconds 250
    $proc.Refresh()
}
if ($proc.MainWindowHandle -eq 0) {
    "window not ready (pid=$($proc.Id))"
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    exit 1
}

$h = $proc.MainWindowHandle
# 不激活窗口，只把尺寸摆好（SWP_NOACTIVATE = 0x0010）
[PwCap]::SetWindowPos($h, [IntPtr]::new(0), 40, 40, $Width, $Height, 0x0014) | Out-Null
Start-Sleep -Milliseconds 1200

$r = New-Object PwCap+RECT
[PwCap]::GetWindowRect($h, [ref]$r) | Out-Null
$w = $r.R - $r.L
$ht = $r.B - $r.T
$bmp = New-Object System.Drawing.Bitmap($w, $ht)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
$ok = [PwCap]::PrintWindow($h, $hdc, 2)   # 2 = PW_RENDERFULLCONTENT
$g.ReleaseHdc($hdc)
$g.Dispose()
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()

"captured $Out  (${w}x${ht})  printwindow=$ok  pid=$($proc.Id)"
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue