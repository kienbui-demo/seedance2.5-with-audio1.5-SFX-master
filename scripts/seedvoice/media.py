"""Timeline-aware audio operations; video is always stream-copied."""
import hashlib
from bisect import bisect_right
from array import array
from contextlib import ExitStack
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import wave

from .config import UserError


def command(args: list[str]) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=True)
        return result.stdout
    except FileNotFoundError:
        raise UserError(f"Install {args[0]} before running media operations.") from None
    except subprocess.CalledProcessError:
        # Command lines and FFmpeg stderr may contain signed media URLs.
        raise UserError(f"{args[0]} failed; inspect the local media and format requirements.") from None


def check_tools():
    for name in ("ffmpeg", "ffprobe"):
        if not shutil.which(name):
            raise UserError(f"Missing {name}; install FFmpeg.")


def probe(path: Path) -> dict:
    data = json.loads(command(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                               "-of", "json", str(path)]))
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            duration = stream.get("duration", data.get("format", {}).get("duration", 0))
            break
    else:
        duration = data.get("format", {}).get("duration", 0)
    try:
        data["duration"] = float(duration)
    except (ValueError, TypeError):
        raise UserError("Cannot determine media duration.") from None
    if not math.isfinite(data["duration"]) or data["duration"] <= 0:
        raise UserError("Media must have a finite, positive duration.")
    return data


