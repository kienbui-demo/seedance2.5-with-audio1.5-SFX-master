"""Source-performance diagnostics and conservative per-utterance level matching."""
from array import array
import math
from pathlib import Path
import re
import subprocess
import sys

from .config import UserError
from . import media


def speech_level(path: Path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    frames = [math.sqrt(sum(x*x for x in samples[i:i+320]) / max(1,len(samples[i:i+320]))) / 32768
              for i in range(0,len(samples),320)]
    maximum = max(frames, default=0)
    active = [x for x in frames if x >= max(10**(-50/20), maximum * 10**(-25/20))]
    rms = math.sqrt(sum(x*x for x in active)/len(active)) if active else 0
    peak = max((abs(x)/32768 for x in samples), default=0)
    return {"active_rms_db": 20*math.log10(max(rms,1e-9)), "peak_db": 20*math.log10(max(peak,1e-9)),
            "active_seconds": len(active)*.02,
            "near_full_scale_fraction": sum(abs(x)>=32700 for x in samples)/max(1,len(samples))}


def match_level(source: Path, reference: Path, target: Path):
    generated, original = speech_level(source), speech_level(reference)
    if not generated["active_seconds"] or not original["active_seconds"]:
        raise UserError("Cannot match speech level from a silent source/reference.")
    requested = original["active_rms_db"] - generated["active_rms_db"]
    # Preserve source-relative dynamics; avoid forcing every character to the
    # same loudness, and never boost a near-clipped take into hard clipping.
    gain = min(6, max(-6, requested), -2-generated["peak_db"])
    media.command(["ffmpeg","-v","error","-y","-i",str(source),"-af",f"volume={gain:.6f}dB",
                   "-ar","48000","-ac","1","-c:a","pcm_s16le",str(target)])
    return {"method":"active-frame RMS matched to this original speaker turn; not LUFS certification",
            "source":original,"generated":generated,"requested_gain_db":requested,"applied_gain_db":gain}


def voiced_regions(path: Path, start: float, end: float, threshold=-40, gap=.45):
    result=subprocess.run(["ffmpeg","-hide_banner","-ss",str(start),"-i",str(path),"-t",str(end-start),
                           "-af",f"silencedetect=noise={threshold}dB:d=0.12","-f","null","-"],
                          capture_output=True,text=True,check=True)
    events=[(k,float(v)) for k,v in re.findall(r"silence_(start|end): ([0-9.eE+-]+)",result.stderr)]
    spans=[];cursor=0
    for kind,value in events:
        if kind=='start' and value>cursor:
            spans.append([start+cursor,start+min(value,end-start)])
        elif kind=='end':
            cursor=value
    if cursor<end-start and (not events or events[-1][0]=='end'):
        spans.append([start+cursor,end])
    merged=[]
    for a,b in spans:
        if merged and a-merged[-1][1]<=gap:
            merged[-1][1]=b
        else:
            merged.append([a,b])
    return merged
