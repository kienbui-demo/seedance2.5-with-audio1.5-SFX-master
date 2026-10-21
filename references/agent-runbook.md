# Agent runbook: customer video orders

Run from the skill directory with Python 3.10+, `ffmpeg`, and `ffprobe`. Read [SKILL.md](../SKILL.md) for route selection and [job format](job-format.md) for exact JSON fields. The agent writes the job JSON from the customer's video brief; customers should not need to operate the CLI themselves.

## Customer-owned configuration

Copy `.env.example` to a private `.env` and fill only services the order uses. Process environment variables override that file. Never copy development keys, signed URLs, or `.env` into an agent package or report.

| Order requirement | Configuration |
| --- | --- |
| Generate, edit, or extend video with Seedance | `SEEDANCE_API_KEY`; configure the customer's model/base URL if their account differs |
| Reperform or synthesize sound with Audio 1.5 | `SEED_AUDIO_API_KEY` and the **customer's enabled** `SEED_AUDIO_MODEL` endpoint |
| Production spoken-text check with Seed ASR 2.0 | `ASR_PROVIDER=byteplus`, `ASR_API_KEY`; use `ASR_LANGUAGE` or job `asr_language` for the language being checked |
| Upload a local reference video, local ASR WAV, or normalized context clip | `MEDIA_UPLOAD_COMMAND_JSON` pointing to a customer-owned uploader that prints one reachable HTTP(S) URL. The optional [TOS helper](../scripts/uploader.py) also needs the customer's TOS bucket and AK/SK/STS settings; install [its dependency](../scripts/requirements-uploader.txt). A hosted source and hosted Audio output may avoid local upload. |

The keys supply authentication, but the account must also have model/endpoint access, quota, and usable media URLs. `doctor` checks local tools and presence of settings only; it does not test provider entitlement. The supplied early-access guide restricts external launch; verify current provider terms before customer distribution.

## Select the route, then the CLI mode

The **audio route is a job JSON decision**, not a CLI switch. For the selected complete-soundtrack repair set `audio_routing.strategy` to `source_video_fullmix` and use [the template](../examples/source-video-fullmix.json). For protected songs, exact SFX or voices, use the preserve/supplied-track route from [route eligibility](source-video-soundtrack-routing.md). For an approved no-speech source, use `speech: []` and keep its native audio.

| CLI option | Agent use |
| --- | --- |
| `doctor` | Check local prerequisites and configured keys; zero provider calls. |
| `plan --job JOB --production` | Validate a customer job and estimate first-pass POSTs; zero provider calls. |
| `prompt-draft --job JOB --duration SECONDS` | Print the exact source prompt and hash for the bundled optimizer; zero provider calls. Use actual source duration. |
| `run --job JOB --run-dir DIR --production` | Execute or resume one immutable job/checkpoint. Use for customer work, including source-only generation. |
| `run ... --stop-after-video` | Generate/download Seedance, then stop to inspect real dialogue timing. |
| `run ... --retry-stage source-video-fullmix --retry-note "OBSERVED FAULT"` | Explicitly retry the selected fullmix operation within the shared budget after listening. Other operation names are in `state.json`; examples include `seedance`, `separation`, and `speech:ID`. |
| `review --run-dir DIR --file REVIEW.json` | Attach a human/agent listening review to the exact candidate hash. |
| `recover --run-dir DIR --operation OP --response RESPONSE.json` | Restore a provider response after an uncertain POST without resubmitting. |
| `--development` | Experimental budget/language runs only; do not present these as production-qualified. |

`--env /path/to/customer.env` is a **global option before the subcommand**, for example `python3 scripts/seedance_vi.py --env /secure/customer.env doctor`. `--production` and `--development` are mutually exclusive. `generate --request ...` is a standalone Seedance helper and does **not** carry the order-level production ledger; use `run --production` for a customer order.

## Execute an order

