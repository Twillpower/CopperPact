# Windows / PowerShell 7. Render an offline walkthrough from checked scenarios.
param([string]$Target = 'runs/demo')
$ErrorActionPreference = 'Stop'
python -B -X utf8 -S -m tools.preview
if ($LASTEXITCODE) { throw 'Review the changed scenarios before rendering.' }
Add-Type -AssemblyName System.Drawing
[void][IO.Directory]::CreateDirectory($Target)
$cards = @(
    @('保留 30 W 功率级，想在 24 V 持续吸收 2 A', '24 V  ×  2 A  =  48 W', '超出 18 W。拒绝变更，保留原始要求。', '#FFAA79', '01   /   T15'),
    @('换用独立的台架样例，核对功率输入图', '21 PARTS    55 PINS    16 NETS', 'P4 重开记录符合逐脚预期。保护尚未接入，禁止上电。', '#67E1C0', '02   /   P4'),
    @('交换反馈输入，原生 DRC 能发现吗？', 'U1.5  →  FB_NEG     U1.6  →  I_SET', 'P4 真实反例的 DRC 结果为空。继续检查引脚意图。', '#FFCC82', '03   /   DRC'),
    @('逐脚比对，定位到 U1 的两个错接点', 'U1.5  →  I_SET      U1.6  →  FB_NEG', '上方是设计预期。与反例不符，拒绝通过。', '#FFAA79', '04   /   CHECK')
)
function Write-Label([string]$Label, [int]$X, [int]$Y, [int]$Size, [string]$Color, [string]$Family) {
    $font = [Drawing.Font]::new($Family, $Size, [Drawing.FontStyle]::Bold, [Drawing.GraphicsUnit]::Pixel)
    $ink = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml($Color))
    try {
        if ($g.MeasureString($Label, $font).Width + $X -gt 998) { throw "Overflow $Label" }
        $g.DrawString($Label, $font, $ink, $X, $Y)
    } finally {
        $font.Dispose()
        $ink.Dispose()
    }
}
$output = [IO.MemoryStream]::new()
for ($n = 0; $n -lt $cards.Count; $n++) {
    $card = $cards[$n]
    $bmp = [Drawing.Bitmap]::new(1024, 356)
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.Clear([Drawing.ColorTranslator]::FromHtml('#000033'))
    $g.TextRenderingHint = [Drawing.Text.TextRenderingHint]::AntiAliasGridFit
    for ($i = 0; $i -lt 4; $i++) {
        $color = if ($i -eq $n) { $card[3] } else { '#31485A' }
        $bar = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml($color))
        $g.FillRectangle($bar, 48 + 234 * $i, 310, 222, 6)
        $bar.Dispose()
    }
    Write-Label 'COPPERPACT   /   LOADLAB 30' 44 32 23 '#FFAA79' 'Consolas'
    Write-Label '离线重放' 448 30 21 '#A6BBD1' 'Microsoft YaHei'
    Write-Label $card[4] 784 32 23 '#A6BBD1' 'Consolas'
    Write-Label $card[0] 41 85 35 '#F5F7FC' 'Microsoft YaHei'
    Write-Label $card[1] 42 154 42 $card[3] 'Consolas'
    Write-Label $card[2] 44 235 26 '#D4DFE9' 'Microsoft YaHei'
    $g.Dispose()
    $frame = [IO.MemoryStream]::new()
    $bmp.Save($frame, [Drawing.Imaging.ImageFormat]::Gif)
    $bmp.Dispose()
    $data = $frame.ToArray()
    $frame.Dispose()
    # GDI+ encodes one indexed image. Move its global palette to each local
    # image descriptor so each scene retains its own colors. Keep LZW intact.
    if (!($data[10] -band 128)) { throw 'Missing GIF palette' }
    $size = $data[10] -band 7
    $palette = 3 * (2 -shl $size)
    $pos = 13 + $palette
    while ($data[$pos] -eq 33) {
        $pos += 2
        while ($data[$pos]) { $pos += 1 + $data[$pos] }
        $pos++
    }
    if ($data[$pos] -ne 44 -or ($data[$pos+9] -band 128) -or $data[-1] -ne 59) { throw 'Unexpected GIF frame' }
    if ($n -eq 0) {
        $output.Write([Text.Encoding]::ASCII.GetBytes('GIF89a'))
        $output.Write($data, 6, 4)
        $output.Write([byte[]](112,0,0,33,255,11))
        $output.Write([Text.Encoding]::ASCII.GetBytes('NETSCAPE2.0'))
        $output.Write([byte[]](3,1,0,0,0))
    }
    # Each card stays visible for four seconds (400 centiseconds).
    $output.Write([byte[]](33,249,4,4,144,1,0,0))
    $output.Write($data, $pos, 9)
    $output.WriteByte(128 -bor $size -bor ($data[$pos+9] -band 64))
    $output.Write($data, 13, $palette)
    $output.Write($data, $pos+10, $data.Length-$pos-11)
}
$output.WriteByte(59)
$path = Join-Path $Target 'demo.gif'
[IO.File]::WriteAllBytes($path, $output.ToArray())
$output.Dispose()
# Decode actual frames for visual inspection, never include these in Git.
$check = [Drawing.Image]::FromFile((Resolve-Path $path).Path)
try {
    $time = [Drawing.Imaging.FrameDimension]::Time
    if ($check.GetFrameCount($time) -ne 4) { throw 'Four frames expected' }
    foreach ($i in 0..3) {
        [void]$check.SelectActiveFrame($time, $i)
        $check.Save((Join-Path $Target "frame-$i.png"), [Drawing.Imaging.ImageFormat]::Png)
    }
} finally {
    $check.Dispose()
}
Get-FileHash $path
