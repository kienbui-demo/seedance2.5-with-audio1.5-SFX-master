# Job format v1

The runner accepts JSON, not shell expressions. `seedance` is the opaque provider request and is not reconstructed from a restricted subset of fields. `source` is an existing output from any Seedance workflow. Choose exactly one.

```json
{
  "version": 1,
  "source": {
    "video": "https://example.com/full-video.mp4"
  },
  "timing_verified": true,
  "speech": [
    {
      "id": "line-1",
      "speaker_id": "host",
      "language": "vi",
      "kind": "dialogue",
      "start": 1.0,
      "end": 3.5,
      "text": "Xin chào, rất vui được gặp bạn!",
      "delivery": "Giọng nữ miền Nam, thân thiện, giữ cảm xúc trong video.",
      "voice_url": "https://example.com/host-voice.wav",
      "gain_db": 0
    }
  ],
  "soundtrack": {
    "mode": "separate",
    "protected_vocal_overlap": false
  },
  "max_attempts": 2
}
```

## Fields

| Field | Meaning |
|---|---|
| `version` | Required integer 1 |
| `seedance` | Full CreateContentsGenerationsTasks request; unknown provider fields retained |
| `voice_master` | Alternative to seedance/source: untimed natural-length utterances plus optional master duration/gap |
| `source.video` | Existing local path or HTTP(S) URL |
| `source.video_url` | Matching hosted URL for a local source; must contain the same video |
| `timing_verified` | True only after checking the actual utterance timings |
| `speech` | Target spoken lines; Vietnamese is the qualified default, while other languages are experimental on `source_video_fullmix` only. Omitted/empty means no replacement. |
| `speech[].id` | Unique file-safe ID, e.g. `host-1` |
| `speaker_id` | Stable character identity across utterances/sections |
| `language` | `vi` by default; e.g. `th` or `fil` for experimental source-video fullmix. Other routes remain Vietnamese-only. |
| `language_name` | Required for non-Vietnamese source-video fullmix; explicit spoken language name in the Audio 1.5 prompt, e.g. `Thai`, `Filipino`. |
| `kind` | `dialogue`, `voiceover`, or `offscreen` |
| `conditioning` | `video` (default) or isolated `text`; prefer text per utterance for multi-turn dialogue |
| `timing_mode` | `strict` (default) or `window` for VO/offscreen; shorter window speech retains pace with tail padding |
| `voice_master_ref` | Object with accepted master `run_dir` and `utterance_id`; speaker/text/hash/review must match; no new synthesis |
| `asr_transcript_aliases` | Explicit alternate full transcripts for orthographic representations; no inferred pronunciation/paraphrase aliases |
| `start`, `end` | Seconds on the actual source playback timeline, zero based |
| `text` | Exact authoritative script in the target language, retaining its spelling and diacritics |
| `delivery` | Emotion, dialect, articulation and performance constraints |
| `voice_url` | Optional reference voice, wav/mp3, meeting Audio reference limits |
| `performance_reference` | Object with audio `path` from this actual source speaker/turn; local path or URL, 2–30s, <=15MB; replaces the generic timbre-only prompt |
| `speaker_reference` | Object with clean audio `path` for this speaker; 2–30s, <=15MB; script controls diction and the sample controls vocal identity |
| `acting` | Scene-independent performance object: context, intent, relationship, style, dialect, ordered beats with text/delivery and optional pause_after_seconds |
| `scene_image` | Optional image path for image + text mode; cannot be combined with audio/video references on the tested endpoint |
| `match_source_loudness` | Boolean; match active-frame RMS to the source performance reference with gain/headroom bounds; requires performance_reference; not LUFS certification |
| `reference_video_url` | Optional hosted context clip for this utterance |
| `reference_offset` | Absolute source time corresponding to context time zero; defaults to 0 |
| `audio_config` | Optional documented speech/loudness/pitch rate and sample rate settings |
| `auto_adjust_speech_rate` | On a measured duration retry, adjust the documented rate control; defaults true unless speech_rate was explicitly set |
| `gain_db` | Mix gain for the utterance |
| `soundtrack.mode` | `original`, `separate`, or `supplied` |
| `source_has_target_speech` | Explicit false required when adding speech over `original`; `source_video_fullmix` replaces the whole audio track and is exempt |
| `protected_vocal_overlap` | True blocks whole-vocal separation; supply prepared tracks |
| `soundtrack.tracks` | In supplied mode: objects with `path`, optional `start`, `gain_db`, `mute_intervals`, `active_intervals`, `gain_envelope` |
| `intentional_silence` | Explicitly allows an empty supplied background / no separated background |
| `max_attempts` | Default 2 per operation; >2 requires `--development` and configured development cap |
| `check_spoken_text` | Blind transcription gate before assembly; default true for voice_master, required by --production when speech is generated/replaced |
| `asr_language` | For non-Vietnamese fullmix with `check_spoken_text=true`, explicit matching Seed ASR locale such as `th-TH` or `fil-PH`; the job must use one target language for this gate. |
| `text_mismatch_policy` | Root-level `review` or `retry`; default `review` for Seed ASR, legacy `retry` for Lite. Review retains a mismatched take without automatic regeneration; explicit retry follows confirmed synthesis error. |
| `request_budget` | Object with shared ledger path and positive integer max_posts, used across all runs/stages of one order |

