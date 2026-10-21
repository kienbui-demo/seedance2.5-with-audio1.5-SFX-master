# Running the skill

Requirements: Python 3.10+, `ffmpeg` and `ffprobe`. The runner uses only the Python standard library. Commands below are run from the skill directory; local paths inside jobs are relative to the job JSON directory.

For the selected audible-source-video route, copy [source-video-fullmix.json](../examples/source-video-fullmix.json). Replace its placeholder URL, exact script, speaker IDs, scene brief and observed time windows. Set `timing_verified=true` only after inspecting the actual source. The template deliberately sets it to false so `run` stops before spending Audio credits. Before each Audio 1.5 fullmix attempt, use `prompt-draft` and the bundled [SeedAudio prompt optimizer](seedaudio-prompt-optimizer/SKILL.md), then save its attempt-specific prompt handoff as described in the [agent runbook](agent-runbook.md). Use `plan/run --production` with the shared ledger for a customer order; [source-video routing](source-video-soundtrack-routing.md) explains when to keep native or preserve protected audio instead.

## Acting and local rhythm alignment

Use `acting` for the scene, intent, relationship and delivery progression across exact-script beats. Use `speaker_reference.path` for clean speech of the same character rather than replaying native pronunciation errors. See [job format](job-format.md) for these fields and image/audio mode restrictions.

The same local helper works on any supplied isolated speaker/utterance:

```bash
python3 scripts/seedance_vi.py align-rhythm \
  --voice /path/to/generated-voice.wav \
  --timing-reference /path/to/source-speaker-turn.wav \
  --beats 2 \
  --output /path/to/phrase-aligned.wav \
  --report /path/to/rhythm-report.json
```

`--beats` is the number of corresponding delivery units, not an ASR word count. Confirm speaker/utterance and beat correspondence first. This command makes zero API calls, edits only sufficiently quiet intervals and preserves other samples. `needs_alignment_review` means no repair was exported; do not substitute an older output file. This is an explicit postprocessing step, not automatic phoneme alignment or production acceptance. Assemble a candidate and check words, delivery, phrase timing, background and lips before accepting it.

## Configure

Fill `SEEDANCE_API_KEY`, `SEED_AUDIO_API_KEY` and `SEED_AUDIO_MODEL` in `.env`. Both services have separate base URL/model settings. Audio 1.5 early-access endpoint IDs are account-specific; use one available to the customer's account, not the development endpoint. The existing development `.env` retains its configured endpoint. `.env` is private and ignored by version control; `.env.example` contains no secrets. Do not commit output directories or signed output URLs.

```bash
python3 scripts/seedance_vi.py doctor
python3 scripts/seedance_vi.py plan --job examples/no-dialogue.json
```

`doctor` checks presence only, never contacts providers. Process environment overrides the env file. The env parser does not execute shell code or expand variables.

For customer jobs, read [commercialization](commercialization.md) and use `plan/run --production`. This requires a shared `request_budget`, two takes maximum and blind word checks. Seed ASR 2.0 is the primary checker when `ASR_API_KEY` is filled (or `ASR_PROVIDER=byteplus`). It uses the separate Speech endpoint and resource `volc.seedasr.auc`; its key is never sent to ModelArk. Lite remains optional through `LITE_*` settings, with a ModelArk key. See [Seed ASR integration](seed-asr.md) for configuration, audio upload and task resume. `voice_master` prepares/reviews speech before video generation; `voice_master_ref` reuses approved utterances, and `audio-reference` exports a reviewed master for compatible Seedance references.

## Generate the complete native video

```bash
python3 scripts/seedance_vi.py generate \
  --request examples/seedance-request.json --run-dir runs/native
```

The complete provider payload is passed through unchanged, including explicit model, assets, generation/edit/extend flags and future provider fields. The omitted model defaults from env. Review `runs/native/source-1.mp4`; `state.json` retains the provider URL and task metadata. The response is cached and the same command resumes the same task without another generation POST.

You can also run `examples/no-dialogue.json` directly. A no-speech job keeps the source video byte-for-byte and makes no Audio 1.5 request. It still needs review for creative requirements and unintended speech.

## Enhance actual spoken Vietnamese

