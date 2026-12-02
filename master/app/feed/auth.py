"""Credenciales del feed: el ticket del stream y el token del webhook de alertas.

Módulo puro. Las escrituras y lecturas de tickets en la base están en `repository.py`.
"""

import hashlib
import hmac
import secrets

import jwt

# 32 bytes aleatorios: 43 caracteres en base64 URL-safe, imposible de adivinar en 30 segundos.
_TICKET_BYTES = 32


def new_ticket() -> str:
    return secrets.token_urlsafe(_TICKET_BYTES)


def hash_ticket(ticket: str) -> str:
    """Lo que se guarda en `feed_tickets`: SHA-256 del ticket, en hexadecimal."""
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def bearer_token(authorization: str | None) -> str | None:
    """El token de un header `Authorization: Bearer <token>`, o None si no viene así."""
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def subject_from_authorization(authorization: str | None) -> str | None:
    """El `sub` del JWT de Auth0 que trae la request, solo para dejar constancia de quién fue.

    No verifica la firma: la ruta del ticket entra únicamente por API Gateway, que ya validó el
    token (Nginx rechaza lo que no trae el secreto del gateway). Un JWT ilegible da None.
    """
    token = bearer_token(authorization)
    if token is None:
        return None
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return None
    subject = claims.get("sub")
    return str(subject)[:128] if subject else None


def token_matches(expected: str, presented: str | None) -> bool:
    """Compara en tiempo constante, para no filtrar el token por lo que tarda la respuesta."""
    if presented is None:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), presented.encode("utf-8"))