Provided tracks are audio aligned to the same source timeline (or assigned explicit `start`). Include all non-target sounds that the final film needs. Supplied mode treats them as prepared sound design; it does not automatically strip target voices out of them.

`performance_reference` cannot be combined with an unrelated `voice_url` or `voice_master_ref`. Use one speaker's actual utterance, retaining its internal pauses; pad a short reference to at least 2s with silence without extending `start/end`. The prompt requests source acting transfer, which remains a quality goal requiring listening. Level matching preserves relative native speaker levels; it does not restore emotion or repair distorted generated speech. The runner does not automatically extract per-speaker references, align phonemes, run Demucs, or reconstruct a full soundtrack. See [preservation-oriented repair](preservation-repair.md) for the route and its limits.

`speaker_reference` and `performance_reference` are mutually exclusive. Prefer speech already heard to have correct Vietnamese diction when the native clip has errors. `acting.beats` must concatenate to the exact script (word order and Vietnamese diacritics retained); delivery descriptions are acting directions, not extra lines. No fixed genre/case list is built into the compiler. `pause_after_seconds` is a natural performance guide, not a timing guarantee. `scene_image` supports local/URL jpg/png/webp; a live request confirmed it needs role `reference_image`, and a second confirmed image reference cannot be combined with audio/video references. Images can still inform the acting brief separately. Translation `dubbing_video` remains a separate contract.

The reusable `seedvoice.rhythm.align_pauses` helper checks detected voice groups at three thresholds, confirms corresponding pre-pause duration, and edits only sufficiently quiet PCM. It preserves all other samples and reports uncertainty rather than cutting words. This helper is used in the development postprocessing demonstration; it is **not automatically applied by production run**, not phoneme alignment, and not enough to certify complete lip sync. Verify speaker isolation and beat correspondence before using its repair in an assembly.

`mute_intervals` suppresses a track within `[start,end)` intervals; `active_intervals` keeps it only within those intervals. Values use the track timeline before its optional `start` offset. These gates remain hard for compatibility. A supplied plan that mutes a track must have other actual audio assets covering that interval, unless `intentional_silence=true` explicitly allows the gap. Coverage is checked before speech synthesis; it does not certify separator content.

`gain_envelope` is an ordered array of `[time_seconds, linear_gain]`, with gains in `[0,1]` and distinct increasing 48 kHz sample positions. The mixer interpolates linearly, holds the first/last gain outside endpoints and multiplies it by `gain_db` and any interval gates. For example, a native mix with `[[0,1],[1,1],[1.08,0],[1.92,0],[2,1]]` and background with its complementary gains keeps the shared bed present while replacing words within 1.08–1.92s. Use equal, complementary linear ramps; equal-power fades can amplify correlated background. No global ducking or per-stem loudness normalization is added.

### Optional constraint-based audio routing

`run` accepts `audio_routing` to apply separate speech and soundscape plans. It reuses prepared, blind-ASR-checked voices; prepare those once through the natural-voice workflow before routing. Missing prepared voices return `needs_voice_preparation` rather than silently creating a different take. All stages share the same `request_budget` ledger. Existing jobs without this field keep their prior behavior.