Copy `examples/enhance-existing.json` to your own job, inspect the downloaded video, set actual utterance times/text/speakers, and set `timing_verified=true`. The example timestamps are illustrative, deliberately unverified. A job with unverified timing stops at `needs_timing` and does not spend Audio credits.

For generated video, set `source.video` to its local file and `source.video_url` to the corresponding URL in the native run's `state.json`. For a hosted existing video, `source.video` can be the URL itself. If no hosted URL exists, configure an upload adapter. Voice reference URLs are optional but preferable for character continuity.

```bash
python3 scripts/seedance_vi.py plan --job examples/enhance-existing.json
python3 scripts/seedance_vi.py run \
  --job examples/enhance-existing.json --run-dir runs/enhanced
```

Outputs: original source, generated/trimmed/fitted utterances, downloaded stems, `soundtrack.wav`, `candidate.mp4` or `.mov`, request/response artifacts, `state.json`, `report.json`, and `review.template.json`. The runner verifies unchanged video packet contents. It does not certify pronunciation or perceptual stem quality.

The speech audio is fitted per utterance, not by globally stretching an entire film. Up to 8% tempo adjustment is a development default requiring listening validation; it is not a claimed universal quality threshold. Pitch is preserved. Larger duration mismatch triggers one corrective synthesis within the attempt limit, then stops. Internal word pauses are not automatically forced-aligned.

Duration feedback also adjusts Audio 1.5's documented `speech_rate` control using the measured voiced length. Explicit caller rate settings remain fixed unless `auto_adjust_speech_rate=true`. Live testing showed that textual duration instructions alone can repeatedly return the same voiced length, especially with a reference voice; rate control must be tested directly.

Set `conditioning=text` on each utterance when the source has multiple dialogue turns. This uses text plus optional reference voice; timing and delivery are derived beforehand from the source. Live whole-video conditioning sometimes added unrequested speech and returned the whole scene's voiced span. Text conditioning also works with local sources without a hosted video reference, though large separation inputs can still require an uploader.

## Soundtrack choices

- `separate`: requests vocals/SFX/music stems, retains native background timing and preserves vocal stems OUTSIDE replacement intervals. All vocals inside a target interval are masked, so protected overlapping voices/laughter/singing need supplied clean tracks. The helper cannot automatically detect leakage or arbitrary protected overlap.
- `original`: adds speech over unchanged source audio only with explicit `source_has_target_speech=false`. This is useful when adding requested narration to a source with no target voice.
- `supplied`: mix caller-provided background/per-speaker tracks with their starts and gains. Include any protected speech and nonverbal vocals. Use `intentional_silence=true` for an intentionally empty background. See `examples/multispeaker-supplied.json` for overlapping target utterances and protected sound.

There is no automatic BGM ducking or automatic room reverb: these can change intended sound design. Set gains intentionally or supply preprocessed tracks. A limiter prevents clipping but does not establish a perceptually balanced mix.

## Review and bounded retry

Listen/watch the candidate and fill a copy of `review.template.json`: name the reviewer and set every check explicitly true/false. Add concrete notes. Keep its candidate hash intact.

```bash
python3 scripts/seedance_vi.py review \
  --run-dir runs/enhanced --file runs/enhanced/my-review.json
```

`accepted` requires every check true for the exact current candidate. Otherwise status is `needs_revision`; unreviewed candidates remain `needs_review`. This is an agent/human review contract, not an automated ASR/lip-sync scoring service.

```bash
python3 scripts/seedance_vi.py run \
  --job examples/enhance-existing.json --run-dir runs/enhanced \
  --retry-stage speech:presenter-1 \
  --retry-note "Giữ câu chữ; sửa cách phát âm từ khám phá, tránh giọng đọc đều."
```

Retry `separation` for defective stems or `seedance` for a scene failure. Successful operations remain cached. Defaults allow at most two POSTs per operation. For U utterances, first-pass creation/enhancement typically requires 1 Seedance + U Audio speech + 1 Audio separation request; supply clean tracks to skip separation. An enhancement-only job skips Seedance. GET polling/downloads are not counted as paid generation attempts. Seed ASR query uses POST: these read-only lookups are reported separately from task submissions; neither counter determines invoice cost.

`--retry-note` applies to exactly one speech/separation retry and adds observed correction feedback without changing the authoritative script. For sources with alternate audio streams, processing targets the first audio stream; other audio streams are retained by stream copy.

