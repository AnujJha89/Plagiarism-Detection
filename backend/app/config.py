import os
import sys
import secrets
import logging
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# Try to discover and add GTK3/Pango DLL directories on Windows before importing WeasyPrint
if sys.platform == "win32":
    gtk_paths = [
        r"C:\Program Files\GTK3-Runtime Win64\bin",
        r"C:\Program Files (x86)\GTK3-Runtime Win64\bin",
        r"C:\msys64\mingw64\bin",
        r"C:\msys64\ucrt64\bin",
        str(Path(__file__).resolve().parent.parent / "gtk" / "bin"),
    ]

    env_gtk_path = os.environ.get("GTK3_PATH")
    if env_gtk_path:
        gtk_paths.append(os.path.join(env_gtk_path, "bin"))
        gtk_paths.append(env_gtk_path)

    for path in gtk_paths:
        if os.path.isdir(path):
            if any(os.path.exists(os.path.join(path, name)) for name in ["libgobject-2.0-0.dll", "gobject-2.0-0.dll"]):
                try:
                    os.add_dll_directory(path)
                except AttributeError:
                    os.environ["PATH"] = path + os.pathsep + os.environ["PATH"]
                break

_EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)


class Settings(BaseSettings):
    # Environment & Production Controls
    ENV: str = "development"  # "development" | "production" | "test"
    DEBUG: bool = False
    ENABLE_DOCS: bool = True  # Automatically disabled when ENV == "production" and DEBUG is False

    # API Settings
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "Lemma Plagiarism Analysis Platform"

    # Security, Auth & Cookie Settings
    SECRET_KEY: str = ""
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    AUTH_REQUIRED: bool = True
    SECURE_COOKIES: bool | None = None
    FORCE_HTTPS: bool = False
    ALLOWED_ORIGINS: str = "http://localhost:8000,http://127.0.0.1:8000"
    ADMIN_BOOTSTRAP_EMAIL: str = "admin@lemma.local"
    ADMIN_BOOTSTRAP_PASSWORD: str = ""

    # Rate Limiting (requests per window)
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    RATE_LIMIT_DEFAULT_PER_MIN: int = 120
    RATE_LIMIT_AUTH_PER_MIN: int = 15
    RATE_LIMIT_AI_PER_MIN: int = 20
    RATE_LIMIT_UPLOAD_PER_MIN: int = 20

    # Spend Caps & Input Guards
    DAILY_SPEND_CAP_USD: float = 5.0
    MONTHLY_SPEND_CAP_USD: float = 50.0
    USER_DAILY_SPEND_CAP_USD: float = 1.0
    MAX_INPUT_CHARS: int = 20000
    MAX_REWRITE_CHARS: int = 5000

    # Path configuration
    BASE_DIR: Path = Path(__file__).resolve().parent.parent
    UPLOAD_DIR: Path = BASE_DIR / "uploads"

    # File limits
    MAX_FILE_SIZE_MB: int = 25
    MAX_DOCX_UNCOMPRESSED_MB: int = 100
    ALLOWED_EXTENSIONS: set[str] = {"pdf", "docx", "txt"}

    # NLP / AI Settings
    SPACY_MODEL: str = "en_core_web_sm"
    SENTENCE_TRANSFORMERS_MODEL: str = "all-MiniLM-L6-v2"
    MOCK_DATABASE_PATH: Path = BASE_DIR / "data" / "mock_references.json"
    LEXICAL_THRESHOLD: float = 0.70
    SEMANTIC_THRESHOLD: float = 0.65
    HYBRID_THRESHOLD: float = 0.60

    # Database Settings
    DATABASE_URL: str | None = None
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "lemma"
    POSTGRES_USER: str = ""
    POSTGRES_PASSWORD: str = ""

    # Elasticsearch Settings
    ELASTICSEARCH_URL: str = "http://localhost:9200"

    # Online Retrieval Settings
    ENABLE_ONLINE_RETRIEVAL: bool = False
    SEMANTIC_SCHOLAR_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    MAX_ONLINE_CANDIDATES_PER_QUERY: int = 30

    # Local SQLite & FAISS Index Paths
    SQLITE_DB_FILE: str = "lemma.db"
    SQLITE_DB_PATH: Path = BASE_DIR / "data" / "lemma.db"
    FAISS_INDEX_PATH: Path = BASE_DIR / "data" / "lemma_vectors.index"

    # Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_ALWAYS_EAGER: bool = True

    # Ollama settings
    OLLAMA_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "lemma-model"

    # Firebase settings (optional)
    FIREBASE_CREDENTIALS_PATH: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        env_prefix="LEMMA_",
    )

    def is_production(self) -> bool:
        return self.ENV.strip().lower() == "production"

    def get_signing_secret(self) -> str:
        if self.SECRET_KEY and len(self.SECRET_KEY) >= 32:
            return self.SECRET_KEY
        if self.is_production():
            raise RuntimeError(
                "LEMMA_SECRET_KEY must be set to a random string of at least 32 characters in production."
            )
        return self.SECRET_KEY or _EPHEMERAL_DEV_SECRET

    def should_use_secure_cookies(self) -> bool:
        if self.SECURE_COOKIES is not None:
            return self.SECURE_COOKIES
        return self.is_production() or self.FORCE_HTTPS

    def get_allowed_origins(self) -> list[str]:
        origins = [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]
        if self.is_production():
            origins = [o for o in origins if o != "*"]
        return origins or ["http://localhost:8000"]

    def get_masked_summary(self) -> dict:
        def _mask(val: str | None) -> str:
            if not val:
                return "unset"
            if len(val) <= 6:
                return "***"
            return f"{val[:2]}***{val[-2:]}"

        return {
            "env": self.ENV,
            "debug": self.DEBUG,
            "auth_required": self.AUTH_REQUIRED,
            "force_https": self.FORCE_HTTPS,
            "secure_cookies": self.should_use_secure_cookies(),
            "allowed_origins": self.get_allowed_origins(),
            "gemini_api_key": _mask(self.GEMINI_API_KEY),
            "semantic_scholar_api_key": _mask(self.SEMANTIC_SCHOLAR_API_KEY),
            "secret_key_configured": bool(self.SECRET_KEY and len(self.SECRET_KEY) >= 32),
            "daily_spend_cap_usd": self.DAILY_SPEND_CAP_USD,
            "monthly_spend_cap_usd": self.MONTHLY_SPEND_CAP_USD,
            "user_daily_spend_cap_usd": self.USER_DAILY_SPEND_CAP_USD,
        }

    def audit_production_settings(self) -> dict:
        origins = self.get_allowed_origins()
        checks = {
            "debug_disabled": not self.DEBUG,
            "secret_key_strong": bool(self.SECRET_KEY and len(self.SECRET_KEY) >= 32),
            "auth_enabled": bool(self.AUTH_REQUIRED),
            "cors_restricted": ("*" not in origins) and len(origins) > 0,
            "https_enforced": bool(self.FORCE_HTTPS),
            "secure_cookies_enabled": bool(self.should_use_secure_cookies()),
            "docs_disabled_in_prod": (not self.is_production()) or (not self.ENABLE_DOCS),
            "spend_caps_configured": self.DAILY_SPEND_CAP_USD > 0 and self.MONTHLY_SPEND_CAP_USD > 0,
            "api_keys_hidden": True,
        }
        return {
            "env": self.ENV,
            "ready_for_production": all(checks.values()),
            "checks": checks,
        }