| Field | Meaning |
|---|---|
| `audio_routing.policy` | `preserve` by default, or `rebuild_allowed` when changing sound design is permitted |
| `audio_routing.strategy` | `standard` by default; `source_video_fullmix` sends the original audible source video as the sole media reference and generates a complete replacement soundtrack |
| `audio_routing.scope` | `utterance` or `minimal`; minimal retains suitable native phrases and repairs only unsafe phrases |
| `audio_routing.background_fidelity` | `unknown`, `verified`, or `failed`; RMS/no-speech ASR does not supply this verdict |
| `audio_routing.fidelity_review` | For `verified`: `reviewer`, source-video `source_sha256`, and complete `background_sha256s` list, checked against actual assets |
| `audio_routing.protected_intervals` | Objects with source-timeline `start`, `end`, optional description. Changes overlapping protected native sound require appropriate assets |
| `audio_routing.protected_speech` | Preserved speech objects `{start,text}` for final mixed transcript ordering |
| `audio_routing.remove_extra_intervals` | Explicit complete native speech-removal regions outside the target script |
| `audio_routing.allow_voice_reperformance` | Must be explicitly true for joint full-scene generation; that branch regenerates voice as well as music/SFX |
| `audio_routing.scene_brief` | Short event-ordered sound description: requested ambience/music, action-tied effects, continuity and stops. See [sound-prompt design](sound-prompt-design.md); do not add unsupported sources. |
| `audio_routing.preview_native_matches` | ASR-only native retention proposal, allowed only with `--development`; never a pronunciation certificate |
| `speech[].prepared_voice` | `{path,sha256,speaker_id,asr}` for the complete prepared turn; `asr` is a local saved recognition JSON bound to these audio bytes |
| `speech[].native_audio` | Same bindings for actual source-speaker audio; add `source_video_sha256` for provenance, required with native listening review |
| `speech[].native_keep_review` | `{reviewer,source_sha256,phrases:[{text,token_start,token_end}]}`. Exact phrase text and token bounds prevent an approval applying to another repeated phrase |
| `soundtrack.tracks[].type` | In routed jobs explicitly label `native_mix`, `background`, `bgm`, or `sfx`; only non-vocal assets provide repaired-region backgrounds |

Minimal edits use punctuation-based phrase units and corresponding ASR pauses, corroborated by acoustic activity. Changes in word count, no safe pauses, excess donor duration or overlapping target speakers return a review/asset outcome instead of guessed word cuts. Retained native regions keep the entire original mix. Donor phrases preserve their tempo; their position follows source-content onset. For the standard full-scene branch, the runner sends a silent video reference and checked clean speech refs to Audio 1.5; it uses the returned combined track directly, with no separation/re-splicing. Full-track duration mismatches are retained for review, never hidden by stretching sound effects. Every exported candidate remains `needs_review` until explicit artifact-bound checks pass.

`source_video_fullmix` is the selected route for eligible speech repairs using the audible source video. It requires `source.video` plus a matching `source.video_url` (or a configured uploader), `timing_verified=true` after actual source inspection, exact `speech[].text`, `audio_routing.policy=rebuild_allowed`, `audio_routing.allow_voice_reperformance=true`, and a concise `scene_brief`. No `prepared_voice`, isolated reference audio or stems are required. The runner supplies the video with `role=reference_video`, checks generated duration and blind ASR transcript, then stream-copies the original video packets with the new audio. It refuses protected source sound and leaves the result at `needs_review`. With empty `speech`, routing keeps the native video and soundtrack. See [source-video routing](source-video-soundtrack-routing.md) for eligibility and review criteria. Existing jobs without this explicit strategy retain their previous behavior.

For every new `source_video_fullmix` synthesis attempt, the agent must run the bundled [SeedAudio prompt optimizer](seedaudio-prompt-optimizer/SKILL.md) on the `prompt-draft` output and save `RUN_DIR/source-video-fullmix-N.prompt.json`. The handoff JSON contains `optimizer_skill`, `optimizer_version`, `source_sha256` from the draft, and the optimizer's final `optimized_prompt`. The runner uses that text in the Audio 1.5 payload and blocks missing, stale, or script/timing-corrupt handoffs before a paid call. A resumed successful checkpoint retains its original request. See [agent runbook](agent-runbook.md) for the exact commands.

Non-Vietnamese speech is available only as an experimental variation of this route. Set `language` and `language_name` on every non-Vietnamese line, and `asr_language` when using blind text checks. Use `--development`; `--production` rejects these jobs pending language-specific human evaluation. See [multilingual experiments](multilingual-experiment.md).

For example, after inspecting the actual source timing:

