# Seedance Vietnamese Audio

An agent skill for Seedance 2.5 video orders that need natural, accurately spoken Vietnamese. It uses Seed Audio 1.5 to re-perform eligible dialogue and soundscapes, or preserves the native audio when repair is unnecessary. The agent follows the exact intended script, checks the real video timing, and returns a candidate for final listening and visual review.

This is an **internal preview package**. Check your Seed Audio 1.5 access and provider redistribution terms before any external release. No provider keys, model endpoint IDs from the development account, source videos, or development run artifacts are included.

## Install and configure

Place this directory in your agent's skills folder under the name `seedance-vietnamese-audio`. Read [SKILL.md](SKILL.md) for the agent workflow. You need Python 3.10+, `ffmpeg`, `ffprobe`, and enabled provider accounts. The optional TOS uploader needs `pip install -r scripts/requirements-uploader.txt`.

```bash
cp .env.example .env
python3 scripts/seedance_vi.py doctor
```

Fill `.env` with your own `SEEDANCE_API_KEY`, `SEED_AUDIO_API_KEY`, and your account's `SEED_AUDIO_MODEL`. Customer speech checks use `ASR_API_KEY`. For local media, configure `MEDIA_UPLOAD_COMMAND_JSON` and a customer-owned uploader; the included TOS helper is optional. Keep `.env` outside commits. `doctor` checks local tools and settings, not live provider access. See the [agent runbook](references/agent-runbook.md) for the full setup contract.

## Ask the agent

Invoke `$seedance-vietnamese-audio` with a new Seedance brief or an existing video. Give exact dialogue with speaker names, scene action, and what music, voices, or effects must stay unchanged. The [human guide](references/human-guide.md) shows request examples and choices. The agent chooses the audio route: keep native sound for an approved no-dialogue video; re-perform a complete soundtrack when speech and sound may be rebuilt; or use verified independent tracks when particular sounds must be preserved.

The agent creates a job JSON, inspects actual source timing, and runs the bundled [SeedAudio prompt optimizer](references/seedaudio-prompt-optimizer/SKILL.md) on a `prompt-draft` before every Audio 1.5 fullmix attempt. The optimizer handoff is required before the paid request. Then the agent runs:

```bash
python3 scripts/seedance_vi.py plan --job /path/to/job.json --production
python3 scripts/seedance_vi.py run --job /path/to/job.json --run-dir /path/to/run --production
```

For an existing video eligible for a rebuilt mix, start from [examples/source-video-fullmix.json](examples/source-video-fullmix.json). Its URL, script, time windows, and budget are placeholders; `timing_verified` must stay false until the agent checks the source. The job route lives in JSON, while `--production` or `--development` controls execution. The [runbook](references/agent-runbook.md) and [job format](references/job-format.md) cover generation, retry, recovery, and review.

Vietnamese is the current customer profile. Thai, Filipino, and other languages require `--development` and a fluent reviewer. A final candidate is deliverable only after a hash-bound review of words, pronunciation, voice identity, emotion, mouth timing, music, and SFX continuity.
