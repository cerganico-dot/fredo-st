# Fredo ST - mobile camera LAN test (Windows PowerShell 5.1+).
# No firewall, router, or system configuration is modified.
$ErrorActionPreference = 'Stop'
$ffmpeg = (Get-Command ffmpeg.exe -ErrorAction Stop).Source
$mpv = Get-Command mpv.exe -ErrorAction SilentlyContinue
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.AddressState -eq 'Preferred' -and
    $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)'
} | Select-Object IPAddress, InterfaceAlias)
if ($addresses.Count -eq 0) { throw 'No private IPv4 address found. Connect PC to Wi-Fi or Ethernet first.' }
Write-Host 'Private LAN addresses on this PC:'
for ($i = 0; $i -lt $addresses.Count; $i++) {
    Write-Host ("[{0}] {1} - {2}" -f ($i+1), $addresses[$i].IPAddress, $addresses[$i].InterfaceAlias)
}
$choice = 0
if (-not [int]::TryParse((Read-Host 'Choose the interface on the same network as the phone'), [ref]$choice) -or $choice -lt 1 -or $choice -gt $addresses.Count) {
    throw 'Invalid address selection.'
}
$ip = $addresses[$choice-1].IPAddress
$port = 9000
$previewPort = 12345
$random = New-Object byte[] 16
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($random) } finally { $rng.Dispose() }
$key = -join ($random | ForEach-Object { $_.ToString('x2') })
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$folder = Join-Path $PSScriptRoot "FredoST_$stamp"
New-Item -ItemType Directory -Path $folder | Out-Null
$destination = "srt://${ip}:${port}"
$listener = "srt://${ip}:${port}?mode=listener&latency=1200000&enforced_encryption=1&pbkeylen=32&passphrase=$key"
Write-Host ''
Write-Host 'FREDO ST - LAN receiver' -ForegroundColor Cyan
Write-Host "Server address: $ip"
Write-Host "UDP port: $port"
Write-Host 'SRT mode on phone: Caller'
Write-Host 'SRT latency on phone: 1200 ms'
Write-Host "AES-256 passphrase (private, this session only): $key"
Write-Host "Larix URL (set the remaining SRT fields separately): $destination"
Write-Host "Recording folder: $folder"
Write-Host 'Open the camera stream on the phone once listening begins.'
Write-Host 'Do not forward router ports. Allow Windows firewall only on private networks if prompted.'
Write-Host 'Stop the phone stream first, then press Ctrl+C to stop the receiver if needed.'
if ($mpv) {
    Write-Host 'For preview, open a second PowerShell window after the phone begins:'
    Write-Host "mpv --force-window=yes --demuxer-lavf-format=mpegts udp://127.0.0.1:$previewPort"
}
Push-Location $folder
try {
    $output = "[f=mpegts]capture.ts|[f=mpegts:onfail=ignore]udp://127.0.0.1:${previewPort}?pkt_size=1316"
    $ErrorActionPreference = 'Continue'
    & $ffmpeg -hide_banner -nostdin -loglevel info -stats -i $listener -map 0:v:0 -map '0:a:0?' -c copy -f tee $output 2>&1 | ForEach-Object {
        # Prevent the temporary passphrase from entering console logs or reports.
        $line = "$_".Replace($key, '[REDACTED]')
        Write-Host $line
        Add-Content -LiteralPath 'receiver.log' -Value $line
    }
    Write-Host "FFmpeg exit: $LASTEXITCODE"
} finally { Pop-Location }