```json
{
  "version": 1,
  "source": {"video": "original.mp4", "video_url": "https://example.com/the-same-original.mp4"},
  "timing_verified": true,
  "speech": [{"id": "woman-1", "speaker_id": "woman", "language": "vi",
              "kind": "dialogue", "start": 2.8, "end": 4.6,
              "text": "Cậu giữ bánh xe giúp mình nhé?",
              "acting": {"intent": "Ask a friend to steady the wheel.",
                         "style": "Light, friendly, spontaneous question."}}],
  "soundtrack": {"mode": "original"},
  "audio_routing": {"strategy": "source_video_fullmix", "scope": "utterance",
                    "policy": "rebuild_allowed", "allow_voice_reperformance": true,
                    "scene_brief": "Tool taps and street ambience continue under speech."},
  "check_spoken_text": true,
  "max_attempts": 2
}
```

Prepare such paired tracks with `seedvoice.soundtrack.replacement_tracks(native, backgrounds, intervals, vocal_spans)`. The helper merges overlapping removal windows, requires background, places up to 80 ms fades in available non-word handles with a 40 ms word guard, and refuses unsafe joins. Supply all native word spans from source inspection (cached ASR helps but does not certify phoneme boundaries). Protected voices overlapping a removal window still require per-speaker assets; a crossfade does not solve that overlap. Keep the complete old utterance removed even when replacement is shorter. Preserve approved speech SHA/offset during background-only repairs. Inspect clicks, leakage, music/SFX details and separator loss; AAC is reencoded at export.

Two target speakers may overlap and are mixed independently. If an untouched voice or song overlaps a target voice, whole-vocal masking cannot preserve it; prepare independent tracks. If the desired text has more/fewer spoken syllables than the actual video, preserve the user's text but report that timing may be infeasible with fixed visuals.

## Generation/edit/extension compatibility

The wrapper checks only documented non-obvious structural constraints: explicit `edit` needs `reference_video`, adaptive ratio and duration -1; `extend` needs a reference video and adaptive ratio; first/last frame tasks use adaptive ratio and last frame requires first frame. It does not fetch every input asset to prove provider compliance. The provider remains authoritative for model/asset/moderation/codec constraints. Do not blindly default `auto` to `reference` or clamp requested durations.

Original guide: Audio reference videos 4–360s with size/resolution limits; audio references 2–30s, up to six. Only one video is submitted per speech request here. Early-access separation is documented separately. The guide's ordinary-video role inconsistency is exposed via `SEED_AUDIO_VIDEO_ROLE`; live testing confirmed `reference_video` is required on the supplied endpoint. Payloads never use `dubbing_video` for speech repair.

## Review artifact

`review.template.json` is generated for a candidate with its SHA-256 and required checks. A submitted review needs a nonempty `reviewer`, the same hash and a boolean for every check. Notes should identify what was heard/seen. Quality acceptance is explicit; structural checks alone leave the candidate unaccepted.

New spoken-video reports require `speech_naturalness` and `scene_emotion_match` in addition to text, pronunciation, timing and delivery. The report's `review_criteria` describes smooth phrasing, natural emphasis/pitch/breaths/vocal texture and emotional fit to the actual expressions/actions. These are perceptual checks; neither ASR nor a waveform metric may automatically set them true. Voice masters require naturalness and `performance_intent_match` against the intended brief; actual scene emotion is checked after the video exists. Correct words with flat or mismatched delivery remain `needs_revision`.

Voice-master reviews additionally bind `voice_master_manifest_sha256` (speaker/text/path/timing/utterance hashes). Keep it from the generated template. Reusing a master validates this manifest, its accepted review and actual audio hashes. See [commercialization](commercialization.md) for stage routing; master files are speech only, not a complete music/SFX soundtrack.

## Seed ASR text checks

With `ASR_PROVIDER=byteplus`, the runner uploads the isolated generated WAV, checks that the hosted bytes match, submits one Seed ASR task and compares its transcript with the script locally. It does not send the script as context or hotwords. Checks retain provider/resource, audio hash, utterances and word times. Results are cached and pending tasks resume with the same request ID. See [configuration and limitations](seed-asr.md).

A mismatch under `text_mismatch_policy=review` writes `text-review-ID.json` with status `needs_text_review` and stops assembly without automatically spending another voice take. Verify the retained audio before deciding to retry. Explicit transcript aliases remain spelling representations only, never a way to accept an audible pronunciation error. Word timestamps support timing diagnosis; this change does not automatically cut words, stretch speech or certify mouth alignment.