settings = Settings()

# Validate startup environment
_logger = logging.getLogger("app.config")
if settings.is_production():
    if settings.DEBUG:
        raise RuntimeError("LEMMA_DEBUG must be False in production.")
    if not settings.SECRET_KEY or len(settings.SECRET_KEY) < 32:
        raise RuntimeError("LEMMA_SECRET_KEY (min 32 chars) must be configured in production.")
    if "*" in settings.ALLOWED_ORIGINS:
        raise RuntimeError("Wildcard CORS origins are forbidden in production.")
else:
    if not settings.SECRET_KEY:
        _logger.warning("LEMMA_SECRET_KEY not set — using ephemeral per-process dev secret.")

# Ensure uploads and data directories exist
try:
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
except Exception as e:
    import tempfile
    _logger.warning(f"Could not create UPLOAD_DIR at {settings.UPLOAD_DIR}: {e}. Falling back to temp dir.")
    settings.UPLOAD_DIR = Path(tempfile.gettempdir()) / "lemma_uploads"
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

try:
    settings.FAISS_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
except Exception as e:
    import tempfile
    _logger.warning(f"Could not create FAISS parent directory: {e}. Falling back to temp dir.")
    settings.FAISS_INDEX_PATH = Path(tempfile.gettempdir()) / "lemma_vectors.index"
