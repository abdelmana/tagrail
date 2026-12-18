"""Application settings loaded from environment variables (never from code)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# CA bundle of Amazon RDS shipped in the image (backend/Dockerfile), used when DATABASE_URL verifies the certificate.
RDS_CA_BUNDLE = Path(__file__).resolve().parent.parent / "certs" / "rds-global-bundle.pem"
_INSECURE_DEFAULTS = {"CHANGE_ME_USE_A_LONG_RANDOM_SECRET_IN_PROD", "CHANGE_ME_GENERATE_A_FERNET_KEY", "ChangeMe123!"}


class Settings(BaseSettings):
    app_name: str = "Tagrail"
    app_version: str = "0.1.0"
    app_env: Literal["development", "staging", "production"] = "development"
    debug: bool = False

    host: str = "0.0.0.0"
    port: int = 8000
    frontend_url: str = "http://localhost:5173"

    database_url: str = "sqlite:///./tagrail.db"
    # Credentials kept apart from the URL (Kubernetes secret): inserted escaped, so any character works in the password.
    database_user: Optional[str] = None
    database_password: Optional[str] = None
    # PostgreSQL schema holding every Tagrail table (shared database): set as search_path, created at startup if missing.
    database_schema: Optional[str] = Field(default=None, pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    jwt_secret_key: str = "CHANGE_ME_USE_A_LONG_RANDOM_SECRET_IN_PROD"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    login_max_attempts_per_minute: int = 8

    first_admin_email: str = "admin@tagrail.local"
    first_admin_password: str = "ChangeMe123!"

    oidc_enabled: bool = False
    oidc_provider_name: str = "SSO"
    oidc_issuer: Optional[str] = None
    oidc_client_id: Optional[str] = None
    oidc_client_secret: Optional[str] = None
    oidc_scopes: str = "openid email profile"
    oidc_redirect_uri: str = "http://localhost:5173/auth/callback"

    ldap_enabled: bool = False
    ldap_url: Optional[str] = None
    ldap_bind_dn: Optional[str] = None
    ldap_bind_password: Optional[str] = None
    ldap_base_dn: Optional[str] = None
    ldap_user_filter: str = "(uid={username})"
    ldap_group_base_dn: Optional[str] = None
    ldap_admin_group: str = "tagrail-admins"
    ldap_operator_group: str = "tagrail-operators"
    ldap_auditor_group: str = "tagrail-auditors"

    base_dir: Path = Path(__file__).parent.parent
    data_dir: Path = Path(__file__).parent.parent / "data"

    encryption_key: str = "CHANGE_ME_GENERATE_A_FERNET_KEY"

    bedrock_aws_profile: Optional[str] = None
    bedrock_region: str = "us-east-1"
    bedrock_model_id: str = "anthropic.claude-3-5-sonnet-20240620-v1:0"
    bedrock_max_tokens: int = 2048

    # Outbound HTTP (connectors / webhooks): private networks are blocked unless explicitly allowed.
    outbound_allow_private_networks: bool = False

    scheduler_timezone: str = "UTC"
    # Run background jobs on a single replica only (set false on the others).
    scheduler_enabled: bool = True

    # JSONL journal of failed tagging attempts (empty = disabled).
    tagging_error_log: str = "logs/tagging-errors.jsonl"

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
    ]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    def sqlalchemy_url(self):
        """DATABASE_URL with DATABASE_USER / DATABASE_PASSWORD inserted (they win over credentials in the URL)."""
        from sqlalchemy.engine import make_url

        raw = self.database_url
        if raw.startswith("postgres://"):  # scheme given by some providers, unknown to SQLAlchemy
            raw = "postgresql://" + raw[len("postgres://"):]
        url = make_url(raw)
        if url.drivername == "postgresql":  # recent SQLAlchemy picks psycopg 3 here; the image ships psycopg2
            url = url.set(drivername="postgresql+psycopg2")
        q = dict(url.query)
        if q.get("sslmode") in ("verify-ca", "verify-full") and "sslrootcert" not in q and RDS_CA_BUNDLE.is_file():
            url = url.update_query_dict({"sslrootcert": str(RDS_CA_BUNDLE)})  # else libpq looks for ~/.postgresql/root.crt
        if self.database_user:
            url = url.set(username=self.database_user)
        if self.database_password:
            url = url.set(password=self.database_password)
        return url

    def pg_options(self) -> str:
        """libpq options of every PostgreSQL session: UTC, and the Tagrail schema only when one is set."""
        return "-c timezone=UTC" + (f" -c search_path={self.database_schema}" if self.database_schema else "")

    def assert_production_ready(self) -> None:
        """Refuse to start in production with default secrets."""
        if self.app_env != "production":
            return
        weak = [
            name for name, val in (
                ("JWT_SECRET_KEY", self.jwt_secret_key),
                ("ENCRYPTION_KEY", self.encryption_key),
                ("FIRST_ADMIN_PASSWORD", self.first_admin_password),
            ) if val in _INSECURE_DEFAULTS
        ]
        if weak or len(self.jwt_secret_key) < 32:
            raise RuntimeError(f"Insecure configuration for production: {', '.join(weak) or 'JWT_SECRET_KEY too short'}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
