<#
.SYNOPSIS
 Audits a saved receive-side MPEG-TS/video file locally. No upload, network, or source modification.
 Optional reference compares decoded frames and PCM only when the intended source is comparable.
 Supported: Windows PowerShell 5.1 and PowerShell 7; ffmpeg/ffprobe on PATH.
#>
[CmdletBinding()]
param(
 [Parameter(Mandatory=$true)][string]$CapturePath,
 [string]$ReferencePath,
 [string]$ReportPath,
 [switch]$AllowNoAudio
)
$ErrorActionPreference='Stop'
$ffprobe=(Get-Command ffprobe -ErrorAction Stop | Select-Object -First 1).Source
$ffmpeg=(Get-Command ffmpeg -ErrorAction Stop | Select-Object -First 1).Source
$inv=[System.Globalization.CultureInfo]::InvariantCulture
function Num($x) {
 if ($null -eq $x) { return $null }
 $n=0.0
 if ([double]::TryParse([string]$x,[System.Globalization.NumberStyles]::Float,$inv,[ref]$n) -and -not [double]::IsNaN($n) -and -not [double]::IsInfinity($n)) { return $n }
 return $null
}
function Rational($x) {
 $p=([string]$x).Split('/')
 if ($p.Count -ne 2) { return $null }
 $a=Num $p[0]; $b=Num $p[1]
 if ($null -eq $a -or $null -eq $b -or $b -le 0 -or $a -le 0) { return $null }
 return $a/$b
}
function Run-Text([string]$Exe,[string[]]$Arguments) {
 $temp=[System.IO.Path]::GetTempFileName()
 try {
  $out=@(& $Exe @Arguments 2>$temp)
  $rc=$LASTEXITCODE
  $err=[System.IO.File]::ReadAllText($temp)
  return [pscustomobject]@{ exit_code=$rc; text=($out -join "`n"); stderr_lines=@($err -split "`r?`n" | Where-Object { $_.Trim() }).Count }
 } finally { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
}
function Probe-Json([string]$Path,[string[]]$Options) {
 $r=Run-Text $ffprobe (@('-v','error','-of','json')+$Options+@($Path))
 if($r.exit_code -ne 0 -or $r.stderr_lines -gt 0) { throw "ffprobe failed; check the file and decoder (exit $($r.exit_code), $($r.stderr_lines) diagnostic lines)." }
 return ($r.text | ConvertFrom-Json)
}
function Measure-Cadence($frames,[double]$step,[double]$sampleRate=0) {
 $previous=$null; $previousDuration=$null; $first=$null; $last=$null; $missingPts=0; $nonIncreasing=0; $gaps=0; $largest=0.0; $estimate=0; $samples=[int64]0
 foreach($f in $frames) {
  $pts=Num $f.best_effort_timestamp_time
  $nb=Num $f.nb_samples; if($null -ne $nb -and $nb -ge 0){$samples += [int64]$nb}
  if($null -eq $pts){$missingPts++;$previous=$null;$previousDuration=$null;continue}
  if($null -eq $first){$first=$pts}
  $last=$pts
  if($null -ne $previous){
   $delta=$pts-$previous
   if($delta -le 0){$nonIncreasing++}
   if($delta -gt $largest){$largest=$delta}
   $expected=$step
   if($sampleRate -gt 0 -and $null -ne $previousDuration -and $previousDuration -gt 0){$expected=$previousDuration}
   if($expected -gt 0 -and $delta -gt (1.5*$expected)){
     $gaps++
     if($sampleRate -eq 0){$estimate += [Math]::Max(0,[int][Math]::Round($delta/$expected)-1)}
   }
  }
  $previous=$pts
  $duration=Num $f.pkt_duration_time
  if($sampleRate -gt 0 -and $null -ne $nb -and $nb -gt 0){$duration=$nb/$sampleRate}
  $previousDuration=$duration
 }
 return [ordered]@{ decoded_frames=@($frames).Count; first_pts_seconds=$first; last_pts_seconds=$last; missing_pts=$missingPts; nonincreasing_pts=$nonIncreasing; cadence_gaps=$gaps; max_pts_gap_seconds=$largest; estimated_missing_slots=$estimate; decoded_samples_per_channel=$samples }
}
function Get-Qc([string]$Path) {
 $i=Get-Item -LiteralPath $Path -ErrorAction Stop
 if($i.PSIsContainer){throw 'Capture must be a file'}
 $p=$i.FullName
 $stream=Probe-Json $p @('-show_streams','-show_entries','stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels')
 $vid=@($stream.streams | Where-Object {$_.codec_type -eq 'video'} | Select-Object -First 1)
 if($vid.Count -ne 1){ throw 'No video stream found' }
 $aud=@($stream.streams | Where-Object {$_.codec_type -eq 'audio'} | Select-Object -First 1)
 $fps=Rational $vid[0].r_frame_rate
 if($null -eq $fps){$fps=Rational $vid[0].avg_frame_rate}
 $step=0.0;if($null -ne $fps -and $fps -gt 0){$step=1/$fps}
 $vp=Probe-Json $p @('-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time,pkt_duration_time')
 $vf=@($vp.frames | Where-Object { $null -ne $_ })
 $vm=Measure-Cadence $vf $step
 $vm['nominal_fps']=$fps;$vm['width']=$vid[0].width;$vm['height']=$vid[0].height;$vm['codec']=$vid[0].codec_name
 $am=$null
 if($aud.Count -eq 1){
  $sr=Num $aud[0].sample_rate
  $ap=Probe-Json $p @('-select_streams','a:0','-show_frames','-show_entries','frame=best_effort_timestamp_time,pkt_duration_time,nb_samples')
  $af=@($ap.frames | Where-Object {$null -ne $_})
  $am=Measure-Cadence $af 0 $sr
  $am['sample_rate']=$sr;$am['channels']=$aud[0].channels;$am['codec']=$aud[0].codec_name
 }
 $decode=Run-Text $ffmpeg @('-nostdin','-hide_banner','-v','error','-xerror','-err_detect','explode','-i',$p,'-map','0:v:0','-map','0:a:0?','-f','null','-')
 $videoPass=($vm.decoded_frames -gt 0 -and $step -gt 0 -and $vm.missing_pts -eq 0 -and $vm.nonincreasing_pts -eq 0 -and $vm.cadence_gaps -eq 0)
 $audioPass=($null -ne $am -and $am.decoded_frames -gt 0 -and $am.decoded_samples_per_channel -gt 0 -and $am.missing_pts -eq 0 -and $am.nonincreasing_pts -eq 0 -and $am.cadence_gaps -eq 0)
 $pass=$videoPass -and ($audioPass -or ($AllowNoAudio -and $null -eq $am)) -and $decode.exit_code -eq 0 -and $decode.stderr_lines -eq 0
 return [ordered]@{file_name=$i.Name;bytes=$i.Length;video=$vm;audio=$am;decoder_exit_code=$decode.exit_code;decoder_error_lines=$decode.stderr_lines;receiver_qc_pass=[bool]$pass}
}
function Decoded-Hashes([string]$Path) {
 $p=(Get-Item -LiteralPath $Path).FullName
 $r=Run-Text $ffmpeg @('-nostdin','-hide_banner','-v','error','-xerror','-i',$p,'-map','0:v:0','-an','-pix_fmt','yuv420p','-f','framemd5','-')
 if($r.exit_code -ne 0 -or $r.stderr_lines -gt 0){throw 'Reference frame hashing failed'}
 $hashes=@($r.text -split "`r?`n" | Where-Object {$_ -match '^\s*\d+\s*,'} | ForEach-Object {($_.Split(',')[-1]).Trim()})
 if($hashes.Count -eq 0){throw 'No decoded reference frames'}
 $hash=[System.Security.Cryptography.SHA256]::Create()
 try{$sum=[BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::ASCII.GetBytes($hashes -join "`n"))).Replace('-','').ToLowerInvariant()}finally{$hash.Dispose()}
 $a=Run-Text $ffmpeg @('-nostdin','-hide_banner','-v','error','-xerror','-i',$p,'-map','0:a:0','-c:a','pcm_s16le','-f','hash','-hash','sha256','-')
 $audioHash=$null;if($a.exit_code -eq 0 -and $a.stderr_lines -eq 0 -and $a.text -match 'SHA256=([0-9a-fA-F]+)'){$audioHash=$Matches[1].ToLowerInvariant()}
 return [ordered]@{video_frame_count=$hashes.Count;video_hash_sequence_sha256=$sum;audio_pcm_s16le_sha256=$audioHash}
}
$cap=(Get-Item -LiteralPath $CapturePath).FullName
if(-not $ReportPath){$ReportPath=$cap+'.fredo-qc.json'}
$out=[System.IO.Path]::GetFullPath($ReportPath)
if($out -eq $cap){throw 'Report cannot overwrite the capture'}
if(Test-Path -LiteralPath $out){throw 'Report already exists; choose a new filename'}
$result=[ordered]@{version='0.1-lab';utc_checked=(Get-Date).ToUniversalTime().ToString('o');mode='RECEIVER_QC_ONLY';capture=$null;reference=$null;comparison=$null;verdict='INCONCLUSIVE';notes=@('Receiver PTS cadence is not transport sequence integrity or source frame count. VFR and intentional cadence changes can create gaps.','FFplay dropped-frame counter and -noframedrop are not transport integrity proof.','No reference source means end-to-end losslessness is unproven. No network or upload.')}
try{
 $result.capture=Get-Qc $cap
 $result.verdict=if($result.capture.receiver_qc_pass){'PASS_RECEIVER_QC_ONLY'}else{'CHECK_FAILED_OR_INCONCLUSIVE'}
 if($ReferencePath){
  $ref=(Get-Item -LiteralPath $ReferencePath).FullName
  if($out -eq $ref){throw 'Report cannot overwrite the reference'}
  $result.mode='DECODED_REFERENCE_COMPARISON'
  $result.reference=Get-Qc $ref
  $ch=Decoded-Hashes $cap;$rh=Decoded-Hashes $ref
  $sameVideo=$ch.video_frame_count -eq $rh.video_frame_count -and $ch.video_hash_sequence_sha256 -eq $rh.video_hash_sequence_sha256 -and $result.capture.video.width -eq $result.reference.video.width -and $result.capture.video.height -eq $result.reference.video.height
  $sameAudio=$false
  if($null -ne $result.capture.audio -and $null -ne $result.reference.audio){
    $sameAudio=$null -ne $ch.audio_pcm_s16le_sha256 -and $ch.audio_pcm_s16le_sha256 -eq $rh.audio_pcm_s16le_sha256 -and $result.capture.audio.sample_rate -eq $result.reference.audio.sample_rate -and $result.capture.audio.channels -eq $result.reference.audio.channels -and $result.capture.audio.decoded_samples_per_channel -eq $result.reference.audio.decoded_samples_per_channel
  }elseif($AllowNoAudio -and $null -eq $result.capture.audio -and $null -eq $result.reference.audio){$sameAudio=$true}
  $result.comparison=[ordered]@{video_exact_decoded_sequence=[bool]$sameVideo;audio_exact_decoded_pcm=[bool]$sameAudio;capture_hash=$ch;reference_hash=$rh}
  $result.verdict=if($result.capture.receiver_qc_pass -and $result.reference.receiver_qc_pass -and $sameVideo -and $sameAudio){'PASS_REFERENCE_DECODED_COMPARISON'}else{'REFERENCE_MISMATCH_OR_INCONCLUSIVE'}
 }
}catch{
 $result.verdict='CHECK_FAILED_OR_INCONCLUSIVE'
 $result['error']=$_.Exception.Message
}
$result | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $out -Encoding UTF8
Write-Host ("Fredo QC: "+$result.verdict)
Write-Host ("Report: "+$out)
if($result.verdict -notmatch '^PASS_'){exit 2}
exit 0
