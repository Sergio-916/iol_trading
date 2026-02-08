"""Application configuration via environment variables (Pydantic Settings)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """IOL API and app settings loaded from env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # InvertirOnline API credentials (required for token refresh)
    iol_username: str = ""
    iol_password: str = ""

    # API base URL (production or sandbox)
    iol_base_url: str = "https://api.invertironline.com"

    # Token considered expired this many seconds before actual expiry
    token_refresh_buffer_seconds: int = 60

    # PostgreSQL
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "trading"
    db_user: str = ""
    db_password: str = ""

    @property
    def database_url(self) -> str:
        """PostgreSQL connection URL for asyncpg (postgresql://user:pass@host:port/dbname)."""
        return (
            f"postgresql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def token_url(self) -> str:
        return f"{self.iol_base_url.rstrip('/')}/token"

    @property
    def api_base_url(self) -> str:
        return self.iol_base_url.rstrip("/")

    def has_credentials(self) -> bool:
        return bool(self.iol_username and self.iol_password)


def resolve_env_file(*, project_root: Path | None = None) -> Path | None:
    """
    Resolve .env path for both layouts:
    - backend/.env (new project root)
    - ../.env (repo root, compatibility after moving project to backend/)
    """
    if project_root is None:
        candidate_roots = [Path.cwd(), BACKEND_ROOT, BACKEND_ROOT.parent]
    else:
        root = project_root.resolve()
        candidate_roots = [root, root.parent]

    seen: set[Path] = set()
    for root in candidate_roots:
        env_path = root / ".env"
        if env_path in seen:
            continue
        seen.add(env_path)
        if env_path.exists():
            return env_path
    return None


def load_settings(*, project_root: Path | None = None) -> Settings:
    """Load settings with .env fallback for both backend/ and repository root."""
    env_file = resolve_env_file(project_root=project_root)
    if env_file is not None:
        return Settings(_env_file=env_file)
    return Settings()