1. Preserve the original Seedance request and exact intended dialogue from the brief. Write one shared `request_budget.ledger` path and `max_posts` for the whole order. Keep a stable copy of the request/script outside run checkpoints.
2. If the source is already hosted, inspect it and create an existing-source job. If video must be generated first, create a **source-only** job with `seedance` and `speech: []`, then run it with `--production`; its `candidate` is the native video. Use the same ledger in the next job. For a generation job that already has speech, `--stop-after-video` pauses before audio work, but changed timings require a **new job and new run directory** because the job hash is immutable. Never open a new run to hide retries from the ledger.
3. Watch and listen to the actual source. Map every intended line to a speaker and real `[start,end]` window. ASR may help locate speech, but the original script controls words. Set `timing_verified=true` only after this inspection. If no target speech exists, keep the native mix and review it; do not request Audio 1.5.
4. For eligible repair, fill [source-video-fullmix.json](../examples/source-video-fullmix.json) with the exact script, real windows, actual URL or customer uploader, `check_spoken_text=true`, and the shared ledger. Write `scene_brief` from the sound inventory using [sound-prompt design](sound-prompt-design.md): continuous beds, discrete sounds tied to actions, and their behavior under speech.

   **Optimize before Audio 1.5:** Read the bundled [SeedAudio prompt optimizer SKILL.md](seedaudio-prompt-optimizer/SKILL.md) and its relevant references. Obtain the actual video duration with `ffprobe`, then get the deterministic draft:

   ```bash
   python3 scripts/seedance_vi.py prompt-draft --job /path/to/job.json --duration ACTUAL_SECONDS
   ```

   Apply that skill to the returned `source_prompt`, using the actual scene observations and fixed customer requirements already recorded in the job. Save **one** JSON file at `RUN_DIR/source-video-fullmix-1.prompt.json` with `optimizer_skill`, `optimizer_version`, and `source_sha256` copied from the draft, plus `optimized_prompt` containing the optimizer's final plain-text prompt. Keep each line verbatim and once, its `[start.s:end.s]` tag, speaker ID, language, and the requested sound layers. This is the agent's prompt-optimization step; no extra Audio 1.5 generation is involved. The runner blocks the paid request if the handoff is missing or stale.

   Then run:

   ```bash
   python3 scripts/seedance_vi.py doctor
   python3 scripts/seedance_vi.py plan --job /path/to/job.json --production
   python3 scripts/seedance_vi.py run --job /path/to/job.json --run-dir /path/to/run --production
   ```

   For an explicit second take, first run `prompt-draft ... --correction "OBSERVED FAULT"`, optimize that new draft, and save `RUN_DIR/source-video-fullmix-2.prompt.json`. Then use `run ... --retry-stage source-video-fullmix --retry-note "OBSERVED FAULT"` with the **identical** note. A resumed successful request uses its saved payload and needs no new optimizer pass.

   For other Audio 1.5 operations in production (`speech:ID`, `full-soundtrack`, `separation`), the first `run` writes `RUN_DIR/OPERATION-N.prompt-draft.json` and pauses before the paid Audio request. Read that draft, apply the same bundled optimizer skill, and save `RUN_DIR/OPERATION-N.prompt.json` with the three metadata fields copied from the draft plus `optimized_prompt`. Resume the **same** job and run directory. After a retry, repeat with the new `N` and new draft; do not reuse a prior prompt. Runtime speech drafts must retain the exact quoted line; separation drafts must retain the `speaker`, `sfx` and `bgm` output types.

5. Read `report.json` and `state.json`. `needs_timing`, `needs_reference`, `needs_text_review`, or `needs_timing_review` means the candidate is not ready; inspect the retained assets and fix the stated issue within the budget. If `candidate.mp4` exists, watch/listen to it, fill `review.template.json` with a reviewer, notes and **every** required boolean check, and submit `review`. Deliver only a report with `status=accepted` bound to the current candidate SHA-256. See [usage](usage.md) for review/recovery examples.

For Thai, Filipino, or another language, use `--development`, the exact language in each line, a matching Seed ASR locale, and a qualified listener; Vietnamese is the production-qualified profile. Do not infer success for all Audio 1.5 languages from a model capability claim.
