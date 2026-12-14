"""Tokens firmados (HMAC-SHA256) con vencimiento, para enlaces de gestión y sesión del panel."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets


class TokenError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict, secret: str, purpose: str) -> str:
    body = dict(payload)
    body["p"] = purpose
    body["n"] = secrets.token_urlsafe(6)  # evita tokens idénticos al reprogramar
    raw = _b64(json.dumps(body, separators=(",", ":"), sort_keys=True).encode())
    mac = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).digest()
    return f"{raw}.{_b64(mac)}"


def verify(token: str, secret: str, purpose: str, now_ts: float) -> dict:
    if not isinstance(token, str) or len(token) > 512 or token.count(".") != 1:
        raise TokenError("Enlace inválido")
    raw, mac = token.split(".")
    expected = _b64(hmac.new(secret.encode(), raw.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(mac, expected):
        raise TokenError("Enlace inválido")
    try:
        body = json.loads(_unb64(raw))
    except (ValueError, json.JSONDecodeError) as exc:
        raise TokenError("Enlace inválido") from exc
    if body.get("p") != purpose:
        raise TokenError("Enlace inválido")
    if float(body.get("e", 0)) < now_ts:
        raise TokenError("El enlace venció")
    return body


def management_token(appointment_id: int, expires_ts: float, secret: str) -> str:
    return sign({"a": appointment_id, "e": int(expires_ts)}, secret, "gestion")


def verify_management(token: str, secret: str, now_ts: float) -> int:
    return int(verify(token, secret, "gestion", now_ts)["a"])
