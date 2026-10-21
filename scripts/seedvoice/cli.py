import argparse
import base64
import json
from pathlib import Path
import sys

from .benchmark import from_file
from .config import Config, UserError
from .jobs import load_job, seedance_payload
from .media import check_tools, file_hash
from .pipeline import Pipeline, recover, review, run_lock, write_json, load_reviewed_voice_master
from . import rhythm, content_timing, sound_prompt

ROOT = Path(__file__).resolve().parents[2]


def parser():
    p = argparse.ArgumentParser(description="Preserve Seedance video and improve spoken Vietnamese with Audio 1.5.")
    p.add_argument("--env", type=Path, default=ROOT / ".env", help="Env file; process environment takes precedence.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check tools and key presence without API calls or exposing keys.")
    draft = sub.add_parser("prompt-draft", help="Print the source prompt and freshness hash for the bundled prompt optimizer; no API calls.")
    draft.add_argument("--job", type=Path, required=True)
    draft.add_argument("--duration", type=float, required=True, help="Actual source-video duration from ffprobe, in seconds.")
    draft.add_argument("--correction", help="Exact retry note, when preparing the next attempt.")
    for name in ("plan", "run"):
        cmd = sub.add_parser(name, help="Validate without API calls." if name == "plan" else "Run/resume the pipeline.")
        cmd.add_argument("--job", type=Path, required=True)
        cmd.add_argument("--development", action="store_true", help="Allow explicitly larger attempt budgets for development.")
        cmd.add_argument("--production", action="store_true", help="Require a shared order cap and blind text checks for spoken Vietnamese.")
        if name == "run":
            cmd.add_argument("--run-dir", type=Path, required=True)
            cmd.add_argument("--stop-after-video", action="store_true", help="Stop after the source video is ready so its actual speech timing can be inspected.")
            cmd.add_argument("--retry-stage", action="append", default=[], help="Explicit operation to retry, e.g. seedance, source-video-fullmix, separation, or speech:ID; bounded by job budget.")
            cmd.add_argument("--retry-note", help="Observed correction for exactly one non-Seedance operation retry.")
    gen = sub.add_parser("generate", help="Standalone Seedance generation without the shared production order ledger; use run --production for customer jobs.")
    gen.add_argument("--request", type=Path, required=True)
    gen.add_argument("--run-dir", type=Path, required=True)
    gen.add_argument("--retry-stage", action="append", default=[])
    r = sub.add_parser("review", help="Attach explicit perceptual review to the exact candidate.")
    r.add_argument("--run-dir", type=Path, required=True)
    r.add_argument("--file", type=Path, required=True)
    rec = sub.add_parser("recover", help="Recover a response after an uncertain paid request, without resubmission.")
    rec.add_argument("--run-dir", type=Path, required=True)
    rec.add_argument("--operation", required=True)
    rec.add_argument("--response", type=Path, required=True)
    b = sub.add_parser("benchmark", help="Summarize real annotated first/second-pass outcomes.")
    b.add_argument("--records", type=Path, required=True)
    b.add_argument("--output", type=Path)
    ref = sub.add_parser("audio-reference", help="Export a reviewed voice master as a Seedance reference_audio item; no API calls.")
    ref.add_argument("--run-dir", type=Path, required=True)
    ref.add_argument("--output", type=Path, required=True)
    ref.add_argument("--development", action="store_true", help="Allow an unreviewed master for an explicitly recorded experiment.")
    align=sub.add_parser("align-rhythm",help="Diagnose/repair stable inter-clause silence locally; does not certify lip sync.")
    align.add_argument("--voice",type=Path,required=True)
    align.add_argument("--timing-reference",type=Path,required=True,help="Isolated source speaker/turn on the same utterance timeline.")
    align.add_argument("--beats",type=int,required=True,help="Number of corresponding delivery units; not an inferred ASR word count.")
    align.add_argument("--output",type=Path,required=True)
    align.add_argument("--report",type=Path,required=True)
    content=sub.add_parser('align-content',help='Fit matching speech phrases using saved ASR and acoustic pauses, locally.')
    for name in ('voice','timing-reference','voice-asr','source-asr','output','report'):
        content.add_argument('--'+name,type=Path,required=True)
    content.add_argument('--script',required=True)
    content.add_argument('--max-ratio',type=float,default=1.15)
    asr=sub.add_parser('asr',help='Recognize existing audio once and resume the same Seed ASR task; no video/audio synthesis.')
    asr.add_argument('--audio',type=Path,required=True)
    asr.add_argument('--audio-url',help='Hosted URL of these exact audio bytes; otherwise use configured uploader.')
    asr.add_argument('--run-dir',type=Path,required=True)
    asr.add_argument('--language',default=None)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        config = Config.from_env(args.env)
        def require_production(job):
            if not getattr(args, "production", False):
                return
            if getattr(args, "development", False):
                raise UserError("Choose production or development, not both.")
            if any(s.get('language','vi')!='vi' for s in job.get('speech',[])):
                raise UserError("Non-Vietnamese speech is experimental; use --development until the language is reviewed and qualified.")
            if job.get("max_attempts", 2) > 2 or not job.get("request_budget"):
                raise UserError("Production requires a shared request_budget and at most two takes per operation.")
            has_speech = bool(job.get("speech")) or "voice_master" in job
            if has_speech and not job.get("check_spoken_text", "voice_master" in job):
                raise UserError("Production spoken speech requires check_spoken_text=true.")
        def require_experimental_language(job):
            if not any(s.get('language','vi')!='vi' for s in job.get('speech',[])):
                return
            if not getattr(args,'development',False):
                raise UserError("Non-Vietnamese speech requires --development until qualified for customers.")
            if job.get('check_spoken_text') and config.asr_provider!='byteplus':
                raise UserError("Non-Vietnamese blind text checks require ASR_PROVIDER=byteplus and a matching asr_language.")
        if args.command == "doctor":
            check_tools()
            result = {"ffmpeg": "available", "ffprobe": "available",
                      "seedance_key_configured": bool(config.seedance_key),
                      "audio_key_configured": bool(config.audio_key),
                      "audio_model_configured": bool(config.audio_model),
                      "asr_provider":config.asr_provider,
                      "asr_key_configured": bool(config.asr_key) if config.asr_provider=='byteplus' else bool(config.analysis_key or config.seedance_key),
                      "asr_model": config.asr_resource if config.asr_provider=='byteplus' else config.asr_model,
                      "lite_key_configured":bool(config.analysis_key or config.seedance_key),
                      "upload_adapter_configured": bool(config.upload_command),
                      "live_api_calls": 0}
        elif args.command == "prompt-draft":
            job = load_job(args.job)
            if job.get('audio_routing',{}).get('strategy') != 'source_video_fullmix' or not job.get('speech'):
                raise UserError('prompt-draft requires a spoken source_video_fullmix job.')
            if not 0 < args.duration <= 360:
                raise UserError('Provide the actual source-video duration within the Audio 1.5 generation limit.')
            result = sound_prompt.optimization_draft(args.duration, job['speech'],
                job['audio_routing'].get('scene_brief',{}), args.correction)
            result['handoff'] = 'Read the bundled optimizer SKILL.md and relevant references; optimize source_prompt, then save optimizer_skill, optimizer_version, source_sha256 and optimized_prompt in the run directory.'
            result['live_api_calls'] = 0
        elif args.command == 'asr':
            audio=args.audio.resolve()
            with run_lock(args.run_dir):
                job={'version':1,'source':{'video':str(audio)},'max_attempts':2,
                     'request_budget':{'ledger':str((args.run_dir/'request-budget.json').resolve()),'max_posts':2}}
                write_json(args.run_dir/'job.json',job)
                p=Pipeline(job,config,args.run_dir,ROOT)
                result=p.recognize_audio(audio,'asr:audio',args.audio_url,args.language)
                result={**result,'recognition_submissions':p.call_counts()['total'],
                        'query_posts':sum(x.get('query_posts',0) for x in p.state['operations'].values())}
                write_json(args.run_dir/'asr-result.json',result)
        elif args.command == "plan":
            job = load_job(args.job)
            require_production(job)
            require_experimental_language(job)
            limit = job.get("max_attempts", 2)
            if limit > (config.development_attempts if args.development else 2):
                raise UserError("Attempt budget exceeds this execution mode.")
            is_master = "voice_master" in job
            speech = job["voice_master"]["utterances"] if is_master else job.get("speech", [])
            check_text = job.get("check_spoken_text", is_master)
            soundtrack_mode = job.get("soundtrack", {}).get("mode", "separate" if speech else "original")
            synth_count = sum(not s.get("voice_master_ref") and not s.get('prepared_voice') for s in speech)
            nominal = int("seedance" in job) + synth_count + int(bool(speech) and not is_master and soundtrack_mode == "separate") + (synth_count if check_text else 0)
            result = {"status": "valid", "source_mode": "voice_master" if is_master else "generate" if "seedance" in job else "existing",
                      "speech_segments": len(speech), "timing_verified": job.get("timing_verified") is True,
                      "soundtrack_mode": "speech_only" if is_master else soundtrack_mode,
                      "attempt_limit_per_operation": limit, "live_api_calls": 0,
                      "blind_text_gate_enabled": check_text, "nominal_first_pass_posts_before_cache": nominal,
                      "order_post_cap": job.get("request_budget", {}).get("max_posts"),
                      "seedance_fields_preserved": sorted(seedance_payload(job, config.seedance_model)) if "seedance" in job else []}
            if 'audio_routing' in job:
                result['audio_routing']=job['audio_routing']
                source_posts=int('seedance' in job)
                mixed_check=int(bool(speech) and check_text)
                if job['audio_routing'].get('strategy')=='source_video_fullmix':
                    result['routing_requires_actual_source_timing']=bool(speech)
                    result['additional_voice_references_required']=False
                    result['nominal_first_pass_posts_before_cache']=source_posts+(1+mixed_check if speech else 0)
                    result['conditional_first_pass_posts_before_cache']={
                        'native_no_speech':source_posts,
                        'source_video_fullmix':source_posts+1+mixed_check}
                else:
                    result['routing_requires_actual_source_and_bound_assets']=True
                    separate_posts=int(bool(speech) and soundtrack_mode=='separate')
                    result['nominal_first_pass_posts_before_cache']=None
                    result['conditional_first_pass_posts_before_cache']={
                        'native_or_blocked':source_posts,
                        'prepared_voice_mix':source_posts+mixed_check+separate_posts,
                        'full_soundtrack_if_allowed':source_posts+1+mixed_check}
                if job['audio_routing'].get('policy')=='rebuild_allowed':
                    result['full_soundtrack_fallback_posts_before_cache']=2 if check_text else 1
        elif args.command in ("run", "generate"):
            if args.command == "generate":
                job = {"version": 1, "seedance": json.loads(args.request.read_text(encoding="utf-8")), "speech": []}
                job_dir, development, stop = args.request.parent, False, True
            else:
                job = load_job(args.job)
                require_production(job)
                require_experimental_language(job)
                job_dir, development, stop = args.job.parent, args.development, args.stop_after_video
            with run_lock(args.run_dir):
                runner = Pipeline(job, config, args.run_dir, job_dir, development,
                                  production=getattr(args, 'production', False))
                note = getattr(args, "retry_note", None)
                if note and len(args.retry_stage) != 1:
                    raise UserError("--retry-note requires exactly one --retry-stage.")
                for operation in args.retry_stage:
                    runner.retry(operation, note)
                result = runner.run(stop)
        elif args.command == "audio-reference":
            report = json.loads((args.run_dir / "report.json").read_text(encoding="utf-8"))
            path = Path(report["candidate"])
            if "utterances" not in report or not report.get("seedance_audio_reference_compatible"):
                raise UserError("This is not a compatible 2–30s voice master. Split long masters instead of truncating them.")
            if file_hash(path) != report["candidate_sha256"]:
                raise UserError("Master audio changed since review.")
            if not args.development and report["status"] != "accepted":
                raise UserError("Review and accept the voice master before exporting it for a customer video; use --development only for recorded experiments.")
            if not args.development:
                load_reviewed_voice_master(args.run_dir)
            item = {"type": "audio_url", "audio_url": {"url": "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode()}, "role": "reference_audio"}
            write_json(args.output, item)
            result = {"status": "reference_exported", "output": str(args.output), "live_api_calls": 0,
                      "master_sha256": report["candidate_sha256"], "development_only": report["status"] != "accepted",
                      "note": "Attach to the intended Seedance request without discarding its other assets. Reference audio does not guarantee exact lip or cue timing."}
        elif args.command == "align-rhythm":
            check_tools()
            if args.output.resolve() in (args.voice.resolve(),args.timing_reference.resolve()):
                raise UserError("Rhythm output must not replace an input/reference asset.")
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.report.parent.mkdir(parents=True,exist_ok=True)
            result=rhythm.align_pauses(args.voice,args.timing_reference,args.output,args.beats)
            result.update(live_api_calls=0,production_accepted=False)
            write_json(args.report,result)
        elif args.command == 'align-content':
            check_tools()
            args.output.parent.mkdir(parents=True,exist_ok=True)
            source_asr=json.loads(args.source_asr.read_text(encoding='utf-8'))
            voice_asr=json.loads(args.voice_asr.read_text(encoding='utf-8'))
            result=content_timing.align(args.voice,args.timing_reference,args.script,voice_asr,source_asr,args.output,args.max_ratio)
            write_json(args.report,result)
        elif args.command == "review":
            with run_lock(args.run_dir):
                result = review(args.run_dir, args.file)
        elif args.command == "recover":
            with run_lock(args.run_dir):
                result = recover(args.run_dir, args.operation, args.response)
        else:
            result = from_file(args.records)
            if args.output:
                write_json(args.output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (UserError, OSError, ValueError, KeyError) as exc:
        # Avoid displaying arbitrary subprocess/provider strings or file URLs.
        message = str(exc) if isinstance(exc, UserError) else "Cannot read/write an artifact or parse its structure."
        error = {"status": "blocked", "error": message}
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
