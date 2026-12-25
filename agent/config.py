"""Settings, from the environment or .env. Nothing here needs a paid key."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Any OpenAI-compatible endpoint with tool calling. Default: mlx_lm.server on a Mac.
    llm_base_url: str = "http://127.0.0.1:8100/v1"
    llm_model: str = "mlx-community/Qwen2.5-7B-Instruct-4bit"
    llm_api_key: str = "not-needed"
    llm_timeout_s: float = 120.0

    agent_host: str = "127.0.0.1"
    agent_port: int = 18110
    database_url: str = "postgresql://replay:replay@127.0.0.1:18132/replay"

    # Speech services. "say" is macOS text-to-speech (real audio, real time to first byte);
    # "synthetic" is a stand-in voice for Linux CI. STT is an oracle: see agent/services.py.
    tts: str = "auto"               # auto | say | synthetic
    synthetic_tts_ttfb_ms: int = 180
    oracle_stt_ms: int = 220        # speech end -> final transcript, simulated

    # Turn-taking
    vad_stop_secs: float = 0.2
    smart_turn_stop_secs: float = 1.5   # Pipecat's default is 3.0
    user_idle_timeout_s: float = 5.0
    dtmf_timeout_s: float = 12.0

    creditor: str = "Wattlebird Finance"
    agent_name: str = "Sam"
    callback_number: str = "1800 555 014"


@lru_cache
def get_settings() -> Settings:
    return Settings()
