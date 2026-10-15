"""A transparent Seedance payload plus a separate audio-editing manifest."""
import copy
import json
import math
from pathlib import Path
import re

from . import acting, routing

from .api import public_url
from .config import UserError


def number(value, label):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise UserError(f"{label} must be a finite number.")
    return float(value)


def validate_job(job: dict) -> dict:
    if not isinstance(job, dict) or type(job.get("version")) is not int or job["version"] != 1:
        raise UserError("Job must be an object with version=1.")
    if 'audio_routing' in job:
        routing.validate(job['audio_routing'])
        if 'voice_master' in job:raise UserError('Audio routing applies to source videos, not voice-master generation.')
    if job.get('text_mismatch_policy','review') not in ('review','retry'):
        raise UserError('text_mismatch_policy must be review or retry.')
    if sum(k in job for k in ("seedance", "source", "voice_master")) != 1:
        raise UserError("Choose exactly one: seedance payload, existing source, or voice_master.")
    if "seedance" in job:
        p = job["seedance"]
        if not isinstance(p, dict) or not isinstance(p.get("content"), list) or not p["content"]:
            raise UserError("seedance must contain a nonempty content array.")
        if any(not isinstance(x, dict) for x in p["content"]):
            raise UserError("Seedance content items must be objects.")
        roles = {x.get("role") for x in p["content"] if isinstance(x.get("role"), str)}
        mode = p.get("omni_reference_task_type", "auto")
        if mode == "edit":
            if "reference_video" not in roles or p.get("ratio", "adaptive") != "adaptive" or p.get("duration", -1) != -1:
                raise UserError("Seedance edit requires reference_video, ratio=adaptive, duration=-1.")
        if mode == "extend" and ("reference_video" not in roles or p.get("ratio", "adaptive") != "adaptive"):
            raise UserError("Seedance extend requires reference_video and ratio=adaptive.")
        if roles & {"first_frame", "last_frame"} and p.get("ratio", "adaptive") != "adaptive":
            raise UserError("First/last frame generation requires ratio=adaptive.")
        if roles & {"first_frame", "last_frame"} and roles & {"reference_image", "reference_video", "reference_audio"}:
            raise UserError("First/last-frame and omni-reference inputs cannot be mixed. Preserve the requested mode and use measured speech/timed repair instead.")
        if "last_frame" in roles and "first_frame" not in roles:
            raise UserError("last_frame requires first_frame.")
        # Unknown provider fields are intentionally passed through.
    elif "source" in job:
        source = job["source"]
        if not isinstance(source, dict) or not isinstance(source.get("video"), str):
            raise UserError("source.video must be a local path or HTTP(S) URL.")
        if source.get("video_url"):
            public_url(source["video_url"])
    if "voice_master" in job:
        master = job["voice_master"]
        if not isinstance(master, dict) or not isinstance(master.get("utterances"), list) or not master["utterances"]:
            raise UserError("voice_master needs nonempty utterances.")
        if job.get("speech"):
            raise UserError("voice_master uses utterances, not timed replacement speech.")
        if "duration" in master and number(master["duration"], "voice_master.duration") < 2:
            raise UserError("voice_master.duration must be at least 2 seconds.")
        if number(master.get("gap", .25), "voice_master.gap") < 0:
            raise UserError("voice_master.gap cannot be negative.")
        speech = []
        for s in master["utterances"]:
            if isinstance(s, dict):
                start = number(s.get("start", 0), "voice_master.utterance.start")
                speech.append({**s, "start": start, "end": start + 1})
            else:
                speech.append(s)
    else:
        speech = job.get("speech", [])
    if not isinstance(speech, list):
        raise UserError("speech must be an array of timed utterances.")
    source_video_fullmix = job.get("audio_routing", {}).get("strategy") == "source_video_fullmix"
    seen = set()
    for s in speech:
        if not isinstance(s, dict):
            raise UserError("Speech segments must be objects.")
        sid = s.get("id", "")
        if not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", sid) or sid in seen:
            raise UserError("Speech IDs must be unique, file-safe identifiers.")
        seen.add(sid)
        start, end = number(s.get("start"), f"{sid}.start"), number(s.get("end"), f"{sid}.end")
        if start < 0 or end <= start:
            raise UserError(f"Invalid speech interval for {sid}.")
        if not isinstance(s.get("text"), str) or not s["text"].strip():
            raise UserError(f"{sid} needs exact text.")
        if not isinstance(s.get("speaker_id"), str) or not s["speaker_id"]:
            raise UserError(f"{sid} needs speaker_id.")
        language = s.get("language", "vi")
        if not isinstance(language, str) or not re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
            raise UserError(f"{sid}.language must be a language code such as vi, th or fil.")
        if s.get("kind", "dialogue") not in ("dialogue", "voiceover", "offscreen"):
            raise UserError("Only spoken dialogue, voiceover or offscreen speech is synthesized.")
        if language != "vi":
            if not source_video_fullmix:
                raise UserError("Non-Vietnamese speech is experimental only with audio_routing.strategy=source_video_fullmix.")
            if not isinstance(s.get("language_name"), str) or not s["language_name"].strip():
                raise UserError(f"{sid}.language_name must name the spoken language for Audio 1.5.")
        number(s.get("gain_db", 0), f"{sid}.gain_db")
        for field in ('prepared_voice','native_audio'):
            if field in s:
                ref=s[field]
                if 'audio_routing' not in job or not isinstance(ref,dict) or not isinstance(ref.get('path'),str):
                    raise UserError(field+' needs audio_routing and an audio path.')
                if ref.get('speaker_id')!=s['speaker_id'] or not isinstance(ref.get('sha256'),str) or not re.fullmatch(r'[0-9a-f]{64}',ref['sha256']):
                    raise UserError(field+' must bind the exact file and intended speaker.')
                if not isinstance(ref.get('asr'),str):raise UserError(field+' needs a saved blind-ASR path.')
        if 'native_keep_review' in s:
            r=s['native_keep_review']
            if not isinstance(r,dict) or not r.get('reviewer') or not re.fullmatch(r'[0-9a-f]{64}',str(r.get('source_sha256',''))) or not isinstance(r.get('phrases'),list):
                raise UserError('Native retention requires a source-bound phrase review.')
            if not re.fullmatch(r'[0-9a-f]{64}',str(s.get('native_audio',{}).get('source_video_sha256',''))):
                raise UserError('Reviewed native audio must also bind its original source video.')
            for p in r['phrases']:
                if not isinstance(p,dict) or not isinstance(p.get('text'),str) or any(type(p.get(k)) is not int for k in ('token_start','token_end')) or not 0<=p['token_start']<p['token_end']:
                    raise UserError('Reviewed native phrases need explicit token bounds and text.')
        if s.get("voice_url"):
            public_url(s["voice_url"])
        if "acting" in s:
            acting.validate(s["acting"],s["text"])
        if "speaker_reference" in s:
            ref=s["speaker_reference"]
            if not isinstance(ref,dict) or not isinstance(ref.get("path"),str) or not ref["path"]:
                raise UserError("speaker_reference needs a clean reference audio path for this speaker.")
            if "speaker_id" in ref and ref["speaker_id"]!=s["speaker_id"]:
                raise UserError("speaker_reference is bound to a different speaker.")
            if "sha256" in ref and (not isinstance(ref["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",ref["sha256"])):
                raise UserError("speaker_reference.sha256 must be a lowercase SHA-256 digest.")
            if s.get("voice_url") or s.get("performance_reference"):
                raise UserError("Choose one speaker/performance reference, not conflicting voice anchors.")
        if "scene_image" in s:
            ref=s["scene_image"]
            if not isinstance(ref,dict) or not isinstance(ref.get("path"),str) or not ref["path"]:
                raise UserError("scene_image needs a reference image path.")
            if s.get("speaker_reference") or s.get("performance_reference") or s.get("voice_url") or s.get("conditioning","video")=="video":
                raise UserError("This Audio endpoint cannot combine image reference with audio/video reference. Use image + text, or audio/video + text; derive acting context from images separately.")
        if "performance_reference" in s:
            ref=s["performance_reference"]
            if not isinstance(ref,dict) or not isinstance(ref.get("path"),str) or not ref["path"]:
                raise UserError("performance_reference needs an audio path from the actual source speaker.")
            if s.get("voice_url"):
                raise UserError("Use the source performance reference alone; do not silently add an unrelated voice anchor.")
        if s.get("match_source_loudness") and not s.get("performance_reference"):
            raise UserError("match_source_loudness requires a source performance_reference.")
        if "match_source_loudness" in s and type(s["match_source_loudness"]) is not bool:
            raise UserError("match_source_loudness must be boolean.")
        if s.get("performance_reference") and s.get("voice_master_ref"):
            raise UserError("Choose source-performance synthesis or an approved voice master, not both.")
        if "voice_master_ref" in s:
            ref = s["voice_master_ref"]
            if not isinstance(ref, dict) or any(not isinstance(ref.get(k), str) or not ref[k] for k in ("run_dir", "utterance_id")):
                raise UserError("voice_master_ref needs run_dir and utterance_id of an accepted master.")
        if s.get("conditioning", "video") not in ("video", "text"):
            raise UserError("conditioning must be video or text.")
        if s.get("reference_video_url"):
            public_url(s["reference_video_url"])
            if number(s.get("reference_offset", 0), f"{sid}.reference_offset") < 0:
                raise UserError("reference_offset must be nonnegative.")
        if "audio_config" in s:
            validate_audio_config(s["audio_config"])
        if s.get("timing_mode", "strict") not in ("strict", "window"):
            raise UserError("timing_mode must be strict or window.")
        if s.get("timing_mode") == "window" and s.get("kind", "dialogue") == "dialogue":
            raise UserError("Flexible windows are for voiceover/offscreen speech; visible dialogue requires strict timing.")
        aliases = s.get("asr_transcript_aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(x, str) or not x.strip() for x in aliases):
            raise UserError("asr_transcript_aliases must contain explicit nonempty transcription strings.")
    if "check_spoken_text" in job and type(job["check_spoken_text"]) is not bool:
        raise UserError("check_spoken_text must be boolean.")
    if source_video_fullmix and any(s.get("language", "vi") != "vi" for s in speech) and job.get("check_spoken_text"):
        if len({s.get("language", "vi") for s in speech}) != 1:
            raise UserError("Mixed-language fullmix needs per-language ASR; use human review in development.")
        if not isinstance(job.get("asr_language"), str) or not re.fullmatch(r"[a-z]{2,3}-[A-Za-z0-9]{2,8}", job["asr_language"]):
            raise UserError("Non-Vietnamese fullmix text checks need an explicit Seed ASR asr_language locale.")
        if job["asr_language"].split("-", 1)[0] != speech[0]["language"].split("-", 1)[0]:
            raise UserError("asr_language must match the spoken language in the fullmix script.")
    budget = job.get("request_budget")
    if budget is not None:
        if not isinstance(budget, dict) or not isinstance(budget.get("ledger"), str) or not budget["ledger"].strip():
            raise UserError("request_budget needs a shared ledger path.")
        if type(budget.get("max_posts")) is not int or budget["max_posts"] < 1:
            raise UserError("request_budget.max_posts must be a positive integer.")
    soundtrack = job.get("soundtrack", {"mode": "separate" if speech else "original"})
    if not isinstance(soundtrack, dict) or soundtrack.get("mode") not in ("original", "separate", "supplied"):
        raise UserError("soundtrack.mode must be original, separate, or supplied.")
    if speech and soundtrack["mode"] == "original" and soundtrack.get("source_has_target_speech") is not False and not source_video_fullmix:
        raise UserError("original soundtrack + new speech requires source_has_target_speech=false (avoid double voices).")
    if soundtrack["mode"] == "separate" and soundtrack.get("protected_vocal_overlap"):
        raise UserError("Protected vocals overlap target speech. Supply clean background/per-speaker stems instead.")
    tracks = soundtrack.get("tracks", [])
    if not isinstance(tracks, list):
        raise UserError("soundtrack.tracks must be an array.")
    if soundtrack["mode"] == "supplied" and not tracks and soundtrack.get("intentional_silence") is not True:
        raise UserError("supplied mode needs tracks or intentional_silence=true.")
    for t in tracks:
        if not isinstance(t, dict) or not isinstance(t.get("path"), str):
            raise UserError("Each supplied track needs path (local path or HTTP(S) URL).")
        if number(t.get("start", 0), "track.start") < 0:
            raise UserError("track.start cannot be negative.")
        number(t.get("gain_db", 0), "track.gain_db")
        if 'gain_envelope' in t:
            points = t['gain_envelope']
            if not isinstance(points, list) or len(points) < 2:
                raise UserError('track.gain_envelope needs at least two [time,linear_gain] points.')
            previous = -1
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise UserError('Invalid track.gain_envelope point.')
                time = number(point[0], 'gain_envelope.time')
                gain = number(point[1], 'gain_envelope.gain')
                if time < 0 or time <= previous or not 0 <= gain <= 1:
                    raise UserError('gain_envelope times must increase, with gains between 0 and 1.')
                if time and round(time * 48000) <= round(previous * 48000):
                    raise UserError('gain_envelope points must occupy distinct 48 kHz samples.')
                previous = time
        for field in ("mute_intervals", "active_intervals"):
            if field in t:
                if not isinstance(t[field], list) or not t[field]:
                    raise UserError(f"track.{field} must be a nonempty array of intervals.")
                for interval in t[field]:
                    if not isinstance(interval, (list, tuple)) or len(interval) != 2:
                        raise UserError(f"Invalid track.{field} interval.")
                    a, b = number(interval[0], field), number(interval[1], field)
                    if a < 0 or b <= a:
                        raise UserError(f"Invalid track.{field} bounds.")
    max_attempts = job.get("max_attempts", 2)
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
        raise UserError("max_attempts must be a positive integer.")
    return job


def validate_audio_config(c):
    if not isinstance(c, dict):
        raise UserError("audio_config must be an object.")
    for key, low, high in (("speech_rate", -50, 100), ("loudness_rate", -50, 100), ("pitch_rate", -12, 12)):
        if key in c and not low <= number(c[key], key) <= high:
            raise UserError(f"{key} is out of range.")
    if c.get("sample_rate", 48000) not in (8000, 16000, 24000, 32000, 44100, 48000):
        raise UserError("Unsupported audio sample rate.")


def load_job(path: Path):
    try:
        return validate_job(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError) as exc:
        raise UserError("Cannot read job JSON.") from exc


def seedance_payload(job: dict, model: str):
    payload = copy.deepcopy(job["seedance"])
    payload.setdefault("model", model)
    return payload
