from pydantic_settings import BaseSettings
from pydantic import Field, model_validator
from typing import List, Optional
from functools import lru_cache
import logging
import os
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# The old built-in SECRET_KEY default. It is public (checked into source history),
# so it must never be used to sign tokens in a real environment.
_INSECURE_SECRET_DEFAULT = "fitnez-qr-shared-secret-2026-9xK7pL2vQm8Rt4Yn3Hz1Ab6Wu5Cs9Df"
# Used only to let local/dev/test boot without provisioning a secret. Never prod.
_DEV_SECRET_FALLBACK = "dev-insecure-secret-change-me"
# Environments allowed to run without a real, provisioned SECRET_KEY.
_DEV_ENVIRONMENTS = {"development", "dev", "local", "test", "testing"}

load_dotenv(".env")


def configure_gcp_credentials() -> None:
    """Point Google client libraries at the service account key from .env."""
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if creds_path:
        resolved = os.path.abspath(creds_path)
        if os.path.isfile(resolved):
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = resolved


configure_gcp_credentials()


class Settings(BaseSettings):
    PROJECT_NAME: str = "Fitnez Studios"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1/client"
    
    # Database
    DB_HOST: str = Field(..., env="DB_HOST")
    DB_PORT: int = Field(..., env="DB_PORT")
    DB_USER: str = Field(..., env="DB_USER")
    DB_PASSWORD: str = Field(..., env="DB_PASSWORD")
    DB_NAME: str = Field(..., env="DB_NAME")
    DATABASE_URL: Optional[str] = Field(default=None, env="DATABASE_URL")
    
    @property
    def database_url(self) -> str:
        """
        Construct DATABASE_URL from individual components if not provided.
        """
        if self.DATABASE_URL:
            return self.DATABASE_URL
        return f"postgresql://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    # QueuePool per engine (master, and one engine per tenant), per worker process.
    # A request holds its tenant connection until the handler finishes, so a request
    # needs a connection for ~20 ms of DB time: 10 + 20 serve hundreds of requests/s.
    # Keep workers x (POOL_SIZE + MAX_OVERFLOW) x services under Postgres max_connections
    # (or PgBouncer). POOL_TIMEOUT is short so a saturated DB answers 503 quickly
    # instead of queueing requests for minutes.
    POSTGRES_POOL_SIZE: int = Field(default=10, env="POSTGRES_POOL_SIZE")
    POSTGRES_MAX_OVERFLOW: int = Field(default=20, env="POSTGRES_MAX_OVERFLOW")
    POSTGRES_POOL_TIMEOUT: int = Field(default=5, env="POSTGRES_POOL_TIMEOUT")
    # Threads that run sync routes / dependencies (Starlette's default is 40). Matching it
    # to the pool keeps threads from queueing on connections.
    THREADPOOL_SIZE: int = Field(default=30, env="THREADPOOL_SIZE")
    POSTGRES_POOL_RECYCLE: int = Field(default=1_800, env="POSTGRES_POOL_RECYCLE")

    # Security
    # No built-in default: the signing secret must be provisioned via the
    # SECRET_KEY env var / Secret Manager. _enforce_secret_key() (below) fails
    # closed in any non-development environment when it is missing or insecure.
    SECRET_KEY: str = Field(default="", env="SECRET_KEY")
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")
    # Dedicated secret for class check-in QR tokens, kept separate from the
    # user-session SECRET_KEY so the main backend (which validates these QR
    # tokens) never needs to hold the user-session signing secret. Defaults to
    # SECRET_KEY (unchanged behaviour) until a dedicated value is provisioned;
    # _enforce_secret_key() fills that fallback in.
    QR_SIGNING_SECRET: str = Field(default="", env="QR_SIGNING_SECRET")
    # Access JWT lifetime (login / Bearer). Override via ACCESS_TOKEN_EXPIRE_MINUTES in .env
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(
        default=1440,
        ge=1,
        description="Access token expiry in minutes (default 24h). Use lower values in production if you prefer short-lived tokens + refresh.",
    )
    # Refresh JWT lifetime
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(
        default=30,
        ge=1,
        description="Refresh token expiry in days",
    )
    
    # CORS extras for local/dev. Production tenant sites are allowed from
    # master DB `organizations.domain` (see DynamicCORSMiddleware).
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "https://www.fitnezstudios.com",
    ]
    # Booking hub sites. Local uses host:port so :3001 is distinct from other apps.
    TENANT_HUB_HOSTNAMES: List[str] = [
        "localhost:3001",
        "127.0.0.1:3001",
        "www.fitnezstudios.com",
    ]
    
    # Email
    SMTP_HOST: str = Field(default="smtpout.secureserver.net", env="SMTP_HOST")
    SMTP_PORT: int = Field(default=587, env="SMTP_PORT")
    SMTP_USER: str = Field(default="harendra@craftandcode.in", env="SMTP_USER")
    SMTP_PASSWORD: str = Field(default="Harendra@123", env="SMTP_PASSWORD")
    SMTP_FROM_EMAIL: str = Field(default="harendra@craftandcode.in", env="SMTP_FROM_EMAIL")
    SMTP_FROM_NAME: str = Field(default="Fitnez Studios", env="SMTP_FROM_NAME")
    SMTP_USE_TLS: bool = Field(default=True, env="SMTP_USE_TLS")
    
    # After Stripe (etc.) hits /payment/success on this server, user is redirected here.
    # Web: prefer the Origin that started checkout, then tenant Organization.domain
    # (FQDN, or slug + this base domain), else this origin + /payment-success|/payment-failed.
    # App: deep links below.
    PAYMENT_WEB_ORIGIN: str = Field(
        default="https://app.fitnezstudios.com",
        env="PAYMENT_WEB_ORIGIN",
    )
    # When organizations.domain is a slug (e.g. "powergym"), redirect to
    # https://{slug}.{PAYMENT_TENANT_BASE_DOMAIN} instead of https://powergym.
    PAYMENT_TENANT_BASE_DOMAIN: str = Field(
        default="fitnezstudios.com",
        env="PAYMENT_TENANT_BASE_DOMAIN",
    )
    PAYMENT_SUCCESS_DEEP_LINK: str = Field(
        default="fitnezstudios://payment/success",
        env="PAYMENT_SUCCESS_DEEP_LINK",
    )
    PAYMENT_CANCEL_DEEP_LINK: str = Field(
        default="fitnezstudios://payment/cancel",
        env="PAYMENT_CANCEL_DEEP_LINK",
    )

    # Environment
    # Prefer `MODE` if present (used by some modules), otherwise fall back to ENVIRONMENT.
    MODE: str = Field(default=os.getenv("MODE", os.getenv("ENVIRONMENT", "development")), env="MODE")
    ENVIRONMENT: str = Field(default=os.getenv("ENVIRONMENT", "development"), env="ENVIRONMENT")
    GCP_PROJECT_ID: str = Field(default=os.getenv("GCP_PROJECT_ID", ""), env="GCP_PROJECT_ID")
    GOOGLE_APPLICATION_CREDENTIALS: Optional[str] = Field(
        default=None, env="GOOGLE_APPLICATION_CREDENTIALS"
    )
    # Set false locally when GCP_PROJECT_ID is set but ADC lacks Secret Manager access.
    USE_GCP_SECRET_MANAGER: bool = Field(default=True, env="USE_GCP_SECRET_MANAGER")
    JWT_SIGNING_SECRET_ID: str = Field(
        default="bookify-dev-auth-secret", env="JWT_SIGNING_SECRET_ID"
    )

    # Pub/Sub — one topic for all domain events; consumer fans out internally.
    # Default matches the main backend / activities consumer topic.
    PUBSUB_TOPIC_ID: str = Field(default="fitnezstudios-activities", env="PUBSUB_TOPIC_ID")
    PUBSUB_EMULATOR_HOST: Optional[str] = Field(default=None, env="PUBSUB_EMULATOR_HOST")
    PUBSUB_ENABLE_MESSAGE_ORDERING: bool = Field(
        default=False, env="PUBSUB_ENABLE_MESSAGE_ORDERING"
    )
    # Force console publisher even when GCP_PROJECT_ID is set (local dev / tests).
    PUBLISHER_CONSOLE: bool = Field(default=False, env="PUBLISHER_CONSOLE")

    # Redis configuration
    REDIS_ENABLED: bool = os.getenv("REDIS_ENABLED", "true").lower() in ("true", "1", "yes")
    # Full connection URL (preferred). Use the rediss:// scheme for TLS providers
    # such as Upstash, e.g. rediss://default:<password>@<host>:6379
    REDIS_URL: str | None = os.getenv("REDIS_URL") or None
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_PASSWORD: str | None = os.getenv("REDIS_PASSWORD") or None
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))
    REDIS_SSL: bool = os.getenv("REDIS_SSL", "false").lower() in ("true", "1", "yes")
    # GCP: secret id template for Redis credentials (JSON: host, port, password, db, ssl)
    REDIS_SECRET_TEMPLATE: str | None = os.getenv("REDIS_SECRET_TEMPLATE") or None
    # TTL for cached org/domain/config keys (seconds). Default: 7 days.
    REDIS_ORG_CACHE_TTL_SECONDS: int = int(os.getenv("REDIS_ORG_CACHE_TTL_SECONDS", "604800"))
    # Spread expiries by +/- this fraction so keys written together do not all
    # expire in the same second and stampede the database.
    REDIS_TTL_JITTER: float = float(os.getenv("REDIS_TTL_JITTER", "0.1"))

    # Connection behaviour. Keep timeouts short: a request should fail over to
    # the database quickly rather than hang on an unreachable cache.
    REDIS_CONNECT_TIMEOUT: float = float(os.getenv("REDIS_CONNECT_TIMEOUT", "1.5"))
    REDIS_SOCKET_TIMEOUT: float = float(os.getenv("REDIS_SOCKET_TIMEOUT", "1.5"))
    # Managed providers drop idle connections; ping this often to catch it
    # before a request does.
    REDIS_HEALTH_CHECK_INTERVAL: int = int(os.getenv("REDIS_HEALTH_CHECK_INTERVAL", "30"))
    # One connection can be borrowed per in-flight request during a burst.
    REDIS_MAX_CONNECTIONS: int = int(os.getenv("REDIS_MAX_CONNECTIONS", "1000"))
    REDIS_RETRIES: int = int(os.getenv("REDIS_RETRIES", "1"))

    # Circuit breaker: after this many consecutive failures, skip Redis
    # entirely for the cooldown period instead of timing out on every request.
    REDIS_BREAKER_THRESHOLD: int = int(os.getenv("REDIS_BREAKER_THRESHOLD", "5"))
    REDIS_BREAKER_COOLDOWN: float = float(os.getenv("REDIS_BREAKER_COOLDOWN", "30"))

    # Optional prefix for every key. Bump it (e.g. "v2") to invalidate the whole
    # cache atomically when a cached payload shape changes.
    REDIS_KEY_PREFIX: str = os.getenv("REDIS_KEY_PREFIX", "")

    # Public base for stored media paths (website logos), e.g. in emails. Same bucket the
    # member website loads them from (users_web_app NEXT_PUBLIC_IMAGE_URL).
    MEDIA_PUBLIC_BASE_URL: str = os.getenv(
        "MEDIA_PUBLIC_BASE_URL", "https://storage.googleapis.com/fintezstudios_internal"
    )

    # Off unless set: on, error responses carry exception text and debug context.
    DEBUG: bool = os.getenv("DEBUG", "False").lower() == "true"

    # DEV ONLY: echo the OTP code in auth responses (login / register /
    # resend-otp / forgot-password) and in logs. Never enable in production:
    # anyone could register or reset a password for an email they don't own.
    # Read from the EXPOSE_OTP_IN_RESPONSE env var; defaults to False.
    EXPOSE_OTP_IN_RESPONSE: bool = False

    # Brute-force guard: wrong OTP guesses allowed per issued code before it is
    # discarded (the user must request a new one). Caps a single code to this
    # many tries against the 1,000,000 space. Pair with endpoint/IP rate limits
    # on OTP issuance (login / resend / forgot-password).
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))

    @property
    def publisher_is_console(self) -> bool:
        if self.PUBLISHER_CONSOLE:
            return True
        return not self.GCP_PROJECT_ID
    
    @model_validator(mode="after")
    def _enforce_secret_key(self) -> "Settings":
        """Fail closed on the JWT signing secret outside development.

        In production/staging the public built-in default (or an empty value) is
        refused at startup, so the service cannot silently sign tokens with a
        secret an attacker already knows. Development may boot with a clearly
        insecure fallback, with a loud warning.
        """
        environment = (self.ENVIRONMENT or "").strip().lower()
        is_development = environment in _DEV_ENVIRONMENTS
        key = (self.SECRET_KEY or "").strip()

        if not is_development:
            if not key:
                raise ValueError(
                    "SECRET_KEY is not set. It must be provisioned to a strong, "
                    f"secret value in '{environment or 'production'}' "
                    "(env var / Secret Manager). Refusing to start."
                )
            if key == _INSECURE_SECRET_DEFAULT:
                raise ValueError(
                    "SECRET_KEY is set to the public built-in default, which is "
                    "not secret. Provision a unique secret value. Refusing to start."
                )
        elif not key:
            self.SECRET_KEY = _DEV_SECRET_FALLBACK
            logger.warning(
                "SECRET_KEY is not set; using an insecure development fallback. "
                "Never run a deployed environment this way."
            )

        # QR tokens default to the user-session secret until a dedicated QR secret
        # is provisioned, so behaviour is unchanged until then.
        if not (self.QR_SIGNING_SECRET or "").strip():
            self.QR_SIGNING_SECRET = self.SECRET_KEY
        return self

    class Config:
        case_sensitive = True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# Backwards-compatible module-level instance
settings = get_settings()
