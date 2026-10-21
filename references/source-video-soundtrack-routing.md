# Source-video-conditioned soundtrack routing

This is the selected default for eligible Vietnamese speech repairs. It uses the complete
Seedance video **with its original audio** as an Audio 1.5 `reference_video`, plus
the authoritative spoken script and a short soundscape brief. It must not be
selected by case ID, genre, or an ASR match alone.

## What the live trials establish

- A video-only reference can yield a script-matching blind ASR transcript and
  source-like timing without an extra voice reference. Case 15's first video-only
  take had estimated turn-boundary deltas of +0.10/+0.02 seconds for the woman
  and +0.06/+0.06 for the man. The user selected this take as the formula to
  generalize; lexical tone and naturalness still require per-artifact review.
- The added clean female reference in case 15 produced a voice the user called
  heavy despite matching text/timing. Adding the native female reference made
  the middle of the line wrong by ASR. More reference audio is not a monotonic
  quality improvement.
- Video-conditioned full soundtracks for new voice-over and dialogue scenes
  (19 and 20) matched the authoritative script by ASR. In case 20, measured
  native dialogue anchors in the second prompt reduced approximate start/end
  lag from +0.28/+0.48 to +0.16/+0.28 seconds. This is a diagnostic, not lip-sync
  acceptance; local source ASR text was inaccurate.
- Full soundtrack generation may alter music, SFX, speaker timbre, or Vietnamese
  lexical tones. The source video's own erroneous pronunciation may be copied.
  Neither ASR equality nor matched timing proves those qualities.

## Route by requirements and source evidence

| Source and customer constraints | First route |
| --- | --- |
| No target speech to repair, or native target speech is approved | Keep native soundtrack |
| Add narration over an approved bed without removing a source speaker | Add checked voice over native/supplied bed |
| Only bounded speech is wrong and soundtrack or protected voices must remain | Minimal/layered repair with independently verified stems and safe joins |
| Native acting is useful, target speech or sound design needs re-performance, and rebuilding the entire soundtrack is permitted | Source-video-conditioned full soundtrack |
| Native acting is unsuitable or there is no useful source voice, while complete rebuilding is permitted | Video/text performance plan with a validated reference only if needed |
| Required source sounds or protected overlaps cannot be reconstructed | Stop with `needs_assets`/`needs_scope_review`; do not silently discard them |

Set the route explicitly as `audio_routing.strategy=source_video_fullmix` when the
requirements permit it. It is inapplicable when the customer
requires bit-identical music/SFX or protected overlapping voices in the original.

## One/two-call candidate policy

1. Build a scene manifest: immutable source-video hash; exact spoken script from
   the video-generation prompt or client; target/protected speakers; measured
   speech windows where reliable; acting intent; music, ambience, and event cues;
   and preservation constraints. Source ASR locates and diagnoses speech, but
   never replaces the authoritative script.
2. Before the first Audio 1.5 request, compile the prompt draft from the manifest,
   run the bundled [SeedAudio prompt optimizer](seedaudio-prompt-optimizer/SKILL.md),
   and save the attempt-specific handoff. The runner checks its source hash,
   script, speaker mapping and measured windows before any paid request. Send the
   original video URL with `role=reference_video` and the optimized prompt.
   Request one continuous soundtrack containing all authorized speech, music,
   ambience, and SFX. Do not add voice references by default. The source supplies
   natural acting and sound context; quoted text controls words and lexical tones.
   Write the `scene_brief` as an audible sequence of continuous beds and
   action-tied effects using [sound-prompt design](sound-prompt-design.md),
   respecting any requested stop or silence.
3. Verify exact output bytes with blind Seed ASR 2.0 when speech exists, compare
   speaker order and source/target word windows, confirm video packets unchanged,
   and review timbre, lexical tones, lip sync, music/SFX continuity and scene
   emotion. ASR is insufficient for final pronunciation or naturalness approval.
4. If a second request is justified, change only the failed dimension: corrected
   measured dialogue anchors for timing, an approved same-speaker identity
   reference for timbre, or a brief correction of the observed lexical error.
   If preservation constraints were violated, switch to minimal/layered repair
   instead of another full soundtrack. Keep every candidate and its failure
   evidence; never silently promote the second take. Re-run the optimizer on a
   draft containing the exact retry note and save the next attempt's handoff.

The routed runner offers `audio_routing.strategy=source_video_fullmix` as
the chosen full-soundtrack route. It accepts the original audible video, exact
script, and scene brief without prepared voices. The older standard
`full_soundtrack` path still uses a silent reference video plus prepared voices.
Continue measuring first- and second-attempt **human-approved** rates across
dialogue, voice-over, no-speech, overlaps, protected audio, action/SFX and
multi-cut scenes. Record actual Audio 1.5 calls and 500/timeout fallbacks.
