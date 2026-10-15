"""Configuration without sourcing shell code or printing credentials."""
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path


class UserError(Exception):
    """Actionable error safe to display to the operator."""


def load_env(path: Path) -> dict[str, str]:
    values = {}
    if path.exists():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise UserError(f"Invalid env assignment at line {number}.")
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if not key.isidentifier():
                raise UserError(f"Invalid env variable at line {number}.")
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key] = value
    values.update(os.environ)
    return values


@dataclass(frozen=True)
class Config:
    seedance_key: str = ""
    seedance_base: str = "https://ark.ap-southeast.bytepluses.com/api/v3"
    seedance_model: str = "dreamina-seedance-2-5-260628"
    audio_key: str = ""
    audio_base: str = "https://ark.ap-southeast.bytepluses.com/api/v3"
    audio_model: str = ""
    audio_video_role: str = "reference_video"
    asr_provider: str = "lite"
    asr_key: str = ""
    asr_base: str = "https://voice.ap-southeast-1.bytepluses.com"
    asr_resource: str = "volc.seedasr.auc"
    asr_language: str = "vi-VN"
    asr_poll_interval: float = 2
    asr_task_timeout: float = 180
    asr_http_timeout: float = 30
    analysis_key: str = ""
    analysis_base: str = "https://ark.ap-southeast.bytepluses.com/api/v3"
    # Compatibility name for historical Lite experiment scripts, never the
    # Seed Speech resource/model. Analysis credentials are separate below.
    asr_model: str = "seed-2-0-lite-260428"
    timeout: float = 600
    poll_interval: float = 10
    task_timeout: float = 1800
    max_stretch: float = 1.08
    development_attempts: int = 8
    upload_command: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, path: Path):
        v = load_env(path)
        try:
            argv = json.loads(v.get("MEDIA_UPLOAD_COMMAND_JSON") or "[]")
            provider=v.get("ASR_PROVIDER") or ("byteplus" if v.get("ASR_API_KEY") else "lite")
            config = cls(
                seedance_key=v.get("SEEDANCE_API_KEY", ""),
                seedance_base=v.get("SEEDANCE_BASE_URL", cls.seedance_base).rstrip("/"),
                seedance_model=v.get("SEEDANCE_MODEL", cls.seedance_model),
                audio_key=v.get("SEED_AUDIO_API_KEY", ""),
                audio_base=v.get("SEED_AUDIO_BASE_URL", cls.audio_base).rstrip("/"),
                audio_model=v.get("SEED_AUDIO_MODEL", cls.audio_model),
                audio_video_role=v.get("SEED_AUDIO_VIDEO_ROLE", cls.audio_video_role),
                asr_provider=provider,
                asr_key=v.get("ASR_API_KEY", ""),
                asr_base=(v.get("ASR_BASE_URL") or cls.asr_base).rstrip("/"),
                asr_resource=v.get("ASR_RESOURCE_ID") or cls.asr_resource,
                asr_language=v.get("ASR_LANGUAGE") or cls.asr_language,
                asr_poll_interval=float(v.get("ASR_POLL_SECONDS") or "2"),
                asr_task_timeout=float(v.get("ASR_TASK_TIMEOUT_SECONDS") or "180"),
                asr_http_timeout=float(v.get("ASR_HTTP_TIMEOUT_SECONDS") or "30"),
                analysis_key=v.get("LITE_API_KEY") or v.get("SEEDANCE_API_KEY", ""),
                analysis_base=(v.get("LITE_BASE_URL") or v.get("SEEDANCE_BASE_URL") or cls.analysis_base).rstrip("/"),
                asr_model=v.get("LITE_MODEL") or (v.get("ASR_MODEL") if v.get("ASR_MODEL")!="bigmodel" else None) or cls.asr_model,
                timeout=float(v.get("API_TIMEOUT_SECONDS", "600")),
                poll_interval=float(v.get("SEEDANCE_POLL_SECONDS", "10")),
                task_timeout=float(v.get("SEEDANCE_TASK_TIMEOUT_SECONDS", "1800")),
                max_stretch=float(v.get("MAX_TIME_STRETCH_RATIO", "1.08")),
                development_attempts=int(v.get("DEVELOPMENT_MAX_ATTEMPTS", "8")),
                upload_command=tuple(argv),
            )
        except (ValueError, TypeError) as exc:
            raise UserError("Invalid numeric setting or MEDIA_UPLOAD_COMMAND_JSON.") from exc
        if not isinstance(argv, list) or any(not isinstance(x, str) for x in argv):
            raise UserError("MEDIA_UPLOAD_COMMAND_JSON must be a JSON array of strings.")
        if config.upload_command and not any("{path}" in x for x in config.upload_command):
            raise UserError("Upload command must include a {path} argument.")
        if config.audio_video_role not in ("", "reference_video"):
            raise UserError("SEED_AUDIO_VIDEO_ROLE must be empty or reference_video.")
        if config.asr_provider not in ("byteplus","lite"):
            raise UserError("ASR_PROVIDER must be byteplus or lite.")
        nums = (config.timeout, config.poll_interval, config.task_timeout, config.max_stretch,
                config.asr_poll_interval,config.asr_task_timeout,config.asr_http_timeout)
        if any(not math.isfinite(x) or x <= 0 for x in nums) or config.max_stretch < 1:
            raise UserError("Timeouts must be positive and stretch ratio must be >= 1.")
        if config.development_attempts < 2:
            raise UserError("DEVELOPMENT_MAX_ATTEMPTS must be >= 2.")
        return config

    def require(self, provider: str):
        if provider=="asr":
            if self.asr_provider=="lite":return self.require("analysis")
            if not self.asr_key:raise UserError("Fill ASR_API_KEY with the Seed Speech key before submitting ASR.")
            return
        key = (self.analysis_key or self.seedance_key) if provider == "analysis" else self.seedance_key if provider == "seedance" else self.audio_key
        if not key:
            name = "LITE_API_KEY (or SEEDANCE_API_KEY)" if provider == "analysis" else "SEEDANCE_API_KEY" if provider == "seedance" else "SEED_AUDIO_API_KEY"
            raise UserError(f"Fill {name} in .env before calling this provider.")
