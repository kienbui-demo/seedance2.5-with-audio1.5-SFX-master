# How a person controls this skill

Invoke the agent with `$seedance-vietnamese-audio` and describe the video you want, or give it an existing Seedance video. The agent turns your request into a job, runs the CLI, and returns a reviewable video plus report. You do **not** need to write JSON or choose CLI flags unless you are integrating the runner yourself. Set up your own provider credentials as described in the [agent runbook](agent-runbook.md); the agent must never ask you to paste a secret into a video prompt.

## Choices that change the result

| Tell the agent | What it does |
| --- | --- |
| “Create a new video” or “edit/extend this video” | Pass your full Seedance request through. The agent preserves the requested model mode, reference assets, duration, aspect ratio, action, and camera instructions. If there is dialogue, it inspects the generated video before audio repair. |
| “Keep the original sound; there is no dialogue to fix” | Keep the native soundtrack. No Audio 1.5 generation is needed. |
| “Fix these exact spoken lines; the music/SFX can be re-created” | Use the original audible video as Audio 1.5's reference and request a complete scene-matched soundtrack with the exact script. This is the preferred `source_video_fullmix` route when the source acting is useful. |
| “This song / effect / other voice must remain exactly the same” | Preserve approved sound using independent tracks or a verified local repair. If those assets are unavailable or voices overlap inseparably, return an asset/scope decision before changing protected sound. |
| “Add narration to a video without existing speech” | Add checked voice over the approved native or supplied background bed; specify where narration should start and end. |
| “Try Thai, Filipino, or another language” | Run an experimental language job and request review by a listener fluent in that language. It is not currently a production-qualified profile. |

For dialogue, supply the **exact intended text** with diacritics, character/speaker names, who is visible or offscreen, and any words/names that must not change. The original script takes precedence over ASR and mispronounced source audio. Also describe the acting and vibe you want, the music/ambience/SFX to keep, and whether a voice or sound asset is protected. If you know a maximum total provider-call budget, state it; the agent records one shared cap for the order. Measured source timing can be delegated to the agent, but it must verify the actual video before using it.

Example requests:

> `$seedance-vietnamese-audio` Create a 10-second Seedance market scene with two visible speakers. Exact lines: A: “Cho mình một bó rau xanh.” B: “Cậu đợi mình nhé!” Keep market ambience and footsteps continuous. Natural, lively Vietnamese. You may recreate the background soundtrack. Show me the original and final videos for review.

> `$seedance-vietnamese-audio` Repair the Vietnamese in this existing Seedance video. Use these exact lines [paste script]. The licensed song and the crowd voice from 00:04–00:06 must stay unchanged; I can supply separate music and crowd tracks. Keep the same visuals and give me a candidate to approve.

> `$seedance-vietnamese-audio` Keep this no-dialogue nature video and its rain/music as generated. Check that no unintended voice appears, then return the native version for review.

## Review and revision

The agent returns the original video, the candidate, and a report explaining what changed, which checks passed, and what still needs human listening. Review the exact words and Vietnamese tones, natural intonation, speaker identity, lip timing, sound continuity, and creative brief. Tell the agent the **specific audible/visible fault** (“the man's last phrase starts late”, “the woman's tone sounds heavy”, “music drops under a sentence”). It can spend a bounded second take or switch to a preservation route when the failure points there. A candidate is deliverable only after a hash-bound review marks every required check accepted.

For direct integration, the audio choice lives in [job JSON](job-format.md), while `--production`/`--development`, `--stop-after-video`, `--retry-stage`, `review`, and `recover` control execution. Follow the [CLI table](agent-runbook.md#select-the-route-then-the-cli-mode). There is no interactive menu or single `--mode` flag: these choices include preservation and dialogue constraints that need explicit job fields.
