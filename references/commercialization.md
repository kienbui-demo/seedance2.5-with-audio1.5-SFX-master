# Customer operation and delivery boundary

This is the current operating contract for the selected Seedance 2.5 + Seed Audio 1.5 skill. It supersedes the earlier decision history retained in the development repository. The goal is natural, correctly spoken Vietnamese that matches the actual video without losing required music, ambience or sound effects. No development result proves a universal one- or two-take human acceptance rate.

## Routing before spending credits

Use the original Seedance video and its audible soundtrack as the first performance reference for an eligible speech repair. The `source_video_fullmix` route is appropriate only when the client permits Audio 1.5 to rebuild speech and sound design together. It keeps Seedance's visual packets, follows the exact client script, and requests one continuous mix. It is not a preservation method for a bit-identical song, an exact SFX asset, or an untouched overlapping speaker. See [route eligibility](source-video-soundtrack-routing.md) and [job fields](job-format.md).

Do not regenerate a no-speech video merely because the skill is available. Keep an approved native mix. If only a bounded line needs correction and other sound must survive, use verified supplied stems and local repair. Whole-vocal separation can remove singing or protected background voices and may damage event SFX. Without independent assets or a safe join, return a review/asset outcome instead of a deceptively polished candidate. A good voice take should not be discarded for a background-only failure.

## Bounded customer job

- Use `plan/run --production` and one shared `request_budget` ledger for the whole order, including Seedance generation, Audio 1.5, ASR submissions, fallbacks and retries. The runner caps paid attempts at two per operation. Read-only ASR query POSTs are tracked separately; these counters are not invoices.
- Keep the original Seedance request and its authoritative script. Verify speech windows on the actual output before setting `timing_verified=true`. Source ASR is diagnostic and can itself be wrong.
- With `ASR_API_KEY`, Seed ASR 2.0 checks the actual generated WAV without target-script decoding context. On a mismatch, retain the take at `needs_text_review` and listen before choosing a retry. A matching transcript cannot certify a Vietnamese vowel, lexical tone, emotional delivery, or music/SFX fidelity. See [Seed ASR](seed-asr.md).
- Run the final hash-bound review for exact text, pronunciation, speaker mapping, visual timing, naturalness, scene emotion, unwanted speech, background continuity, event SFX, and creative constraints. Deliver only an `accepted` candidate. Structural checks alone leave `needs_review`.
- A second Audio 1.5 request should address a recorded fault: a specific lexical error, measured timing shift, or confirmed performance problem. Preserve the same script and all usable checkpoints. If soundtrack preservation fails, change route rather than re-prompting full-mix generation indefinitely.
- A provider POST timeout is an uncertain outcome. Resume a known task or recover the original response; do not silently create a new run to reset the ledger. Stop when the bounded budget is exhausted or a fixed visual slot cannot fit the required complete line naturally.

## Customer configuration and scope

Each customer needs access to Seedance 2.5, their own Seed Audio 1.5 endpoint (`SEED_AUDIO_MODEL`), Seed ASR 2.0 where text checks are required, and a hosted-media uploader. The supplied TOS helper requires that customer's bucket and credentials; [usage](usage.md) explains the adapter contract. `.env` and signed URLs are private and must not be placed in jobs or distributed packages.

The current production language profile is Vietnamese. Thai, Filipino and other target-language work remains development-only until language-specific human review and acceptance measurement; the runner enforces this boundary. See [multilingual experiments](multilingual-experiment.md). The early-access Audio 1.5 guide restricts external release and uses temporary account credentials; confirm current provider terms, endpoint availability and quota before customer rollout. An internal agent package is not proof that public self-service is authorized or that quality is accepted without a listener.
