"""Resumable orchestration with bounded paid requests and explicit quality review."""
import base64
import copy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time
import uuid
from urllib.parse import quote, urlparse

from . import api, media, quality, performance, acting, seed_asr, sound_prompt
from .budget import RequestBudget
from .config import Config, UserError
from .jobs import seedance_payload, validate_job
from .soundtrack import validate_coverage


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    allow_nan=False).encode()).hexdigest()


def write_json(path: Path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


@contextmanager
def run_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = root / ".run.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise UserError("Run directory is locked. Stop the other runner; remove stale .run.lock only after checking it exited.") from None
    try:
        yield
    finally:
        lock.rmdir()


class Pipeline:
    def __init__(self, job: dict, config: Config, root: Path, job_dir: Path, development=False, production=False):
        self.job = validate_job(job)
        self.config, self.root, self.job_dir = config, root.resolve(), job_dir.resolve()
        self.development = development
        self.production = production
        self.limit = job.get("max_attempts", 2)
        if self.limit > (config.development_attempts if development else 2):
            raise UserError("Customer runs allow at most two attempts per paid operation. Use --development for experiments.")
        self.state_path = self.root / "state.json"
        spec = job.get("request_budget")
        self.budget = None
        if spec:
            ledger = Path(spec["ledger"]).expanduser()
            if not ledger.is_absolute():
                ledger = self.job_dir / ledger
            self.budget = RequestBudget(ledger.resolve(), spec["max_posts"])
        self.state = self.read_state()
        if self.state.get("job_hash") != fingerprint(job):
            raise UserError("This run belongs to another job. Use a new run directory; reuse its downloaded source video.")

    def read_state(self):
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise UserError("Cannot read run checkpoint.") from None
            return state
        return {"version": 1, "job_hash": fingerprint(self.job), "operations": {}, "events": []}

    def save(self):
        write_json(self.state_path, self.state)

    def event(self, kind: str, **details):
        self.state["events"].append({"time": time.time(), "kind": kind, **details})
        self.save()

    def retry(self, operation: str, note: str | None = None):
        op = self.state["operations"].get(operation)
        if not op:
            raise UserError(f"No previous operation named {operation}.")
        if op["status"] in ("inflight", "uncertain"):
            raise UserError("Request outcome is uncertain. Recover the provider response before retrying to avoid duplicate billing.")
        if op["status"]=="submitted":
            raise UserError("ASR task is already submitted. Resume/query its stored request ID; do not submit another task.")
        if op["attempts"] >= self.limit:
            raise UserError(f"Attempt budget exhausted for {operation}.")
        if note and operation == "seedance":
            raise UserError("Retry notes apply to speech/separation; preserve the complete original Seedance request.")
        if operation == "seedance":
            downstream = {k: v for k, v in self.state["operations"].items()
                          if k == "separation" or k.startswith("speech:")}
            if any(v["attempts"] >= self.limit or v["status"] in ("inflight", "uncertain") for v in downstream.values()):
                raise UserError("Cannot rebuild downstream audio within this run's budget; retain the current candidate for review.")
            for v in downstream.values():
                v["status"] = "retry_ready"
            self.state.pop("source", None)
        op["status"] = "retry_ready"
        if note:
            self.state.setdefault("corrections", {})[operation] = note
        report_path = self.root / "report.json"
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report.update(status="needs_revision", invalidated_by_retry=operation)
            write_json(report_path, report)
        self.event("retry_requested", operation=operation)

    def call(self, operation: str, provider: str, payload: dict):
        if provider not in ('seedance','analysis','audio'):
            raise UserError('Use recognize_audio for Seed ASR tasks; generic generation calls cannot route Speech credentials.')
        if provider == 'audio' and self.production and operation != 'source-video-fullmix':
            prior = self.state['operations'].get(operation, {})
            saved = self.root / f'{operation.replace(":", "-")}-{prior.get("attempts", 0)}.request.json'
            if prior.get('status') == 'succeeded' and saved.is_file():
                recorded = json.loads(saved.read_text(encoding='utf-8'))
                if fingerprint(recorded) == prior.get('request_hash'):
                    payload = recorded
            else:
                texts = [(i, item['text']) for i, item in enumerate(payload.get('content', []))
                         if item.get('type') == 'text' and isinstance(item.get('text'), str)]
                if len(texts) != 1:
                    raise UserError('Audio prompt optimization requires exactly one text instruction.')
                index, original = texts[0]
                draft = sound_prompt.generic_draft(original)
                attempt = prior.get('attempts', 0) + 1 if prior.get('status') == 'retry_ready' else 1
                stem = f'{operation.replace(":", "-")}-{attempt}'
                write_json(self.root / f'{stem}.prompt-draft.json', draft)
                handoff = self.root / f'{stem}.prompt.json'
                if not handoff.is_file():
                    raise UserError(f'Optimize {stem}.prompt-draft.json with the bundled skill and save {handoff.name} before Audio 1.5; no paid call was made.')
                artifact = json.loads(handoff.read_text(encoding='utf-8'))
                speech = self.job.get('speech', self.job.get('voice_master', {}).get('utterances', []))
                optimized = sound_prompt.validate_generic_optimization(artifact, draft, operation, speech)
                payload = copy.deepcopy(payload)
                payload['content'][index]['text'] = optimized
        signature = fingerprint(payload)
        op = self.state["operations"].get(operation)
        if op and op["status"] == "succeeded":
            if op["request_hash"] != signature:
                raise UserError(f"Configuration changed for {operation}. Use explicit --retry-stage or a new run.")
            return op["response"]
        if op and op["status"] in ("inflight", "uncertain"):
            raise UserError(f"{operation} has an uncertain outcome. Recover its response; no automatic POST retry was made.")
        if op and op["status"] == "failed":
            raise UserError(f"{operation} failed previously. Resolve the cause, then use --retry-stage {operation}.")
        attempts = op["attempts"] if op else 0
        if attempts >= self.limit:
            raise UserError(f"Attempt budget exhausted for {operation}.")
        self.config.require(provider)
        if not isinstance(payload.get("model"), str) or not payload["model"].strip():
            name = "ASR_MODEL" if provider == "analysis" else "SEEDANCE_MODEL" if provider == "seedance" else "SEED_AUDIO_MODEL"
            raise UserError(f"Fill {name} or supply an explicit model/endpoint available to this account; no POST was submitted.")
        reservation = fingerprint({"run": str(self.root), "operation": operation, "attempt": attempts + 1})
        if self.budget:
            self.budget.reserve(reservation, provider, operation, attempts + 1)
        op = {"status": "inflight", "attempts": attempts + 1, "request_hash": signature,
              "provider": provider}
        self.state["operations"][operation] = op
        request_name = operation.replace(":", "-") + f"-{op['attempts']}.request.json"
        write_json(self.root / request_name, payload)
        self.event("paid_request", operation=operation, attempt=op["attempts"])
        is_video = provider == "seedance"
        is_analysis = provider == "analysis"
        try:
            response = api.json_request(
                self.config.analysis_base if is_analysis else self.config.seedance_base if is_video else self.config.audio_base,
                "/chat/completions" if is_analysis else "/contents/generations/tasks" if is_video else "/contents/generations",
                (self.config.analysis_key or self.config.seedance_key) if is_analysis else self.config.seedance_key if is_video else self.config.audio_key,
                self.config.timeout, payload)
        except api.APIError as exc:
            op["status"] = "uncertain" if exc.uncertain else "failed"
            if exc.details:
                op["error"] = exc.details
                write_json(self.root / (operation.replace(":", "-") + f"-{op['attempts']}.error.json"), exc.details)
            self.event("request_error", operation=operation, uncertain=exc.uncertain)
            if self.budget:
                self.budget.finish(reservation, op["status"])
            raise
        op.update(status="succeeded", response=response)
        response_name = operation.replace(":", "-") + f"-{op['attempts']}.response.json"
        write_json(self.root / response_name, response)
        self.event("provider_response", operation=operation, usage=response.get("usage", {}))
        if self.budget:
            self.budget.finish(reservation, "succeeded")
        return response

    def recognize_audio(self,wave,operation,audio_url=None,language=None):
        """Return blind text and reusable timing, with no expected script in decoding."""
        if self.config.asr_provider=="byteplus":
            return self.recognize_seed_asr(wave,operation,audio_url,language)
        if wave.stat().st_size > 15 * 1024 * 1024:
            raise UserError("Split large utterances before blind transcription; no upload adapter is assumed for ASR.")
        payload = {"model": self.config.asr_model, "messages": [{"role": "user", "content": [
            {"type": "input_audio", "input_audio": {"data": base64.b64encode(wave.read_bytes()).decode(), "format": "wav"}},
            {"type": "text", "text": quality.TRANSCRIBE_PROMPT}]}], "max_tokens": 1600}
        result = self.call(operation, "analysis", payload)
        return {'provider':'lite','model':self.config.asr_model,'transcript':quality.transcript(result),
                'words':[],'utterances':[],'alignment_usable':False,'audio_sha256':media.file_hash(wave),
                'pronunciation_certified':False,'phoneme_boundaries_certified':False}

    def recognize_seed_asr(self,wave,operation,audio_url=None,language=None):
        self.config.require('asr')
        info=media.probe(wave);duration=info['duration'];digest=media.file_hash(wave)
        stream=next((s for s in info['streams'] if s.get('codec_type')=='audio'),{})
        if not stream or duration<=0:raise UserError('ASR input has no valid audio stream.')
        language=language or self.config.asr_language
        settings={'provider':'byteplus-seed-asr','base':self.config.asr_base,'resource':self.config.asr_resource,
                  'language':language,'audio_sha256':digest,'literal_options':{'itn':False,'ddc':False,'context':False}}
        signature=fingerprint(settings);op=self.state['operations'].get(operation)
        if op and op.get('request_hash')!=signature and op['status']!='retry_ready':
            raise UserError('ASR input/provider/settings changed. Keep the previous checkpoint and use an explicit retry or new run.')
        if op and op['status']=='succeeded':
            normalized=seed_asr.normalize(op['response'],duration)
            normalized.update(audio_sha256=digest,language=language,resource_id=self.config.asr_resource,task_id=op['task_id'])
            op['normalized_result']=normalized;self.save()
            return normalized
        if op and op['status']=='failed':raise UserError('ASR failed previously; inspect its error and explicitly retry after correcting it.')
        if not op or op['status']=='retry_ready':
            attempts=op['attempts'] if op else 0
            if attempts>=self.limit:raise UserError('ASR submission attempt budget exhausted.')
            url=api.public_url(audio_url) if audio_url else self.upload(wave)
            # Both supplied URLs and uploader outputs must host these exact
            # bytes, not a previous raw take or differently normalized clip.
            verified=self.root/('asr-hosted-'+fingerprint(url)[:16]+'.wav')
            if not verified.exists():api.download(url,verified,256*1024*1024)
            if media.file_hash(verified)!=digest:
                raise UserError('Hosted ASR audio differs from the local audio being checked; no task submitted.')
            payload=seed_asr.payload(url,language,int(stream.get('sample_rate',16000)),int(stream.get('channels',1)),wave.suffix.lower().lstrip('.') or 'wav')
            reservation=fingerprint({'run':str(self.root),'operation':operation,'attempt':attempts+1})
            if self.budget:self.budget.reserve(reservation,'asr',operation,attempts+1)
            op={'status':'inflight','attempts':attempts+1,'request_hash':signature,'provider':'asr',
                'task_id':str(uuid.uuid4()),'reservation':reservation,'audio_sha256':digest,'query_posts':0,
                'request_started_at':time.time()}
            self.state['operations'][operation]=op
            request_name=operation.replace(':','-')+f"-{op['attempts']}.request.json"
            write_json(self.root/request_name,payload)
            self.event('paid_request',operation=operation,attempt=op['attempts'])
            try:
                response=seed_asr.request(self.config,seed_asr.SUBMIT,op['task_id'],payload)
            except api.APIError as exc:
                op.update(status='uncertain' if exc.uncertain else 'failed',error=exc.details)
                self.event('asr_submit_error',operation=operation,uncertain=exc.uncertain)
                if self.budget:self.budget.finish(reservation,op['status'])
                raise
            op.update(status='submitted',submit_response=response,submitted_at=time.time())
            self.event('asr_submitted',operation=operation,task_id=op['task_id'])
        # Inflight/uncertain submissions have a pre-persisted UUID and are
        # reconciled by query. No second recognition submission is made.
        deadline=time.monotonic()+self.config.asr_task_timeout
        while time.monotonic()<deadline:
            op['query_posts']=op.get('query_posts',0)+1
            self.event('asr_query',operation=operation,task_id=op['task_id'])
            try:
                response=seed_asr.request(self.config,seed_asr.QUERY,op['task_id'],{})
            except api.APIError as exc:
                # Query is read-only despite its POST method; retain task and
                # allow resume, rather than submitting another recognition.
                op['query_error']=exc.details
                self.event('asr_query_error',operation=operation)
                raise
            op['last_query']=response
            if response['status_code']==seed_asr.READY:
                try:normalized=seed_asr.normalize(response,duration)
                except api.APIError:
                    self.save();raise
                normalized.update(audio_sha256=digest,language=language,resource_id=self.config.asr_resource,task_id=op['task_id'])
                op.update(status='succeeded',normalized_result=normalized,response=response,completed_at=time.time())
                op.pop('error',None);op.pop('query_error',None)
                if self.budget:self.budget.finish(op['reservation'],'succeeded')
                write_json(self.root/(operation.replace(':','-')+f"-{op['attempts']}.response.json"),response)
                self.event('asr_completed',operation=operation,words=len(normalized['words']))
                return normalized
            self.save();time.sleep(self.config.asr_poll_interval)
        raise UserError('Seed ASR is still processing. Resume this run to query the same request ID; no resubmission made.')

    def verify_spoken_text(self, s, wave, attempt):
        if not self.job.get("check_spoken_text", "voice_master" in self.job):
            return True
        result=self.recognize_audio(wave,f"verify:{s['id']}:{attempt}")
        observed=result['transcript']
        assessment = quality.compare(s["text"], observed, s.get("asr_transcript_aliases", []))
        assessment.update(model=result.get('resource_id',result.get('model')),provider=result['provider'],
                          audio_sha256=media.file_hash(wave), attempt=attempt,words=result['words'],
                          utterances=result['utterances'],alignment_usable=result['alignment_usable'],
                          alignment_issues=result.get('alignment_issues',[]))
        self.state.setdefault("speech_text_checks", {})[s["id"]] = assessment
        write_json(self.root / f"text-check-{s['id']}-{attempt}.json", assessment)
        self.save()
        return assessment["text_gate_passed"]

    def require_text_review(self,s,audio,attempt):
        policy=self.job.get('text_mismatch_policy','review' if self.config.asr_provider=='byteplus' else 'retry')
        if policy=='review':
            assessment=self.state['speech_text_checks'][s['id']]
            report={'status':'needs_text_review','utterance_id':s['id'],'audio':str(audio),
                    'audio_sha256':media.file_hash(audio),'attempt':attempt,'assessment':assessment,
                    'automatic_voice_regeneration':False,'paid_calls':self.call_counts(),
                    'next_step':'Verify the actual speech or explicitly retry this utterance after confirming a synthesis error.'}
            write_json(self.root/('text-review-'+s['id']+'.json'),report)
            self.event('spoken_text_needs_review',utterance=s['id'])
            raise UserError(f"{s['id']}: ASR differs from the script. Audio and evidence retained for review; no automatic voice regeneration was made.")

    def generate(self):
        created = self.call("seedance", "seedance", seedance_payload(self.job, self.config.seedance_model))
        task_id = created.get("id")
        if not isinstance(task_id, str) or not task_id:
            self.state["operations"]["seedance"]["status"] = "uncertain"
            self.save()
            raise UserError("Seedance returned no task ID. Inspect saved response before recovery.")
        prior = self.state.get("seedance_result")
        if prior and prior.get("id") == task_id and prior.get("status") == "succeeded":
            return prior
        deadline = time.monotonic() + self.config.task_timeout
        self.config.require("seedance")
        while time.monotonic() < deadline:
            result = api.json_request(self.config.seedance_base, "/contents/generations/tasks/" + quote(task_id, safe=""),
                                      self.config.seedance_key, self.config.timeout)
            result.setdefault("id", task_id)
            self.state["seedance_result"] = result
            self.save()
            if result.get("status") == "succeeded":
                return result
            if result.get("status") in ("failed", "cancelled", "expired"):
                self.state["operations"]["seedance"]["status"] = "failed"
                self.save()
                raise UserError(f"Seedance task {result['status']}; inspect the saved task response.")
            time.sleep(self.config.poll_interval)
        raise UserError("Seedance polling timed out; resume this run to keep polling the SAME task.")

    def asset(self, value: str, destination: Path):
        if value.startswith(("http://", "https://")):
            if not destination.exists():
                api.download(value, destination)
            return destination
        source = Path(value).expanduser()
        if not source.is_absolute():
            source = self.job_dir / source
        if not source.is_file():
            raise UserError("Local media file does not exist.")
        if source.resolve() == destination.resolve():
            return source
        if destination.exists() and media.file_hash(source) != media.file_hash(destination):
            raise UserError("Local source changed since this run. Use a new run directory.")
        if not destination.exists():
            shutil.copyfile(source, destination)
        return destination

    def source(self):
        if self.state.get("source"):
            s = self.state["source"]
            path = self.root / s["filename"]
            if path.exists():
                if media.file_hash(path) != s["sha256"]:
                    raise UserError("Cached source media changed; refusing to reuse audio timing.")
                if "source" in self.job and not self.job["source"]["video"].startswith(("http://", "https://")):
                    self.asset(self.job["source"]["video"], path)
                return path, s.get("url")
        if "seedance" in self.job:
            result = self.generate()
            value = result.get("content", {}).get("video_url")
            if not isinstance(value, str):
                raise UserError("Seedance task has no content.video_url.")
            url = value
            version = self.state["operations"]["seedance"]["attempts"]
        else:
            value = self.job["source"]["video"]
            url = self.job["source"].get("video_url") or (value if value.startswith(("http://", "https://")) else None)
            version = 1
        ext = ".mov" if urlparse(value).path.lower().endswith(".mov") else ".mp4"
        path = self.asset(value, self.root / f"source-{version}{ext}")
        info = media.probe(path)
        if not any(s.get("codec_type") == "video" for s in info["streams"]):
            raise UserError("Source has no video stream.")
        self.state["source"] = {"filename": path.name, "url": url,
                                "duration": info["duration"], "sha256": media.file_hash(path)}
        self.save()
        return path, url

    def upload(self, path: Path):
        digest = media.file_hash(path)
        uploads = self.state.setdefault("uploads", {})
        if digest in uploads:
            return uploads[digest]
        if not self.config.upload_command:
            raise UserError("A public URL is needed for this local/reference clip. Configure MEDIA_UPLOAD_COMMAND_JSON or supply reference_video_url.")
        argv = [x.replace("{path}", str(path.resolve())) for x in self.config.upload_command]
        try:
            result = subprocess.run(argv, capture_output=True, text=True, timeout=self.config.timeout, check=True)
        except (OSError, subprocess.SubprocessError):
            raise UserError("Configured media uploader failed; inspect its configuration.") from None
        value = result.stdout.strip()
        api.public_url(value)
        uploads[digest] = value
        self.event("uploaded_asset", sha256=digest)
        return value

    def audio_input(self, path: Path):
        # Conservative inline cap also satisfies the guide's conflicting URL limits.
        if path.stat().st_size <= 15 * 1024 * 1024:
            return "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
        if path.stat().st_size > 90 * 1024 * 1024:
            raise UserError("Separation input exceeds 90 MB; split the source into smaller sections.")
        return self.upload(path)

    def background(self, source: Path, info: dict, speech: list[dict]):
        spec = self.job.get("soundtrack", {"mode": "separate" if speech else "original"})
        if spec["mode"] == "supplied":
            tracks = []
            for index, t in enumerate(spec.get("tracks", [])):
                path = self.asset(t["path"], self.root / f"supplied-{index}.audio")
                if not any(s.get("codec_type") == "audio" for s in media.probe(path)["streams"]):
                    raise UserError("Supplied soundtrack track has no audio stream.")
                tracks.append({**t, "path": path})
            validate_coverage(tracks, spec.get('intentional_silence') is True)
            return tracks
        has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
        if not has_audio:
            return []
        version = self.state["source"]["sha256"][:12]
        extracted = self.root / f"original-{version}.wav"
        if not extracted.exists():
            media.extract_audio(source, extracted)
        if spec["mode"] == "original" or not speech:
            return [{"path": extracted}]
        if not 2 <= info["duration"] <= 360:
            raise UserError("Audio 1.5 separation accepts 2–360s. Supply prepared stems or split into sections.")
        instruction = "Separate the supplied audio into vocals, sound effects (including ambience), and background music. "
        instruction += (
             "Preserve the complete original duration and absolute timing of every stem. Do not generate new sounds. "
             "Return every stem with type speaker, sfx, or bgm.")
        correction = self.state.get("corrections", {}).get("separation")
        if correction:
            instruction += " Correct the observed issue in the previous take: " + correction
        payload = {"model": self.config.audio_model, "content": [
            {"type": "text", "text": instruction},
            {"type": "audio_url", "audio_url": {"url": self.audio_input(extracted)}, "role": "separate_audio"}],
            "output_format": "wav", "audio_config": {"sample_rate": 48000}}
        result = self.call("separation", "audio", payload)
        attempt = self.state["operations"]["separation"]["attempts"]
        tracks = []
        kinds = set()
        for index, item in enumerate(api.audio_items(result)):
            kind = item.get("type")
            if kind not in ("speaker", "sfx", "bgm"):
                raise UserError("Unrecognized separation stem type; inspect saved response instead of discarding it.")
            kinds.add(kind)
            path = self.root / f"stem-{attempt}-{index}.wav"
            if not path.exists():
                api.download(item["url"], path, 90 * 1024 * 1024)
            actual = media.probe(path)["duration"]
            if abs(actual - info["duration"]) > .15:
                raise UserError("Separation stem duration changed. Retry separation or supply correctly aligned stems.")
            track = {"path": path}
            if kind == "speaker":
                # Preserve non-target vocals elsewhere, including other languages.
                track["mute_intervals"] = [(s["start"], s["end"]) for s in speech]
            tracks.append(track)
        if "speaker" not in kinds:
            raise UserError("Separation returned no vocal stem; replacement could leave duplicate voices.")
        if not kinds & {"sfx", "bgm"} and spec.get("intentional_silence") is not True:
            raise UserError("Separation returned no background stem. Confirm intentional_silence or supply background tracks.")
        return tracks

    def speech_payload(self, s: dict, video_url: str | None, offset: float, previous_duration=None):
        length = s["end"] - s["start"]
        instruction = (
            "Generate ONLY the specified Vietnamese utterance as a clean isolated spoken voice. "
            "Do not reproduce other speakers, music, ambience or sound effects. "
            "The exact text below is authoritative, even if the source pronunciation is wrong. "
            f"Speaker identity: {s['speaker_id']}. Delivery: {s.get('delivery', 'natural Vietnamese, matching the scene emotion')}. "
            f"The utterance occupies {s['start']-offset:.3f}–{s['end']-offset:.3f} seconds in the reference video. "
            f"Return ONLY this utterance lasting {length:.3f} seconds, with its internal pauses, "
            "without leading/trailing silence or padding to the entire video duration. "
            "Use accurate Vietnamese consonants, vowels and tones. Read exactly: " + json.dumps(s["text"], ensure_ascii=False))
        if s.get("conditioning", "video") == "text":
            instruction = ("Using only the timbre of the reference audio when supplied, say exactly in Vietnamese: "
                           + json.dumps(s["text"], ensure_ascii=False) + ". "
                           + s.get("delivery", "Natural Vietnamese speech with clear tones.")
                           + " Read every word, including the first and last word, without paraphrasing or dropping words. "
                           "Generate ONLY this isolated spoken utterance, with no music, sound effects or other voices. "
                           "No leading or trailing silence. Use the audio_config rate control for pace; preserve all words.")
        if s.get("performance_reference"):
            instruction = (
                "Repair Vietnamese pronunciation in THIS original speaker performance. The reference audio is the same "
                "speaker saying this line in the source video, not a generic narrator sample. Preserve its voice identity, "
                "emotion, conversational intent, pitch movement, energy, emphasis, tempo, internal pauses and natural breaths. "
                "Do not turn it into a flat studio reading or change the mood. Correct mistaken consonants, vowels and lexical "
                "tones using the authoritative script; do not imitate pronunciation errors or substitute words. "
                f"Produce exactly ONE voice-only utterance with a voiced duration about {length:.3f}s, maintaining the reference's "
                "pause locations. Reference edge silence may be padding for API compatibility; do not speak extra words or copy "
                "background music, SFX, crackle or codec noise. Preserve natural vocal texture. "
                + s.get("delivery", "Match the actual original performance.")
                + " Corrected text: " + json.dumps(s["text"],ensure_ascii=False))
        if s.get("acting") or s.get("speaker_reference"):
            instruction=acting.prompt(s)
        if previous_duration is not None and s.get("conditioning", "video") == "video":
            instruction += (f" The previous take lasted {previous_duration:.3f}s; perform a new take naturally fitting {length:.3f}s. "
                            "Adjust speaking pace, preserving pronunciation and emotion.")
        correction = self.state.get("corrections", {}).get("speech:" + s["id"])
        if correction:
            instruction += " Correct the observed issue in the previous take, preserving the exact text: " + correction
        content = [{"type": "text", "text": instruction}]
        if s.get("speaker_reference"):
            ref_path=self.asset(s["speaker_reference"]["path"],self.root/("speaker-"+s["id"]+".wav"))
            if s["speaker_reference"].get("sha256") and media.file_hash(ref_path)!=s["speaker_reference"]["sha256"]:
                raise UserError("Speaker reference changed since selection; no synthesis request submitted.")
            if not 2<=media.probe(ref_path)["duration"]<=30 or ref_path.stat().st_size>15*1024*1024:
                raise UserError("Speaker style reference must be 2–30s and no larger than 15 MB.")
            content.append({"type":"audio_url","audio_url":{"url":self.audio_input(ref_path)},"role":"reference_audio"})
        if s.get("scene_image"):
            ref_path=self.asset(s["scene_image"]["path"],self.root/("scene-"+s["id"]+".image"))
            suffix=Path(urlparse(s["scene_image"]["path"]).path).suffix.lower()
            mime={".jpg":"jpeg",".jpeg":"jpeg",".png":"png",".webp":"webp"}.get(suffix)
            info=json.loads(media.command(["ffprobe","-v","error","-show_streams","-of","json",str(ref_path)]))
            stream=next((x for x in info["streams"] if x.get("codec_type")=="video"),{})
            w,h=stream.get("width",0),stream.get("height",0)
            if not mime or ref_path.stat().st_size>10*1024*1024 or not (300<=w<=6000 and 300<=h<=6000 and .4<=w/h<=2.5):
                raise UserError("Scene image must be jpg/png/webp, <=10MB, 300–6000px per side and valid aspect ratio.")
            data="data:image/"+mime+";base64,"+base64.b64encode(ref_path.read_bytes()).decode("ascii")
            content.append({"type":"image_url","image_url":{"url":data},"role":"reference_image"})
        if s.get("performance_reference"):
            ref_path=self.asset(s["performance_reference"]["path"],self.root/("performance-"+s["id"]+".wav"))
            if not 2<=media.probe(ref_path)["duration"]<=30 or ref_path.stat().st_size>15*1024*1024:
                raise UserError("Source performance reference must be 2–30 seconds and no larger than 15 MB.")
            content.append({"type":"audio_url","audio_url":{"url":self.audio_input(ref_path)},"role":"reference_audio"})
        if s.get("voice_url"):
            content.append({"type": "audio_url", "audio_url": {"url": s["voice_url"]}, "role": "reference_audio"})
        if s.get("conditioning", "video") == "video":
            video = {"type": "video_url", "video_url": {"url": api.public_url(video_url)}}
            if self.config.audio_video_role:
                video["role"] = self.config.audio_video_role
            content.append(video)
        audio_config = {"sample_rate": 48000, **s.get("audio_config", {})}
        if previous_duration is not None and s.get("auto_adjust_speech_rate", "speech_rate" not in s.get("audio_config", {})):
            prior_rate = self.state.get("rate_feedback", {}).get(s["id"], audio_config.get("speech_rate", 0))
            # Documented rate control: -50 -> 0.5x; 100 -> 2x. Use the measured
            # voiced duration, not full video-conditioned output with padding.
            new_rate = 100 * ((1 + prior_rate / 100) * previous_duration / length - 1)
            if s.get("performance_reference"):
                new_rate=max(-15,min(25,new_rate))
            audio_config["speech_rate"] = round(max(-50, min(100, new_rate)))
        return {"model": self.config.audio_model, "content": content, "output_format": "wav", "audio_config": audio_config}

    def prepared_utterance(self, s):
        ref = s["voice_master_ref"]
        root = Path(ref["run_dir"]).expanduser()
        if not root.is_absolute():
            root = self.job_dir / root
        report = load_reviewed_voice_master(root)
        item = next((x for x in report["utterances"] if x["id"] == ref["utterance_id"]), None)
        if not item or item["speaker_id"] != s["speaker_id"] or quality.tokens(item["text"]) != quality.tokens(s["text"]):
            raise UserError("Approved master utterance does not match this speaker/text; do not silently reuse another line.")
        original = Path(item["path"])
        if media.file_hash(original) != item["sha256"]:
            raise UserError("Approved utterance audio changed since master review.")
        assessment = report.get("speech_text_checks", {}).get(item["id"], {})
        if self.job.get("check_spoken_text") and assessment.get("text_gate_passed") is not True:
            raise UserError("Approved master lacks a passed text check required by this job.")
        return report, item, original, assessment

    def utterance(self, s: dict, source: Path, url: str | None, info: dict):
        if s.get("voice_master_ref"):
            report, item, original, assessment = self.prepared_utterance(s)
            fitted = self.root / f"prepared-{s['id']}-fitted.wav"
            try:
                timing = media.fit_speech(original, fitted, s["end"] - s["start"], self.config.max_stretch, s.get("timing_mode", "strict"))
            except media.DurationMismatch:
                raise UserError(f"{s['id']}: the approved voice does not fit the actual video slot; revise video timing within the order budget. No new speech was generated.") from None
            timing.update(approved_master_sha256=report["candidate_sha256"], utterance_sha256=item["sha256"])
            self.state.setdefault("timing", {})[s["id"]] = timing
            self.state.setdefault("speech_text_checks", {})[s["id"]] = assessment
            self.save()
            return {"path": fitted, "start": s["start"], "gain_db": s.get("gain_db", 0)}
        operation = "speech:" + s["id"]
        if s.get("conditioning", "video") == "text":
            ref, offset = None, 0
        elif s.get("reference_video_url"):
            ref, offset = s["reference_video_url"], s.get("reference_offset", 0)
        elif url and media.reference_compatible(info, source):
            ref, offset = url, 0
        else:
            clip = self.root / ("reference-" + s["id"] + "-" + self.state["source"]["sha256"][:12] + ".mp4")
            if not clip.exists():
                offset, length = media.reference_clip(source, clip, s["start"], s["end"], info)
                self.state.setdefault("reference_offsets", {})[clip.name] = offset
                self.save()
            offset = self.state["reference_offsets"][clip.name]
            ref = self.upload(clip)
        history = self.state.setdefault("duration_feedback", {})
        while True:
            payload = self.speech_payload(s, ref, offset, history.get(s["id"]))
            result = self.call(operation, "audio", payload)
            attempt = self.state["operations"][operation]["attempts"]
            items = api.audio_items(result)
            if len(items) != 1:
                raise UserError("Speech synthesis returned multiple tracks. Inspect response before choosing a voice track.")
            original = self.root / f"speech-{s['id']}-{attempt}.wav"
            if not original.exists():
                api.download(items[0]["url"], original, 90 * 1024 * 1024)
            trimmed = self.root / f"speech-{s['id']}-{attempt}-trimmed.wav"
            if not trimmed.exists():
                media.trim_edges(original, trimmed)
            if not self.verify_spoken_text(s, trimmed, attempt):
                self.event("spoken_text_rejected", operation=operation, attempt=attempt)
                self.require_text_review(s,trimmed,attempt)
                if attempt >= self.limit:
                    raise UserError(f"{s['id']}: spoken words remain different after {attempt} takes; no candidate was exported.")
                self.retry(operation, "The previous take changed, omitted or added words. Read the complete authoritative text literally; preserve every Vietnamese vowel and tone and do not substitute particles.")
                continue
            fitted = self.root / f"speech-{s['id']}-{attempt}-fitted.wav"
            try:
                timing = media.fit_speech(trimmed, fitted, s["end"] - s["start"], self.config.max_stretch, s.get("timing_mode", "strict"))
            except media.DurationMismatch as exc:
                self.event("duration_rejected", operation=operation, actual=exc.actual, target=exc.target)
                if attempt >= self.limit:
                    raise UserError(f"{s['id']}: duration still mismatched after {attempt} attempts; candidate needs revision.") from None
                self.retry(operation)
                history[s["id"]] = exc.actual
                self.state.setdefault("rate_feedback", {})[s["id"]] = payload["audio_config"].get("speech_rate", 0)
                self.save()
                continue
            self.state.setdefault("timing", {})[s["id"]] = timing
            if s.get("match_source_loudness"):
                reference=self.asset(s["performance_reference"]["path"],self.root/("performance-"+s["id"]+".wav"))
                matched=self.root/f"speech-{s['id']}-{attempt}-matched.wav"
                self.state.setdefault("level_matching",{})[s["id"]]=performance.match_level(fitted,reference,matched)
                fitted=matched
            self.save()
            return {"path": fitted, "start": s["start"], "gain_db": s.get("gain_db", 0)}

    def run(self, stop_after_video=False):
        if 'audio_routing' in self.job:
            from .routed import run
            return run(self,stop_after_video)
        media.check_tools()
        self.save()
        if self.job.get("check_spoken_text", "voice_master" in self.job) and (
                "voice_master" in self.job or any(not s.get("voice_master_ref") for s in self.job.get("speech", []))):
            self.config.require("asr")
            if self.config.asr_provider=='byteplus' and not self.config.upload_command:
                raise UserError('Seed ASR Standard needs a hosted URL for the exact processed WAV. Configure MEDIA_UPLOAD_COMMAND_JSON before speech generation; no synthesis was submitted.')
        if "voice_master" in self.job:
            return self.run_voice_master()
        for s in self.job.get("speech", []):
            if s.get("voice_master_ref"):
                self.prepared_utterance(s)
        source, url = self.source()
        info = media.probe(source)
        speech = self.job.get("speech", [])
        if any(s["end"] > info["duration"] + .001 for s in speech):
            raise UserError("A speech segment exceeds actual video duration. Inspect the source and correct the timeline in a new job.")
        if stop_after_video or (speech and self.job.get("timing_verified") is not True):
            report = {"status": "needs_timing" if speech else "source_ready", "source": str(source),
                      "duration": info["duration"], "video_url_saved_in": "state.json", "paid_calls": self.call_counts()}
            write_json(self.root / "report.json", report)
            return report
        if speech and "seedance" in self.job and self.job["seedance"].get("generate_audio") is False:
            if any(s.get("kind", "dialogue") == "dialogue" for s in speech):
                raise UserError("Silent generation lacks the original spoken pacing. Inspect timing or use an existing source job explicitly.")
        # No-speech jobs retain the original file byte-for-byte (all native audio).
        spec = self.job.get("soundtrack", {"mode": "separate" if speech else "original"})
        if speech:
            has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
            if spec["mode"] == "separate" and has_audio:
                if not 2 <= info["duration"] <= 360:
                    raise UserError("Separation requires a 2–360s section or supplied stems. No speech request was submitted.")
                if info["duration"] * 48000 * 4 + 128 > 15 * 1024 * 1024 and not self.config.upload_command:
                    raise UserError("Large separation input needs MEDIA_UPLOAD_COMMAND_JSON or supplied stems before synthesis.")
            needs_clip = not url or not media.reference_compatible(info, source)
            if needs_clip and not self.config.upload_command and any(not s.get("voice_master_ref") and s.get("conditioning", "video") == "video" and not s.get("reference_video_url") for s in speech):
                raise UserError("A public URL/upload adapter or hosted reference_video_url is needed before synthesis.")
        if not speech and spec["mode"] in ("original", "separate"):
            output = self.root / ("candidate" + source.suffix)
            shutil.copyfile(source, output)
            self.event("native_video_preserved")
        else:
            # Validate supplied background coverage before spending on voices.
            tracks = self.background(source, info, speech) if spec['mode'] == 'supplied' else None
            fitted = [self.utterance(s, source, url, info) for s in speech]
            if tracks is None:
                tracks = self.background(source, info, speech)
            audio = self.root / "soundtrack.wav"
            media.render_audio(info["duration"], tracks, fitted, audio)
            output = self.root / ("candidate" + source.suffix)
            media.mux(source, audio, output)
            self.event("video_packets_verified")
        checks = ["creative_requirements", "soundtrack_preserved", "no_unwanted_speech"]
        if speech:
            checks += ["exact_spoken_text", "vietnamese_pronunciation", "speaker_mapping", "speech_timing", "delivery"]
            checks += list(acting.review_criteria())
        digest = media.file_hash(output)
        old = self.root / "review.json"
        reviewed = json.loads(old.read_text(encoding="utf-8")) if old.exists() else {}
        status = "needs_review"
        if reviewed.get("candidate_sha256") == digest:
            status = "accepted" if all(reviewed.get("checks", {}).get(k) is True for k in checks) else "needs_revision"
        report = {"status": status, "candidate": str(output), "candidate_sha256": digest,
                  "video_packets_unchanged": media.video_hash(source) == media.video_hash(output),
                  "duration": info["duration"], "paid_calls": self.call_counts(),
                  "timing": self.state.get("timing", {}), "required_checks": checks,
                  "review_criteria": acting.review_criteria() if speech else {},
                  "speech_text_checks": self.state.get("speech_text_checks", {}),
                  "level_matching": self.state.get("level_matching", {}),
                  "order_budget": self.budget.summary() if self.budget else None,
                  "limitations": ["No automatic pronunciation or perceptual soundtrack acceptance.",
                                  "Timed utterances must match the actual source, including internal pauses.",
                                  "Whole-vocal separation cannot preserve protected vocals overlapping replacement speech."]}
        write_json(self.root / "report.json", report)
        template = {"candidate_sha256": digest, "reviewer": "", "checks": {k: None for k in checks}, "notes": ""}
        write_json(self.root / "review.template.json", template)
        return report

    def run_voice_master(self):
        """Prepare actual Vietnamese voices before spending on video generation."""
        master = self.job["voice_master"]
        utterances, tracks = [], []
        cursor = 0
        for item in master["utterances"]:
            s = {**item, "start": 0, "end": 1, "conditioning": "text"}
            operation = "speech:" + s["id"]
            while True:
                payload = self.speech_payload(s, None, 0)
                result = self.call(operation, "audio", payload)
                attempt = self.state["operations"][operation]["attempts"]
                items = api.audio_items(result)
                if len(items) != 1:
                    raise UserError("Voice master expected one isolated utterance; inspect all returned tracks.")
                original = self.root / f"speech-{s['id']}-{attempt}.wav"
                if not original.exists():
                    api.download(items[0]["url"], original, 90 * 1024 * 1024)
                trimmed = self.root / f"speech-{s['id']}-{attempt}-trimmed.wav"
                if not trimmed.exists():
                    media.trim_edges(original, trimmed)
                if self.verify_spoken_text(s, trimmed, attempt):
                    break
                self.require_text_review(s,trimmed,attempt)
                if attempt >= self.limit:
                    raise UserError(f"{s['id']}: master speech failed the text gate after {attempt} takes; do not submit video generation.")
                self.retry(operation, "Read the full authoritative text exactly; do not substitute particles, omit words or paraphrase. Use the specified Vietnamese spelling and tones.")
            start = item.get("start", cursor)
            length = media.probe(trimmed)["duration"]
            end = start + length
            tracks.append({"path": trimmed, "start": start, "gain_db": item.get("gain_db", 0)})
            utterances.append({"id": item["id"], "speaker_id": item["speaker_id"], "kind": item.get("kind", "dialogue"),
                               "text": item["text"], "path": str(trimmed), "start": start, "end": end,
                               "duration": length, "attempt": attempt, "sha256": media.file_hash(trimmed)})
            cursor = max(cursor, end + master.get("gap", .25))
        natural_end = max(x["end"] for x in utterances)
        duration = master.get("duration", max(2, natural_end + .25))
        if duration < natural_end:
            raise UserError("Verified voice master exceeds requested duration. Revise the video plan before video generation; no speech was truncated.")
        candidate = self.root / "voice-master.wav"
        media.render_audio(duration, [], tracks, candidate)
        self.state["master_timeline"] = utterances
        self.save()
        checks = ["exact_spoken_text", "vietnamese_pronunciation", "speaker_mapping", "delivery", "no_unwanted_speech"]
        checks += list(acting.review_criteria(video_context=False))
        digest = media.file_hash(candidate)
        old = self.root / "review.json"
        reviewed = json.loads(old.read_text(encoding="utf-8")) if old.exists() else {}
        status = "needs_review"
        if reviewed.get("candidate_sha256") == digest:
            status = "accepted" if all(reviewed.get("checks", {}).get(k) is True for k in checks) else "needs_revision"
        report = {"status": status, "candidate": str(candidate), "candidate_sha256": digest,
                  "duration": duration, "utterances": utterances, "required_checks": checks,
                  "review_criteria": acting.review_criteria(video_context=False),
                  "speech_text_checks": self.state.get("speech_text_checks", {}), "paid_calls": self.call_counts(),
                  "order_budget": self.budget.summary() if self.budget else None,
                  "seedance_audio_reference_compatible": 2 <= duration <= 30 and candidate.stat().st_size <= 15 * 1024 * 1024,
                  "limitations": ["Master words are checked, pronunciation still needs review.",
                                  "Audio reference does not guarantee native video lip or event alignment.",
                                  "Master contains speech only; music, SFX and protected voices need their own routing."]}
        report["voice_master_manifest_sha256"] = fingerprint({"candidate_sha256": digest, "utterances": utterances})
        write_json(self.root / "report.json", report)
        write_json(self.root / "review.template.json", {"candidate_sha256": digest,
                   "voice_master_manifest_sha256": report["voice_master_manifest_sha256"],
                   "reviewer": "", "checks": {k: None for k in checks}, "notes": ""})
        return report

    def call_counts(self):
        counts = {k: v["attempts"] for k, v in self.state["operations"].items()}
        result={"total": sum(counts.values()), "by_operation": counts}
        if any(v.get('provider')=='asr' for v in self.state['operations'].values()):
            queries=sum(v.get('query_posts',0) for v in self.state['operations'].values())
            result.update(asr_query_posts=queries,actual_http_post_count=result['total']+queries,
                          note='total counts recognition/generation submissions; read-only ASR query POSTs are tracked separately. Invoice cost is not inferred.')
        return result


def load_reviewed_voice_master(root: Path):
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    reviewed = json.loads((root / "review.json").read_text(encoding="utf-8"))
    if report.get("status") != "accepted" or "utterances" not in report:
        raise UserError("Use a reviewed and accepted voice master before customer video generation/reuse.")
    signature = fingerprint({"candidate_sha256": report["candidate_sha256"], "utterances": report["utterances"]})
    if (signature != report.get("voice_master_manifest_sha256") or signature != reviewed.get("voice_master_manifest_sha256")
            or reviewed.get("candidate_sha256") != report["candidate_sha256"]
            or media.file_hash(Path(report["candidate"])) != report["candidate_sha256"]
            or not all(reviewed.get("checks", {}).get(k) is True for k in report["required_checks"])):
        raise UserError("Master review no longer matches its audio/utterance manifest; inspect the exact master again.")
    return report


def review(root: Path, review_file: Path):
    report_path = root / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    data = json.loads(review_file.read_text(encoding="utf-8"))
    candidate = Path(report["candidate"])
    if data.get("candidate_sha256") != report.get("candidate_sha256") or media.file_hash(candidate) != report["candidate_sha256"]:
        raise UserError("Review belongs to a different candidate; inspect the current video.")
    if "voice_master_manifest_sha256" in report:
        signature = fingerprint({"candidate_sha256": report["candidate_sha256"], "utterances": report["utterances"]})
        if data.get("voice_master_manifest_sha256") != signature or report["voice_master_manifest_sha256"] != signature:
            raise UserError("Review belongs to a different voice-master utterance manifest.")
    if not isinstance(data.get("reviewer"), str) or not data["reviewer"].strip():
        raise UserError("Set reviewer to identify the person/agent performing the review.")
    if not isinstance(data.get("checks"), dict) or any(type(data["checks"].get(k)) is not bool for k in report["required_checks"]):
        raise UserError("Every required review check must be explicitly true or false.")
    write_json(root / "review.json", data)
    report["status"] = "accepted" if all(data["checks"][k] for k in report["required_checks"]) else "needs_revision"
    write_json(report_path, report)
    return report


def recover(root: Path, operation: str, response_file: Path):
    state_path = root / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    op = state.get("operations", {}).get(operation)
    if not op or op["status"] not in ("inflight", "uncertain"):
        raise UserError("Only inflight/uncertain operations need recovery.")
    if op.get('provider')=='asr':
        raise UserError('Resume ASR recognition to query its persisted request UUID; manual generation-response recovery does not apply.')
    result = json.loads(response_file.read_text(encoding="utf-8"))
    if op["provider"] == "seedance":
        if not isinstance(result.get("id"), str) or not result["id"]:
            raise UserError("Recovery response needs the original Seedance task id.")
    elif op["provider"] == "analysis":
        quality.transcript(result)
    else:
        api.audio_items(result)
    op.update(status="succeeded", response=result)
    write_json(state_path, state)
    return {"status": "recovered", "operation": operation, "attempts": op["attempts"]}
