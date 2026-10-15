# Preservation-oriented audio repair

Use this route when a customer requires an original song, event SFX, ambience bed, or protected speaker to remain unchanged while selected words need correction. The complete-soundtrack `source_video_fullmix` route can re-create the scene but cannot preserve these assets bit-for-bit.

## Determine whether repair is feasible

1. Keep the source video's exact intended script, speaker identities, and visual timing. Mark every protected sound and the interval it occupies. Use ASR to locate speech, never to decide the required words.
2. Prefer customer-supplied independent dialogue, music, ambience, and SFX tracks. A separated vocal/background pair is only a candidate: listen for protected singing, crowd speech, and event sounds that moved to the wrong stem. Demucs or Audio 1.5 separation cannot guarantee one speaker per stem or intact SFX.
3. If protected voice and target speech overlap inseparably, or the required sound is absent from every clean asset, return `needs_assets` or `needs_scope_review`. Do not silently replace a protected sound with a plausible imitation.

## Repair and verify

Generate only the speech needed for the approved repair, using the exact script, real scene acting, and a same-speaker reference only when it helps. Match the source phrase and pause boundaries; do not stretch a whole soundtrack to fit one line. Keep music, ambience, and event SFX on their own timeline. Apply a local join only after checking that it neither cuts a word nor creates a sound-level dip inside speech.

Compare the original and candidate in the affected window and across both joins. Confirm pronunciation and Vietnamese tones, speaker identity, expressive delivery, mouth timing, and continuous protected sound by listening and watching. ASR equality, low waveform difference, and a matching total duration are useful diagnostics but cannot approve the result. If a voice take is good and only the background fails, preserve the take and repair the background within the shared budget.

The [source-video routing guide](source-video-soundtrack-routing.md) explains when complete-soundtrack re-performance is appropriate. The [job format](job-format.md) and [runbook](agent-runbook.md) specify production limits and final review.
