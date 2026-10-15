# Experimental languages on the source-video soundtrack route

The selected `source_video_fullmix` architecture is language-independent at the video and mixing layers: the original audible Seedance video supplies timing, acting, voices and soundscape; the authoritative script supplies exact words; Audio 1.5 creates one replacement soundtrack; the original video packets are retained. Non-Vietnamese speech is currently a **development experiment**, not a qualified customer profile. The legacy voice-master, per-utterance and minimal-edit routes still synthesize Vietnamese only.

The Audio 1.5 early-access guide lists Thai (`th`) and Filipino (`fil`) among **targets of the separate video-translation mode**. That list does not prove prompted text + reference-video soundtrack generation works equally well in every target language. Do not set `role=dubbing_video` for this script-authoritative repair: translation mode forbids the extra text prompt and does not solve exact scripted lines. Probe the actual Audio 1.5 endpoint and review each language by ear. Seedance 2.5 documents native Thai, but Filipino is outside its listed 11 native languages; a Filipino source performance or lip match may therefore need more scrutiny.

For a single-language experiment, copy the exact original Seedance dialogue or the client's approved script, mark each target line's `language` and `language_name`, and inspect real source timing. Set `audio_routing.strategy=source_video_fullmix`, `policy=rebuild_allowed`, and `allow_voice_reperformance=true`. With `check_spoken_text=true`, set `asr_language` to the matching Seed ASR 2.0 locale. Its documentation includes Thai `th-TH` and Filipino `fil-PH`. Do not leave the Vietnamese `ASR_LANGUAGE` environment default to decide a foreign-language gate. A transcript match only supports spelling/content; it does not certify phonetics, intonation, emotion, speaker identity or lip alignment.

Example Thai fields in a routed job:

```json
{
  "speech": [{
    "id": "speaker-1", "speaker_id": "speaker-1", "language": "th",
    "language_name": "Thai", "kind": "dialogue", "start": 1.2, "end": 3.1,
    "text": "สวัสดีค่ะ"
  }],
  "asr_language": "th-TH",
  "check_spoken_text": true,
  "audio_routing": {
    "strategy": "source_video_fullmix", "scope": "utterance",
    "policy": "rebuild_allowed", "allow_voice_reperformance": true,
    "scene_brief": "Keep the market crowd and footsteps continuous under speech."
  }
}
```

For Filipino, use `language: "fil"`, `language_name: "Filipino"`, and `asr_language: "fil-PH"`. The other required job fields (`version`, `source` or `seedance`, verified timing, soundtrack permissions, and budget) follow [job format](job-format.md). Other Audio 1.5 languages can use the same fields without a fixed language whitelist, but verify the selected model's actual generation support and a matching ASR locale first. If ASR lacks a usable locale, `check_spoken_text=false` is possible only in development with a qualified human listener; production still requires a validated text check. A mixed-language soundtrack currently needs human review because this route has one ASR locale per job.

For each new language, compare source and generated video on exact words, local phonemes/tones or stress, natural prosody, speaker assignment, lip timing, overlapping voices, continuous SFX/music, and unwanted speech. Keep no-speech video native and respect protected source audio. Record first/second-take human acceptance before qualifying a language for customers. The same script may need a different spoken duration in another language; a fixed mouth movement is a quality constraint, not something ASR can repair.