def video_hash(path: Path) -> str:
    return command(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
                    "-c", "copy", "-f", "hash", "-hash", "sha256", "-"]).strip()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def extract_audio(source: Path, target: Path):
    command(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0", "-vn",
             "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(target)])


def reference_compatible(info: dict, path: Path) -> bool:
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    if not v:
        return False
    w, h = v.get("width", 0), v.get("height", 0)
    try:
        n, d = v.get("avg_frame_rate", "0/1").split("/")
        fps = float(n) / float(d)
    except (ValueError, ZeroDivisionError):
        return False
    return (4 <= info["duration"] <= 360 and 300 <= w <= 6000 and 300 <= h <= 6000
            and .4 <= w / h <= 2.5 and 407696 <= w * h <= 2086876
            and 12 <= fps <= 60 and path.stat().st_size <= 200 * 1024 * 1024)


def reference_clip(source: Path, target: Path, start: float, end: float, info: dict) -> tuple[float, float]:
    """Create a compatible context clip, retaining timing and padding very short sources."""
    duration = info["duration"]
    if end - start > 350:
        raise UserError("Split utterances longer than 350 seconds into smaller timed segments.")
    left = max(0, start - 1)
    right = min(duration, max(end + 1, left + 4))
    left = max(0, min(left, right - 4))
    length = right - left
    v = next(s for s in info["streams"] if s.get("codec_type") == "video")
    ratio = v["width"] / v["height"]
    # Only the model's REFERENCE is letterboxed; exported video is never resized.
    canvas = "1280:720" if ratio >= 1 else "720:1280"
    filt = f"scale={canvas}:force_original_aspect_ratio=decrease,pad={canvas}:(ow-iw)/2:(oh-ih)/2,fps=24"
    if length < 4:
        filt += f",tpad=stop_mode=clone:stop_duration={4-length:.6f}"
    args = ["ffmpeg", "-v", "error", "-y", "-ss", str(left), "-i", str(source),
            "-t", str(max(4, length)), "-vf", filt, "-c:v", "libx264", "-crf", "23",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-af", "apad", str(target)]
    if not any(s.get("codec_type") == "audio" for s in info["streams"]):
        args = args[:-3] + ["-an", str(target)]
    command(args)
    return left, max(4, length)


def trim_edges(source: Path, target: Path):
    # Detect CONFIRMED edge silence before trimming. silenceremove's start-duration
    # behavior can eat voiced onset even when a take starts without silence.
    duration = probe(source)["duration"]
    try:
        result = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(source), "-af",
                                 "silencedetect=noise=-50dB:d=0.08", "-f", "null", "-"],
                                capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise UserError("FFmpeg could not inspect speech edge silence.") from None
    events = [(kind, float(value)) for kind, value in
              re.findall(r"silence_(start|end): ([0-9.eE+-]+)", result.stderr)]
    start, end = 0, duration
    if len(events) >= 2 and events[0][0] == "start" and events[0][1] <= .005 and events[1][0] == "end":
        start = max(0, events[1][1] - .02)
    if len(events) >= 2 and events[-1][0] == "end" and abs(events[-1][1] - duration) <= .005 and events[-2][0] == "start":
        end = min(duration, events[-2][1] + .02)
    if end - start < .04:
        raise UserError("Generated utterance contains no measurable speech; inspect the take before retrying.")
    command(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-af",
             f"atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS",
             "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(target)])


def fit_speech(source: Path, target: Path, seconds: float, max_stretch: float, timing_mode="strict") -> dict:
    actual = probe(source)["duration"]
    ratio = actual / seconds
    if timing_mode == "window" and actual <= seconds:
        # Narration need not artificially slow down to fill every frame in its
        # creative window. Keep its natural pace and pad the unused tail only.
        command(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-af",
                 f"apad,atrim=duration={seconds:.9f},asetpts=PTS-STARTPTS",
                 "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(target)])
        return {"generated_duration": actual, "slot_duration": seconds, "tempo_factor": 1,
                "timing_mode": "window", "tail_padding_seconds": seconds - actual}
    if not 1 / max_stretch <= ratio <= max_stretch:
        raise DurationMismatch(actual, seconds)
    # atempo preserves pitch. Guard against callers configuring extreme values.
    tempos = []
    remaining = ratio
    while remaining > 2:
        tempos.append(2)
        remaining /= 2
    while remaining < .5:
        tempos.append(.5)
        remaining /= .5
    tempos.append(remaining)
    filt = ",".join(f"atempo={x:.9f}" for x in tempos)
    filt += f",apad,atrim=duration={seconds:.9f},asetpts=PTS-STARTPTS"
    command(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-af", filt,
             "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(target)])
    return {"generated_duration": actual, "slot_duration": seconds, "tempo_factor": ratio}


class DurationMismatch(UserError):
    def __init__(self, actual, target):
        super().__init__(f"Speech duration {actual:.3f}s does not fit the {target:.3f}s slot.")
        self.actual = actual
        self.target = target


def envelope_gain(points, position):
    """Piecewise linear amplitude, held constant before/after its endpoints."""
    if not points:
        return 1.0
    index = bisect_right(points, position, key=lambda point: point[0])
    if index == 0:
        return points[0][1]
    if index == len(points):
        return points[-1][1]
    a, x = points[index - 1]
    b, y = points[index]
    return x + (y - x) * (position - a) / (b - a)


def render_audio(duration: float, tracks: list[dict], speech: list[dict], target: Path):
    """Mix on explicit sample positions; do not delegate delays to an FFmpeg graph.

    The adelay/amix graph intermittently placed a second voice at t=0, even with
    one filter thread. Normalize assets independently, sum bounded PCM chunks
    at their integer offsets, and send one float stream to the limiter. Peak
    sums stay float until limiting, so overlapping tracks are not hard-clipped.
    """
    rate, channels = 48000, 2
    frames = round(duration * rate)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mix-", dir=target.parent) as temp, ExitStack() as stack:
        inputs = []
        for index, item in enumerate(tracks + speech):
            offset = round(item.get("start", 0) * rate)
            if offset < 0:
                raise UserError("Track start cannot be negative.")
            if offset >= frames:
                continue
            normalized = Path(temp) / f"track-{index}.wav"
            command(["ffmpeg", "-v", "error", "-y", "-i", str(item["path"]), "-map", "0:a:0", "-vn",
                     "-t", str((frames - offset) / rate), "-ac", "2", "-ar", "48000",
                     "-c:a", "pcm_s16le", str(normalized)])
            reader = stack.enter_context(wave.open(str(normalized), "rb"))
            inputs.append({"reader": reader, "offset": offset, "length": reader.getnframes(),
                           "gain": 10 ** (item.get("gain_db", 0) / 20) / 32768,
                           "envelope": [(round(t * rate), g) for t, g in item.get("gain_envelope", [])],
                           "mute": [(round(a * rate), round(b * rate)) for a, b in item.get("mute_intervals", [])],
                           "active": [(round(a * rate), round(b * rate)) for a, b in item.get("active_intervals", [])]})
        args = ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", "48000", "-ac", "2", "-i", "pipe:0",
                "-af", "alimiter=limit=0.95:level=false:latency=true", "-c:a", "pcm_s16le", str(target)]
        try:
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            for block_start in range(0, frames, 4096):
                length = min(4096, frames - block_start)
                mix = [0.0] * (length * channels)
                for item in inputs:
                    left = max(block_start, item["offset"])
                    right = min(block_start + length, item["offset"] + item["length"])
                    if left >= right:
                        continue
                    local_start = left - item["offset"]
                    reader = item["reader"]
                    reader.setpos(local_start)
                    samples = array("h", reader.readframes(right - left))
                    if sys.byteorder != "little":
                        samples.byteswap()
                    for frame in range(right - left):
                        position = local_start + frame
                        if any(a <= position < b for a, b in item["mute"]):
                            continue
                        if item["active"] and not any(a <= position < b for a, b in item["active"]):
                            continue
                        dest = (left - block_start + frame) * channels
                        gain = item["gain"] * envelope_gain(item["envelope"], position)
                        for ch in range(channels):
                            mix[dest + ch] += samples[frame * channels + ch] * gain
                output = array("f", mix)
                if sys.byteorder != "little":
                    output.byteswap()
                process.stdin.write(output.tobytes())
            process.stdin.close()
            process.stdin = None
            process.communicate()
            if process.returncode:
                raise UserError("FFmpeg limiter failed; no candidate is ready.")
        except (OSError, BrokenPipeError):
            if "process" in locals():
                process.kill()
                process.communicate()
            raise UserError("Cannot write the sample-aligned soundtrack; inspect the local inputs.") from None


def mux(source: Path, audio: Path, output: Path):
    streams = probe(source)["streams"]
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-i", str(audio)]
    replaced = False
    for stream in streams:
        if stream.get("codec_type") == "audio" and not replaced:
            args += ["-map", "1:a:0"]
            replaced = True
        else:
            args += ["-map", f"0:{stream['index']}"]
    if not replaced:
        args += ["-map", "1:a:0"]
    # Replace only the primary soundtrack; preserve alternate audio streams,
    # subtitles and other mapped streams rather than dropping or re-encoding them.
    args += ["-c", "copy", "-c:a:0", "aac", "-b:a:0", "192k"]
    # One manual stream-metadata mapping disables automatic mapping for others.
    # Copy each original stream's metadata to its corresponding output position.
    for output_index, stream in enumerate(streams):
        args += [f"-map_metadata:s:{output_index}", f"0:s:{stream['index']}"]
    if replaced:
        first_audio = next(s for s in streams if s.get("codec_type") == "audio")
        flags = "+".join(k for k, v in first_audio.get("disposition", {}).items() if v)
        args += ["-disposition:a:0", flags or "0"]
    args += ["-movflags", "+faststart", str(output)]
    command(args)
    if video_hash(source) != video_hash(output):
        output.unlink(missing_ok=True)
        raise UserError("Export changed video packet contents; candidate was removed.")
