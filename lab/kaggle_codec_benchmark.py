"""Fredo ST reproducible offline codec benchmark; synthetic video/audio only.
Runs on Kaggle CPU or a GitHub Actions runner. Never sends private data.
"""
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import time

FPS = 50
WIDTH, HEIGHT = 1920, 1080
DURATION = 6
PROFILES = [("libx264", "ultrafast", "4M"), ("libx264", "veryfast", "4M"),
            ("libx265", "ultrafast", "4M"), ("libx265", "ultrafast", "2M")]


def run(args, timeout=180):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{args[0]} exited {p.returncode}: {p.stderr[-1000:]}")
    return p


def video_timestamps(path):
    p = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_frames", "-show_entries", "frame=best_effort_timestamp_time",
             "-of", "json", str(path)])
    return [float(f["best_effort_timestamp_time"]) for f in json.loads(p.stdout)["frames"]]


def cadence(path):
    t = video_timestamps(path)
    return {"count": len(t), "interval_ok": len(t) == FPS * DURATION
            and all(abs((b-a) - 1/FPS) < 0.002 for a, b in zip(t, t[1:])),
            "span_seconds": round(t[-1]-t[0], 6) if t else None}


def measure(root, ref, codec, preset, bitrate):
    path = root / (codec + "-" + preset + "-" + bitrate + ".mp4")
    ff = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y"]
    opt = ["-x265-params", "pools=2:frame-threads=1:log-level=error"] if codec == "libx265" else ["-tune", "zerolatency"]
    start = time.monotonic()
    run(ff + ["-i", str(ref), "-map", "0:v:0", "-map", "0:a:0", "-c:v", codec,
              "-preset", preset, "-threads", "2", "-g", str(FPS), "-bf", "0",
              "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate] + opt +
        ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(path)])
    elapsed = time.monotonic() - start
    c = cadence(path)
    run(ff + ["-xerror", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])
    a = json.loads(run(["ffprobe","-v","error","-select_streams","a:0","-show_entries",
                        "stream=duration,sample_rate,channels","-of","json",str(path)]).stdout)["streams"]
    audio_ok = len(a) == 1 and abs(float(a[0].get("duration",0))-DURATION) < .05
    ps = run(["ffmpeg","-nostdin","-hide_banner","-v","info","-i",str(ref),"-i",str(path),
              "-filter_complex","[0:v]setpts=PTS-STARTPTS[r];[1:v]setpts=PTS-STARTPTS[e];[r][e]psnr",
              "-an","-f","null","-"]).stderr
    m = re.findall(r"average:([0-9.]+|inf)",ps)
    if not m: raise RuntimeError("PSNR result missing")
    return {"codec":codec,"preset":preset,"target_video_bitrate":bitrate,
            "encode_seconds":round(elapsed,3),"encode_fps":round(FPS*DURATION/elapsed,2),
            "real_time_factor":round(DURATION/elapsed,3),"file_bytes":path.stat().st_size,
            "total_mbps":round(path.stat().st_size*8/DURATION/1e6,3),
            "psnr_db":float(m[-1]) if m[-1]!="inf" else "inf",
            "video":c,"audio":a,"audio_duration_ok":audio_ok,
            "passed": c["interval_ok"] and audio_ok}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",default="/kaggle/working/fredo-codec-benchmark.json")
    a=p.parse_args()
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("FFmpeg/ffprobe unavailable; no network installation attempted")
    output=pathlib.Path(a.output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fredo-codecs-") as tmp:
        root=pathlib.Path(tmp)
        ref=root/"reference.mkv"
        run(["ffmpeg","-nostdin","-hide_banner","-v","error","-y","-f","lavfi","-i",
             f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}","-f","lavfi","-i",
             "sine=frequency=1000:sample_rate=48000","-t",str(DURATION),
             "-c:v","ffv1","-threads","2","-c:a","pcm_s16le",str(ref)])
        reference=cadence(ref)
        if not reference["interval_ok"]: raise RuntimeError("reference cadence failed")
        rows=[]
        for args in PROFILES:
            try: rows.append(measure(root,ref,*args))
            except Exception as exc: rows.append({"codec":args[0],"preset":args[1],"target_video_bitrate":args[2],"passed":False,"error":str(exc)[:500]})
    report={"scope":"offline synthetic CPU encode; no transport, physical bonding or glass-to-glass latency",
            "ffmpeg":run(["ffmpeg","-version"]).stdout.splitlines()[0],
            "resolution":[WIDTH,HEIGHT],"fps":FPS,"duration_seconds":DURATION,
            "reference":reference,"profiles":rows,"passed":all(r["passed"] for r in rows)}
    output.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
    return 0 if report["passed"] else 1

if __name__=="__main__":
    raise SystemExit(main())