Timeout on a POST can mean the provider accepted it. The state becomes uncertain and the command will not resubmit. Retrieve the original task/response in the provider console and use:

```bash
python3 scripts/seedance_vi.py recover \
  --run-dir runs/enhanced --operation speech:presenter-1 \
  --response /absolute/path/original-provider-response.json
```

A Seedance polling timeout is different: the task ID is known, so simply resume the same run. Changing a job or local source requires a new run directory; do not use that mechanism to hide retries from the customer's total budget. Keep a request-level ledger when integrating into a service. Do not delete a stale lock until the previous process is confirmed stopped.

## Local references and larger videos

`MEDIA_UPLOAD_COMMAND_JSON` is required for Seed ASR checks of local synthesized WAVs and local model references without hosted URLs. It is a JSON argv array, e.g. `["python3", "/path/to/your-uploader.py", "{path}"]`. The configured program uploads the authorized asset and prints exactly one public HTTP(S) URL. No shell is involved; signed URLs stay in private checkpoints. Use URLs whose validity covers model processing and downstream retries.

Audio 1.5 cannot fetch a local video. Incompatible resolution/FPS/length causes creation of a compatible reference context clip; only this model reference is normalized. Long sources need per-utterance context clips. Separation inputs over 360 seconds require prepared stems or section-level jobs; maintain absolute offsets when assembling the full film. This version does not automatically publish to object storage or assemble arbitrarily long films.

Use `reference_video_url` and `reference_offset` to supply an already hosted context clip: `reference_offset` is the absolute source time represented by clip time zero. This avoids the upload adapter. Ensure the clip meets provider limits and actually contains the utterance.

## Content-based phrase alignment

`align-content` uses saved ASR for the same isolated source speaker and candidate, with the exact script, to place corresponding phrase bodies on the native utterance timeline. It makes no API calls. Use the unmodified audio whose SHA-256 is recorded in each ASR JSON. The source excerpt must start at the chosen utterance timeline zero; shift the output onto the video by that excerpt offset when mixing.

```bash
python3 scripts/seedance_vi.py align-content \
  --voice /path/to/generated-voice.wav \
  --timing-reference /path/to/source-speaker-turn.wav \
  --voice-asr /path/to/generated-asr.json \
  --source-asr /path/to/source-asr.json \
  --script "Exact Vietnamese spoken line" \
  --output /path/to/content-aligned.wav \
  --report /path/to/content-timing.json
```

The helper checks literal candidate content, estimates source correspondence despite native diction errors, and uses word context to associate acoustic groups. It avoids filling a scene window with speech, preserves connected speech when a short source pause has no corresponding candidate cut, and bounds each body stretch to 1.15. Pitch remains unchanged. Reported source correspondence is estimated, not phoneme/visual ground truth. Quiet nonverbal gap removal uses RMS <= -42dBFS and peak <= -28dBFS in this content-aligned path; the report records every discarded region. Audible or uncertain boundaries stop the command.

Run this as an explicit reviewed processing stage. `run --production` still uses its existing utterance fitting; this experimental alignment recipe is not silently enabled.

The optional `scripts/uploader.py` CLI uses the BytePlus TOS SDK (`scripts/requirements-uploader.txt`) and reads TOS_ACCESS_KEY/TOS_SECRET_KEY/TOS_SESSION_TOKEN plus the customer's `TOS_BUCKET_NAME`, `TOS_REGION`, `TOS_ENDPOINT`, `TOS_OBJECT_PREFIX` and `TOS_PRESIGN_EXPIRES` from the private env. It uses hash-based object keys to avoid same-name collisions. Set `MEDIA_UPLOAD_COMMAND_JSON` to the interpreter and script path; the skill does not assume access to the development bucket. A different uploader can implement the same single-URL stdout contract.

For two retained takes using the same speaker and exact identity anchor, `content_timing.align_takes` can choose the least-warped matching phrase from each take. It rejects incompatible phrase partitions, mismatched anchors and any phrase requiring more than the stretch bound. It keeps input/provenance per phrase and makes zero API calls; metadata binding does not certify perceptual continuity. The before-processing review video uses the last full take, while the final may contain phrases from both; expose that distinction.
