"""Configuración: datos del negocio (config/negocio.json) + variables de entorno."""
from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path) -> None:
    """Lee un archivo .env simple (CLAVE=valor). No pisa variables ya definidas."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "si", "sí", "yes", "on")


def load_business(path: Path | None = None) -> dict:
    p = path or Path(os.environ.get("NEGOCIO_CONFIG", ROOT / "config" / "negocio.json"))
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _persistent_secret(data_dir: Path) -> str:
    """En modo demo, si no hay APP_SECRET, se genera uno y se guarda en data/ (ignorado por git)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    f = data_dir / ".secret"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(32)
    f.write_text(value, encoding="utf-8")
    return value


@dataclass
class Settings:
    negocio: dict
    db_path: Path
    secret: str
    base_url: str = "http://localhost:8000"
    host: str = "127.0.0.1"
    port: int = 8000
    calendar_provider: str = "fake"          # fake | google
    google_credentials_file: str = ""
    google_calendar_id: str = ""
    admin_user: str = "marco"
    admin_password: str = "demo1234"
    allowed_origins: list[str] = field(default_factory=list)
    whatsapp_enabled: bool = False
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_api_version: str = "v21.0"
    reminders_interval_sec: int = 60
    demo_mode: bool = True
    database_url: str = ''        # postgres://… (Neon); vacío = SQLite en db_path
    google_credentials_json: str = ''  # contenido del JSON de la cuenta de servicio (alternativa al archivo)
    whatsapp_public_number: str = ''   # número al que escriben los clientes (botón de la web)
    proxy_hops: int = 0          # proxies de confianza delante (Render: 1); 0 = usar la IP de la conexión
    noindex: bool = False        # pedir a los buscadores que no indexen (demo pública)
    admin_enabled: bool = True   # False si es público y no se definió ADMIN_PASSWORD

    @property
    def secure(self) -> bool:
        """El sitio se sirve por HTTPS: cookies Secure y HSTS."""
        return self.base_url.startswith("https://")

    @property
    def reglas(self) -> dict:
        return self.negocio["reglas"]

    @property
    def cupo(self) -> dict:
        return self.negocio["cupo"]


def get_settings(**overrides) -> Settings:
    load_env_file(ROOT / ".env")
    env = os.environ
    data_dir = Path(env.get("DATA_DIR", ROOT / "data"))
    negocio = overrides.pop("negocio", None) or load_business()
    provider = env.get("CALENDAR_PROVIDER", "").strip().lower()
    if provider not in ("fake", "google"):
        # Sin credenciales de Google, el sistema arranca con el proveedor Fake.
        provider = "google" if (env.get("GOOGLE_SERVICE_ACCOUNT_FILE") or env.get("GOOGLE_SERVICE_ACCOUNT_JSON")) else "fake"
    whatsapp_enabled = _bool(env.get("WHATSAPP_ENABLED"), False)
    port = int(env.get("PORT", "8000"))
    # En Render (variable RENDER) se escucha en todas las interfaces, detrás de su proxy HTTPS,
    # y la URL pública llega en RENDER_EXTERNAL_URL.
    on_render = bool(env.get("RENDER"))
    base_url = env.get("BASE_URL") or env.get("RENDER_EXTERNAL_URL") or f"http://localhost:{port}"
    public = on_render or not base_url.startswith(("http://localhost", "http://127.0.0.1"))
    admin_password = env.get("ADMIN_PASSWORD", "")
    admin_enabled = bool(admin_password) or not public
    if not admin_password:
        # Local: clave de demo conocida. Público sin ADMIN_PASSWORD: clave aleatoria que nadie
        # conoce, así el panel queda cerrado en vez de abierto con "demo1234".
        admin_password = "demo1234" if not public else secrets.token_urlsafe(24)
    s = Settings(
        negocio=negocio,
        db_path=Path(env.get("DB_PATH", data_dir / "demo.db")),
        database_url=env.get("DATABASE_URL", "").strip(),
        secret=env.get("APP_SECRET") or _persistent_secret(data_dir),
        base_url=base_url.rstrip("/"),
        host=env.get("HOST", "0.0.0.0" if on_render else "127.0.0.1"),
        port=port,
        proxy_hops=int(env.get("PROXY_HOPS", "1" if on_render else "0")),
        noindex=_bool(env.get("NOINDEX"), public),
        admin_enabled=admin_enabled,
        calendar_provider=provider,
        google_credentials_file=env.get("GOOGLE_SERVICE_ACCOUNT_FILE", ""),
        google_calendar_id=env.get("GOOGLE_CALENDAR_ID", ""),
        google_credentials_json=env.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""),
        whatsapp_public_number=env.get("WHATSAPP_PUBLIC_NUMBER", "").strip().lstrip("+").replace(" ", ""),
        admin_user=env.get("ADMIN_USER", "marco"),
        admin_password=admin_password,
        allowed_origins=[o.strip() for o in env.get("ALLOWED_ORIGINS", "").split(",") if o.strip()],
        whatsapp_enabled=whatsapp_enabled,
        whatsapp_token=env.get("WHATSAPP_TOKEN", ""),
        whatsapp_phone_number_id=env.get("WHATSAPP_PHONE_NUMBER_ID", ""),
        whatsapp_app_secret=env.get("WHATSAPP_APP_SECRET", ""),
        whatsapp_verify_token=env.get("WHATSAPP_VERIFY_TOKEN", ""),
        whatsapp_api_version=env.get("WHATSAPP_API_VERSION", "v21.0"),
        reminders_interval_sec=int(env.get("REMINDERS_INTERVAL_SEC", "60")),
    )
    s.demo_mode = provider == "fake" and not whatsapp_enabled
    for k, v in overrides.items():
        setattr(s, k, v)
    return s
