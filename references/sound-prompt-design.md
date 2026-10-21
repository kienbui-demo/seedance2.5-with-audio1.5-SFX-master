# Sound writing for source-video fullmix

Use this when `audio_routing.strategy=source_video_fullmix` rebuilds the entire soundtrack. The runner compiles a source prompt from the job; the agent must then run the bundled [SeedAudio prompt optimizer](seedaudio-prompt-optimizer/SKILL.md) and hand its optimized prompt back to the runner before Audio 1.5 is called. The agent supplies an accurate `scene_brief` and per-turn `acting` from the client's brief and the actual source video. The optimizer skill and its references are inside this package; the original ZIP is not needed at runtime.

## Prepare the sound inventory

1. Lock every intended spoken line **verbatim** from the client or original generation prompt, with stable speaker ID, measured source window, and whether it is dialogue, voice-over, or offscreen speech. Do not let source ASR replace the text. Keep pronunciation corrections out of the quoted line unless the client actually changes the script.
2. Distinguish continuous ambience/music from discrete event sounds. For each requested layer, record its audible source, when it enters or changes relative to a visible action or line, and how it carries through or ends. Respect specified stops, silence, no-music constraints, and protected audio. Never add instruments, effects, speech, or character attributes just to fill a template.
3. Put a short event-ordered description into `audio_routing.scene_brief`. Explain the relationship between layers, especially what remains audible **during** dialogue and inside pauses. Describe a sound's natural onset and decay when the action supports it. Keep the whole-scene brief concise; do not repeat all effects under every line.
4. Put each turn's intent and current delivery in `speech[].acting` or `delivery`: whom the character addresses, emotion, pace, breath, and a meaningful inflection change. Stable voice identity comes from the video reference. Avoid uniform “natural, emotional, high quality” adjectives and do not infer permanent timbre from a line of text.

For example, a bicycle-repair scene might use:

```json
"scene_brief": "Street ambience remains present. Small tool taps follow the visible work on the bicycle and decay naturally. The ambience and taps stay audible beneath both speakers rather than stopping at their first words."
```

This is a sound-design description, not an instruction to synthesize new dialogue. The runner combines it with the original audible video, measured windows, exact lines, and acting directions, then requires the optimizer handoff. Its API payload still requests one continuous WAV and keeps the source video packets when muxing. Prompt optimization runs in the agent before submission; it does not add a paid Audio 1.5 call.

## Review the result

Listen for wrong Vietnamese lexical tones even when blind Seed ASR 2.0 returns the exact script. Check speaker identity, expressive flow, lip timing, event placement, and whether ambience/music persists through syllables and across cuts. The source video's own bad pronunciation can influence a new take. A prompt can improve sound detail without fixing every phonetic error; keep the candidate at `needs_review` until the hash-bound perceptual review is complete. A fullmix re-performance may change music, SFX and timbre, so use preservation-oriented routing when any of them must remain exact.

The 2026-10-21 exploratory A/B used five matched source videos and fresh current/optimized Audio 1.5 takes. The user heard a modest improvement in sound detail. That feedback supports this writing update; it does not establish a general first-pass acceptance rate or automatic pronunciation correctness.

Runs started before this prompt update keep their already-submitted request when resumed. An explicit retry needs a fresh optimized prompt bound to the retry correction within the original attempt and order budget. New customer jobs require the handoff by default; do not open another run merely to bypass a failed attempt.
