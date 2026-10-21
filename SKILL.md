---
name: seedance-vietnamese-audio
description: Create or enhance Seedance 2.5 videos with natural, correctly spoken Vietnamese using Seed Audio 1.5 while retaining the requested visuals and managing dialogue, music, ambience, and sound effects. Use for Seedance generation, editing, extension, or an existing video that needs this audio workflow.
---

# Seedance Vietnamese Audio

Fulfill the complete video brief. Seedance 2.5 supplies the scene, motion, camera, visible acting, lip movement, and initial soundtrack. Use Seed Audio 1.5 only where the requested result benefits from new speech or sound. Keep the original video packets when replacing audio. This skill supports diverse scenes, not a fixed set of genres or test cases.

## Start from the actual request

1. Accept either the complete Seedance request or an existing video. Preserve the user's task type, reference assets, aspect ratio, duration, camera/action instructions, music and sound requirements. Do not silently change generation, edit, extension, or first/last-frame constraints. Translate the user's plain-language controls through the [human guide](references/human-guide.md); follow the [agent runbook](references/agent-runbook.md) for credentials, CLI modes and handoff; consult [usage](references/usage.md) for advanced commands and [job format](references/job-format.md) for the JSON contract.
   For a provider mode or limit not covered by the runner, verify the current [Seedance 2.5 documentation](https://docs.byteplus.com/en/docs/modelark/seedance-2-5) and the account's current Audio 1.5 guide rather than relying on development examples.
2. Keep the client's exact spoken script or the exact intended lines from the original video prompt. Record speaker IDs, dialogue/voice-over/offscreen kind, language, protected voices, music, ambience, and event SFX. Source ASR may locate speech and diagnose timing; it must never invent or replace the intended words. If the exact script is missing, obtain it before synthesizing speech.
3. Inspect and listen to the actual Seedance output. Set `timing_verified=true` only after checking real utterance windows and speaker mapping; a planned timestamp is not verification. A video missing required speech or overlap is a source-video failure, not a successful no-dialogue case.

## Choose the audio route

| Requirement and source evidence | First route |
| --- | --- |
| No intended speech, or native speech and sound are approved | Keep the native video and audio. Do not call Audio 1.5 for a no-speech job. |
| Vietnamese speech needs correction, source acting is useful, and the client permits rebuilding voices and sound design | Explicitly set `audio_routing.strategy=source_video_fullmix`. Give Audio 1.5 the original **audible** video as `reference_video`, exact script, measured turns, and a concise scene/soundscape brief. Ask for one continuous soundtrack with speech, ambience, music, and SFX. Do not add a separate voice sample by default. |
| A song, effect, native voice, or background mix must remain exact | Use a local/layered repair with verified independent tracks and safe joins. If protected vocal overlap or missing assets prevents preservation, stop for asset or scope review. Separation, including optional Demucs-prepared stems, needs listening verification. |
| Narration is new over an approved speech-free bed | Add checked voice over the retained or supplied bed when that preserves the sound requirement. |
| A reviewed voice must guide video planning | Consider `voice_master` and `audio-reference` where the Seedance mode permits it; an audio reference does not guarantee lip timing. |

Read [source-video routing](references/source-video-soundtrack-routing.md) for the selected route, [sound-prompt design](references/sound-prompt-design.md) when writing its scene brief and acting, and [preservation repairs](references/preservation-repair.md) when particular sounds must remain unchanged. Before **every production Audio 1.5 request**, run the bundled [SeedAudio prompt optimizer skill](references/seedaudio-prompt-optimizer/SKILL.md) on that operation's prompt draft and save its optimized text in the attempt-specific handoff file. The selected `source_video_fullmix` route requires this in development too. The runner refuses a missing or stale handoff before the paid POST. See the [agent runbook](references/agent-runbook.md) for commands and retry handling. Full-mix generation re-performs the **entire** soundtrack; it cannot promise bit-identical music, effects, or timbre. A separate dubbing/translation mode is not this script-authoritative repair path. Keep music and SFX continuous under dialogue rather than muting the original mix and attaching speech alone.

## Run, verify, and review

Copy [the source-video job template](examples/source-video-fullmix.json) for an eligible existing video. Replace its placeholder URL, script, soundscape, and time windows; leave `timing_verified=false` until source inspection. Run `python3 scripts/seedance_vi.py doctor`, then `plan --production` before `run --production` for customer work. The [runbook](references/agent-runbook.md) maps the JSON route and CLI flags to each job type. Use the same `request_budget` ledger across a complete order, including video generation, fallback, and retries. Production allows at most two paid attempts per operation, not two calls for an entire film. See [commercial operation](references/commercialization.md).

The runner checks the generated Audio 1.5 WAV with blind Seed ASR 2.0 when configured with `ASR_API_KEY`: it does not feed the target script to ASR. A transcript mismatch defaults to `needs_text_review` without automatically spending another synthesis take. Word times and duration are diagnostics, not proof of Vietnamese lexical tones, naturalness, speaker identity, or lip sync. Seed 2.0 Lite is optional for dispute analysis, not an extra default gate. Read [Seed ASR](references/seed-asr.md) for the separate key, hosted-audio requirement, and task resume.

Inspect `candidate.mp4`, `report.json`, and `review.template.json`. Listen and watch the exact candidate for words and Vietnamese tones, fluid prosody, emotion appropriate to the scene, voice identity and level, mouth timing, unwanted speech, music/SFX continuity, and all creative constraints. Record a reviewer and every required boolean check without changing the candidate SHA-256. Only a hash-bound `accepted` review permits delivery; ASR or video-packet success alone leaves `needs_review`.

If a candidate fails, retain its checkpoint and change only the observed failing dimension within the shared budget. Preserve a good voice take during a background-only repair. Do not stretch a whole soundtrack or cut through words to force timing. A POST timeout may have been accepted upstream: resume a known task or use `recover` with the original provider response instead of blindly resubmitting. Report an infeasible fixed-mouth slot or missing protected asset rather than dropping words or sounds.

## Language and deployment boundary

Vietnamese is the qualified customer path. The same `source_video_fullmix` architecture accepts other languages only with `--development`, explicit `language` and `language_name` per line, and a matching `asr_language` when blind text checking is enabled. Thai and Filipino trials do not establish quality for every language; use a qualified listener and read [multilingual experiments](references/multilingual-experiment.md). Production rejects non-Vietnamese speech until separately qualified.

The current evidence does not establish universal human acceptance in one or two takes. The Audio 1.5 endpoint is account-specific, and early-access availability and redistribution limits must be checked before external deployment. This skill package contains operational notes and code, not provider credentials or development media.
