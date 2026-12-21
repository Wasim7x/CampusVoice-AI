"""Application configuration.

All settings come from environment variables or the project-root `.env` file, never from
hard-coded values in the code. `pydantic-settings` validates them at startup, so a typo such as
LLM_PROVIDER=grok fails immediately with a clear error instead of breaking later at runtime.

API keys are stored as `SecretStr`, which prints as '**********' in logs and tracebacks. The real
value is only read where it is needed, via `.get_secret_value()`.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> parents: [0]=core, [1]=app, [2]=backend, [3]=project root
PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = PROJECT_ROOT / "frontend"
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DATABASE_URL = f"sqlite:///{(DATA_DIR / 'campusconnect.db').as_posix()}"

LLMProvider = Literal["mock", "groq", "gemini"]
STTProvider = Literal["browser", "groq_whisper"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `GROQ_API_KEY=` (blank) is treated as "not set"
        extra="ignore",         # unrelated variables in .env do not crash the app
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # LLM: provider and model are configuration, never hard-coded in the agent.
    llm_provider: LLMProvider = "mock"
    llm_model: str = ""
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    llm_base_url: str = ""  # optional override; blank = the provider's standard endpoint
    llm_temperature: float = Field(default=0.2, ge=0.0, le=1.0)  # low = factual and consistent
    llm_max_tokens: int = Field(default=1024, ge=64, le=4096)
    llm_timeout_seconds: float = Field(default=20.0, gt=0, le=120)

    # Speech-to-text. "browser" = the browser's own Web Speech API (no key, Chrome/Edge).
    # "groq_whisper" = audio is sent to this server, which transcribes it with Groq Whisper.
    stt_provider: STTProvider = "browser"
    stt_model: str = "whisper-large-v3"
    stt_base_url: str = ""  # optional override; blank = Groq's standard endpoint
    stt_timeout_seconds: float = Field(default=30.0, gt=0, le=120)

    # Database. Absolute default path, so the app finds the same file from any working directory.
    database_url: str = DEFAULT_DATABASE_URL

    # Knowledge base (Stage 4): validated JSON files, reloaded automatically when edited.
    placement_data_file: Path = DATA_DIR / "placement_records.json"
    faq_data_file: Path = DATA_DIR / "faqs.json"

    # Optional comma-separated list, e.g. "college.edu,student.college.edu".
    # Empty means any valid email domain is accepted.
    allowed_email_domains: str = ""

    # Gmail notifications (pass 6, Stage 3). All optional: without them a ticket is still created,
    # and each email is recorded as "not_configured". The OAuth client comes from Google Cloud
    # (README: "Gmail notifications"); the refresh token is normally saved by the app when Gmail is
    # connected (GET /api/config/gmail/connect), so GMAIL_REFRESH_TOKEN is only needed without that.
    gmail_client_id: str = ""
    gmail_client_secret: SecretStr | None = None
    gmail_refresh_token: SecretStr | None = None
    admin_email: str = ""  # the administrator who is told about every new ticket
    gmail_redirect_uri: str = "http://localhost:8000/api/config/gmail/callback"  # as registered at Google
    gmail_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # Settings saved through the app (the Gmail connection now; the Configure form in Stage 4).
    # They take priority over .env, which is never written. Git-ignored (instance/).
    saved_config_file: Path = PROJECT_ROOT / "instance" / "campusconnect.json"

    @property
    def allowed_email_domain_list(self) -> list[str]:
        return [d.strip().lower().lstrip("@") for d in self.allowed_email_domains.split(",") if d.strip()]

    def api_key_for(self, provider: str) -> SecretStr | None:
        return {"groq": self.groq_api_key, "gemini": self.gemini_api_key}.get(provider)

    @property
    def llm_ready(self) -> bool:
        """True when the selected LLM provider has everything it needs to run."""
        if self.llm_provider == "mock":
            return True
        return self.api_key_for(self.llm_provider) is not None and bool(self.llm_model.strip())

    @property
    def stt_ready(self) -> bool:
        """Browser STT needs nothing from the server; Whisper needs the Groq key and a model."""
        if self.stt_provider == "browser":
            return True
        return self.groq_api_key is not None and bool(self.stt_model.strip())

    def config_warnings(self) -> list[str]:
        """Human-readable setup problems. Names variables only; never includes values."""
        warnings: list[str] = []
        if self.llm_provider != "mock":
            key_name = f"{self.llm_provider.upper()}_API_KEY"
            if self.api_key_for(self.llm_provider) is None:
                warnings.append(f"LLM_PROVIDER is '{self.llm_provider}' but {key_name} is not set.")
            if not self.llm_model.strip():
                warnings.append("LLM_MODEL is not set.")
        if self.stt_provider == "groq_whisper" and self.groq_api_key is None:
            warnings.append("STT_PROVIDER is 'groq_whisper' but GROQ_API_KEY is not set.")
        if self.stt_provider == "groq_whisper" and not self.stt_model.strip():
            warnings.append("STT_PROVIDER is 'groq_whisper' but STT_MODEL is empty.")
        return warnings


@lru_cache
def get_settings() -> Settings:
    """Settings are read once per process and reused."""
    return Settings()
