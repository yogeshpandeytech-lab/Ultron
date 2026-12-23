"""All settings in one place. Reads .env; every field has a dev default."""
import os
from pathlib import Path
from urllib.parse import quote_plus
from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RateLimitRule(BaseModel):
    """One endpoint's rate-limit budget. `user_limit` is enforced per resolved
    user id, `ip_limit` per client IP — independently, in the same window.
    A request is blocked when EITHER counter is exceeded.
    Set a limit to 0 to disable that scope (no cap)."""
    user_limit: int
    ip_limit: int
    window_seconds: int = 60


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    PROJECT_NAME: str = "Ultron Backend"
    # The ONE place for names shown to people. Change them in Settings > Environment > General
    # (ASSISTANT_NAME, OWNER_FULL_NAME); emails, message signatures, page titles all read brand_line.
    ASSISTANT_NAME: str = "ULTRON"
    APP_DIR: Path = Path(__file__).resolve().parent
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    # Print every SQL statement. Separate from DEBUG because it slows each query and floods the log.
    SQL_ECHO: bool = False
    CORS_ORIGINS: list[str] = [
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://192.168.43.199:1420",
    ]
    ALLOWED_HOSTS: list[str] = [
        "localhost:8000",
        "127.0.0.1:8000",
        "localhost",
        "127.0.0.1",
        "testserver",
    ]

    @field_validator("DEBUG", mode="before")
    @classmethod
    def normalize_debug_value(cls, value: object) -> object:
        """Accept common deployment labels as well as boolean environment values."""
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"release", "production", "prod"}:
                return False
            if normalized in {"development", "dev", "debug"}:
                return True
        return value

    # ---- Auth ----
    SECRET_KEY: str = "dev-only-change-me"  
    ACCESS_TOKEN_TTL_SECONDS: int = 60 * 60 * 8          # dashboard JWT: 8h
    REFRESH_TOKEN_TTL_SECONDS: int = 60 * 60 * 24 * 30   # rotating refresh JWT: 30d
    PASSWORD_RESET_TTL_SECONDS: int = 15 * 60
    PASSWORD_RESET_URL: str = "http://localhost:1420/reset-password"
    WIDGET_TOKEN_TTL_SECONDS: int = 60 * 60              # widget token: 1h

    # ---- Rate limits (per session) ----
    CHAT_RATE_LIMIT: int = 20                            # messages
    CHAT_RATE_WINDOW_SECONDS: int = 60

    # ---- Birthday & Contact Memory ----
    BIRTHDAY_NUDGES_ENABLED: bool = True

    # Persistence — memory (zero deps) | sql (Postgres/SQLite via DATABASE_URL)
    STORE_BACKEND: str

    # Chat session memory: memory | redis (prod)
    SESSION_BACKEND: str
    REDIS_URL: str
    REDIS_PASSWORD: str = ""
    QDRANT_API_KEY: str = ""
    OLLAMA_HOST: str = "http://127.0.0.1:11434"
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "llama3.2"
    OLLAMA_VISION_MODEL: str = "moondream"
    OLLAMA_TIMEOUT: float = 25.0
    OLLAMA_KEEP_ALIVE: str = "30m"
    OLLAMA_WARMUP: bool = True

    # dev default: SQLite (zero setup). Production: MS SQL Server via aioodbc, e.g.
    # mssql+aioodbc://sa:YourStrong!Passw0rd@localhost:1433/chatbot?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes
    #for sql 
    MSSQL_SERVER: str
    MSSQL_DATABASE: str
    MSSQL_USER: str
    MSSQL_PASSWORD: str
    MSSQL_DRIVER: str = "ODBC Driver 17 for SQL Server"

    @property
    def brand_line(self) -> str:
        """"ULTRON — Assistant of Yogesh Pandey": the name shown in emails and page titles."""
        assistant = (self.ASSISTANT_NAME or "ULTRON").strip()
        owner = (self.OWNER_FULL_NAME or "").strip()
        return f"{assistant} — Assistant of {owner}" if owner else assistant

    @property
    def MSSQL_DATABASE_URL(self) -> str:
        # SQL auth when credentials are provided, otherwise Windows auth
        # (required for LocalDB such as "(localdb)\\MSSQLLocalDB").
        if self.MSSQL_USER and self.MSSQL_PASSWORD:
            auth = f"UID={self.MSSQL_USER};PWD={self.MSSQL_PASSWORD};"
        else:
            auth = "Trusted_Connection=yes;"
        odbc_str = (
            f"DRIVER={{{self.MSSQL_DRIVER}}};"
            f"SERVER={self.MSSQL_SERVER};"
            f"DATABASE={self.MSSQL_DATABASE};"
            f"{auth}"
            f"Encrypt=no;TrustServerCertificate=yes;"
        )
        return f"mssql+aioodbc:///?odbc_connect={quote_plus(odbc_str)}"
    
    # Provider selection — the factories read these
    LLM_PROVIDER: str         
    EMBEDDING_PROVIDER: str
    VECTORDB_PROVIDER: str  
    RERANKER_PROVIDER: str = "none"    
    EMBEDDING_DENSE_DIM : int = 1024

    MIN_CHUNK_TOKENS : int = 200                  # ~150 words
    MAX_CHUNK_TOKENS : int = 720                  # ~500 words even in the worst case; also the edit-time cap
    SENTENCE_SEARCH_WINDOW_TOKENS : int = 115     # ~100 words
    MAX_TABLE_CHUNK_TOKENS : int = 980            # ~700 words even in the worst case; tables get more headroom

    OVERLAP_WORDS : int = 15                      # hard-cut fallback (no sentence boundary found)
    SENTENCE_BREAK_OVERLAP_WORDS : int = 8        # carried forward across a found sentence boundary

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    # Small models used for Hinglish->English translation (comma separated), tried before the main chain.
    TRANSLATION_GROQ_MODELS: str = "openai/gpt-oss-20b,qwen/qwen3.8-27b"
    GEMINI_API_KEY: str = ""
    # Name ULTRON gives when it messages someone for the owner ("ULTRON, <name> ka assistant"): services/on_behalf.py
    OWNER_FULL_NAME: str = "Yogesh Pandey"
    GEMINI_MODEL: str = "gemini-3-flash-preview"
    GEMINI_CACHE_TTL_SECONDS: int = 3600
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"

    #qdrant settings
    QDRANT_URL: str = ""
    QDRANT_PATH: str = "data/qdrant"
    QDRANT_COLLECTION_NAME: str = "RagCollection"
    QDRANT_VECTOR_SIZE: int = 1024
    EMBEDDING_DIM: int = 1024
    NEXUS_PLAN_TTL: int = 3600
    RETRIEVAL_TOP_K_LIMIT: int = 20                 #final retieval limit for top-k results
    PREFETCH_LIMIT: int = 80                        #limit for prefetching results by hybrid search
    SEARCH_MODE: str = "hybrid"                     # dense | hybrid(rrf)

    #Reranker settings
    RERANKER_TOP_K_LIMIT: int = 5                  #final reranking limit for top-k results
    TOP_K_MOST_MATCHED_CHUNK_LIMIT:int = 2          #selecting number of chunks for neighbour fetching

    #embedding provider settings
    EMBEDDING_PROVIDER: str = "bge_m3"       
    EMBEDDING_MODEL_NAME: str = "BAAI/bge-m3"
    EMBEDDING_BATCH_SIZE: int = 12
    EMBEDDING_MAX_LENGTH: int = 8192

    #redis settings
    MAX_CHAT_HISTORY_TURNS: int = 6
    CHAT_HISTORY_TTL: int = 28800                 # 8 hours
    LEAD_CAPTURED_TTL: int = 28800                # 8 hours
    MAX_RAW_TURNS: int = 10
    KEEP_RAW_TURNS: int = 6
    AGENT_FEATURE_ISACTIVE_CACHE_TTL_SECONDS: int =  18000  # 5 hours


    PROJECT_SLUG: str = "chatbot-backend"
    APP_VERSION: str = "1.0.0"

    #PDF upload settings
    MAX_PDF_SIZE_IN_MB: int = 5 #MB
    MAX_FRUSTRATION_COUNT_FOR_EMAIL_OR_AGENT_CONNECTION: int = 2

    #fallback model configurations for query preprocessing
    MODEL_FALLBACK_CHAIN: list[str] = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    GEMINI_FALLBACK_MODEL_NAME: str = "gemini-3-flash-preview"
    TRANSIENT_RETRY_WAIT_SECONDS: int = 2

    MAX_HISTORY_TURNS: int = 20
    RETRIEVAL_TOP_K: int = 6
    
    # ---- Multilingual pipeline ----
    
    TRANSLATION_MODEL:str=""
    MAX_TRANSLATION_TOKENS:int=100
    EMOTION_MODEL:str="j-hartmann/emotion-english-distilroberta-base"
    FASTTEXT_MODEL_PATH:str="./app/models/languagemodel/lid.176.bin"
    LANGUAGE_DETECTION_MIN_CONFIDENCE:float=0.5
    HINGLISH_MODEL:str=""
    MAX_TRANSLATION_TOKENS: int = 100
    HF_TOKEN: str = ""
    PROJECT_SLUG: str = "chatbot-backend"
    APP_VERSION: str = "1.0.0"
    
    # ---- Email provider settings ----
    EMAIL_PROVIDER: str = "smtp"          # dummy (dev) | smtp (prod)
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""                # Gmail: use an "App Password", not your real password
    SMTP_FROM_EMAIL: str = ""
    SMTP_USE_TLS: bool = True
    SALES_TEAM_EMAIL: str =""
    HUMAN_AGENT_EMAIL: str = ""

    GLOBAL_RATE_LIMIT: int = 100
    GLOBAL_RATE_WINDOW_SECONDS: int = 60
    AUTH_RATE_LIMIT: int = 5
    AUTH_RATE_WINDOW_SECONDS: int = 900

    # ---- Per-endpoint rate limiting ----
    RATE_LIMIT_ENABLED: bool = True

    # Applied to any endpoint without its own entry in RATE_LIMITS below.
    RATE_LIMIT_DEFAULT: RateLimitRule = RateLimitRule(user_limit=100, ip_limit=200, window_seconds=60)

    # Per-endpoint budgets. Keys are the logical route names passed to
    # rate_limit("...") in the routers. Override via a JSON env var of the
    # same name if you need per-environment tuning.
    RATE_LIMITS: dict[str, RateLimitRule] = {
        # public — user id comes from the request body / form
        "chat:message":      RateLimitRule(user_limit=20, ip_limit=60, window_seconds=60),
        "speech:transcribe": RateLimitRule(user_limit=10, ip_limit=30,  window_seconds=60),
        # public, no user id available -> effectively IP-only
        "auth":              RateLimitRule(user_limit=5,  ip_limit=20,  window_seconds=900),
        # authenticated — user id comes from the access token
        "chat:read":         RateLimitRule(user_limit=60, ip_limit=120, window_seconds=60),
        "documents":         RateLimitRule(user_limit=30, ip_limit=60,  window_seconds=60),
        "features":          RateLimitRule(user_limit=60, ip_limit=120, window_seconds=60),
        "client":            RateLimitRule(user_limit=60, ip_limit=120, window_seconds=60),
        "email":             RateLimitRule(user_limit=60, ip_limit=120, window_seconds=60),
        "user":              RateLimitRule(user_limit=60, ip_limit=120, window_seconds=60),
    }

    # ---- Reverse-proxy / real client IP ----
    # Set True only when the app is reached exclusively through a trusted
    # reverse proxy (e.g. nginx in front of the container). When False,
    # request.client.host (the raw socket peer) is always used.
    TRUST_PROXY_HEADERS: bool = False
    # How many trusted proxy hops append to X-Forwarded-For. With a single
    # nginx using `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`
    # this is 1 — the real client IP is then the 1st entry from the right.
    TRUSTED_PROXY_HOPS: int = 1
    # X-Forwarded-For is only honoured when the socket peer is inside one of
    # these networks (i.e. the connection genuinely came from our proxy).
    # Anything else — a client hitting the container directly — can't spoof it.
    TRUSTED_PROXY_CIDRS: list[str] = [
        "127.0.0.0/8", "::1/128",
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
    ]
    
    # Legacy .NET backend settings (defaults to disabled for personal Jarvis)
    DOTNET_API_BASE_URL: str = ""

    # Claude Code hand-off (claude.delegate). Claude only works inside these folders (";"-separated);
    # empty means the user's Desktop folder.
    OLLAMA_NUM_CTX: int = 16384

    CLAUDE_CLI_PATH: str = ""
    CLAUDE_ALLOWED_DIRS: str = ""
    CLAUDE_MAX_TURNS: int = 15
    # Most steps one ReAct task may take (opening apps, typing, searching, sending...).
    # Steps one task may take. Messaging 3-4 people takes ~6 steps each; 14 ran out mid-way (22 Dec).
    REACT_MAX_STEPS: int = 30
    # When a task gets stuck, search the web for how-to steps (sends the task text, minus emails/phones, to the search provider).
    REACT_WEB_HELP: bool = True
    CLAUDE_TIMEOUT_SECONDS: int = 900
    CLAUDE_MODEL: str = ""
    DOTNET_API_KEY: str = ""
    DOTNET_API_TIMEOUT_SECONDS: float = 20.0


    # Deepgram, ElevenLabs, Qwen3-ASR & Gemini speech-to-text / text-to-speech
    DEEPGRAM_API_KEY: str = ""
    DEEPGRAM_MODEL: str = "nova-3"
    DEEPGRAM_TTS_MODEL: str = "aura-2-thalia-en"
    DEEPGRAM_TIMEOUT_SECONDS: float = 30.0
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_STT_MODEL: str = "scribe_v1"
    ELEVENLABS_TTS_MODEL: str = "eleven_multilingual_v2"
    ELEVENLABS_VOICE_ID: str = "pNInz6obpgDQGcFmaJgB"  # "Adam", male
    DASHSCOPE_API_KEY: str = ""
    QWEN_ASR_BASE_URL: str = ""
    QWEN_ASR_MODEL: str = "Qwen/Qwen3-ASR-1.7B"
    QWEN_TTS_BASE_URL: str = ""
    QWEN_TTS_MODEL: str = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    FISH_AUDIO_API_KEY: str = ""
    FISH_SPEECH_BASE_URL: str = ""
    PARAKEET_BASE_URL: str = ""
    GEMINI_TTS_MODEL: str = "gemini-2.5-flash-preview-tts"
    GEMINI_TTS_VOICE: str = "Charon"  # male
    FREE_LLM_MODELS_BASE_URL: str = "http://127.0.0.1:31415/v1"
    FREE_LLM_MODELS_API_KEY: str = ""
    FREE_LLM_MODELS_MODEL: str = "auto"
    VOICE_STT_MODEL: str = "small"
    VOICE_STT_DEVICE: str = "cpu"
    VOICE_STT_COMPUTE_TYPE: str = "int8"
    VOICE_TTS_ENGLISH_VOICE: str = "am_michael"  # male voice (owner's choice)
    VOICE_TTS_HINDI_VOICE: str = "hm_omega"
    MAX_AUDIO_SIZE_IN_MB: int = 25 
    CHAT_MESSAGE_LIMIT :int = 50
    CHAT_MESSAGE_WINDOW_SECONDS:int = 60

    #links
    PUBLIC_BASE_URL: str = "https://aiapi.techfeatures.ai/api/v1"
   

    #jwt auth
    SECRET_KEY: str
    JWTISSUER: str
    AUDIENCE: str
    EXPIRATION_IN_MINUTES: int


    # ============================================================
    # NEXUS SYSTEM CONTROL
    # ============================================================

    NEXUS_COMMAND_TTL: int = 300
    NEXUS_CONFIRMATION_TTL: int = 60
    NEXUS_MAX_ACTIONS_PER_TASK: int = 10
    NEXUS_RESULT_TTL: int = 300
    NEXUS_CLIENT_STATUS_TTL: int = 30

    # Multi-device & Remote Control Security
    ALLOW_LAN_BIND: bool = False
    REMOTE_SCREEN_MAX_FPS: int = 15
    REMOTE_SCREEN_MAX_FRAME_BYTES: int = 2 * 1024 * 1024  # 2MB
    REMOTE_MSG_RATE_LIMIT: int = 30  # max 30 remote messages per minute per connection
    DEVICE_AUTH_TIMEOUT_SECONDS: float = 5.0


settings = Settings()
 
