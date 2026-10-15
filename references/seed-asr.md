# Seed ASR 2.0

The primary speech-content checker uses BytePlus Seed ASR 2.0 Standard HTTP. Audio 1.5 still generates or repairs speech and can supply stems; ASR recognizes existing speech and returns text/timing. It does not improve the generated voice by itself.

## Configuration

```dotenv
ASR_PROVIDER=byteplus
ASR_API_KEY=<Seed Speech key>
ASR_BASE_URL=https://voice.ap-southeast-1.bytepluses.com
ASR_RESOURCE_ID=volc.seedasr.auc
ASR_LANGUAGE=vi-VN
ASR_POLL_SECONDS=2
ASR_TASK_TIMEOUT_SECONDS=180
ASR_HTTP_TIMEOUT_SECONDS=30
```

The supplied key stays in `.env`. The adapter sends `X-Api-Key`, `X-Api-Resource-Id` and a stored client UUID in `X-Api-Request-Id`. The path/model name `bigmodel` is shared by the service; this configuration selects Seed ASR 2.0 through resource `volc.seedasr.auc`. An omitted `ASR_PROVIDER` selects BytePlus when `ASR_API_KEY` is filled, otherwise legacy Lite.

Optional Lite uses `LITE_API_KEY`, `LITE_BASE_URL`, `LITE_MODEL`; an empty Lite key/base reuses Seedance's ModelArk settings. `ASR_API_KEY` is never used for Lite. Historical `ASR_MODEL` is only a legacy Lite model alias, not the Speech service's version selector. There is no automatic paid Lite fallback.

## Audio input and execution

For source analysis, FFmpeg extracts the audio stream; separation is useful only when a speaker needs isolation. For generated dialogue QA, use the already available isolated Audio 1.5 WAV before background mixing. Seed ASR Standard requires a fetchable audio URL.

Configure the existing upload interface:

```dotenv
MEDIA_UPLOAD_COMMAND_JSON=["python3","/absolute/path/uploader.py","{path}"]
```

The command runs without a shell, uploads the requested file to the configured bucket and prints one HTTP(S) URL. Do not print storage credentials or other text to stdout. A signed URL must remain valid through processing. The adapter downloads the hosted file and compares its SHA-256 with the local input before task submission; it does not silently analyze another version or a transcoded file. Storage configuration is separate from `ASR_API_KEY`.

Recognize a local file with the uploader:

```bash
python3 scripts/seedance_vi.py asr \
  --audio /path/to/isolated-speech.wav \
  --run-dir runs/asr-check
```

Alternatively pass `--audio-url` containing those exact bytes. Signed URLs belong in private state, not public reports or logs. Output is `asr-result.json`. This command does not generate video or audio. Run the same command/directory again to reuse completed results or query the stored task ID.

## Recognition and retries

The adapter submits `/api/v3/auc/bigmodel/submit` once and queries `/api/v3/auc/bigmodel/query`. Status comes from `X-Api-Status-Code`; a successful submit may have an empty JSON body. Query uses POST but is a read-only lookup. The shared budget reserves each recognition submission; query POSTs are reported separately. Neither counter establishes account billing.

An uncertain submit or query timeout retains the request UUID. Resume the same run; do not submit a duplicate or reset the budget. Known rejected submissions require an explicit retry. Successful recognition is cached by audio hash and recognition settings.

`enable_itn`, `enable_ddc` and punctuation are disabled for the literal check; `show_utterances` is enabled. The expected script and hotwords are not sent. Compare the returned text with the authoritative script locally. By default BytePlus transcript disagreement retains the audio and stops with `needs_text_review`, without generating a new voice. `text_mismatch_policy=retry` opts into the existing bounded regeneration behavior; use it only when that policy is intended. A transcript match cannot overrule an audible pronunciation error.

## Timing and measured limits

Response milliseconds are normalized to seconds relative to the submitted audio. The parser checks finite, ordered times, clip/utterance bounds and coverage; malformed alignment retains the transcript with `alignment_usable=false`. Blank separator entries with `-1` timestamps are ignored. Structurally valid word times support diagnosis, not certified phoneme cuts, visual lip alignment or automatic production retiming.

Observed word confidence values in early live samples were zero, so the runner retains provider confidence as data rather than treating it as a calibrated acceptance threshold. Independent listening is still needed to assess transcript accuracy and pronunciation.

The full synthesis job schema still accepts Vietnamese target speech; changing `ASR_LANGUAGE` alone does not add multilingual synthesis support.

Contracts: [submit task](https://docs.byteplus.com/en/docs/byteplusvoice/asraudiofilesubmittask), [query result](https://docs.byteplus.com/en/docs/byteplusvoice/asraudiofilequeryresult), [audio-file recognition](https://docs.byteplus.com/en/docs/byteplusvoice/asraudiofile).
