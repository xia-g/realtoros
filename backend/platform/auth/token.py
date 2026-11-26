"""JWT validation, claims extraction & token issuance."""
import json
import base64
import hmac
import hashlib
import time
from typing import Dict, Any
from backend.platform.errors.base import AuthenticationError

# Standard test/development HMAC secret (override via environment in production)
JWT_SECRET_KEY = "realtoros-dev-insecure-secret-key-change-in-production"
JWT_ALGORITHM = "HS256"


def create_jwt_token(
    payload: Dict[str, Any],
    secret_key: str = JWT_SECRET_KEY,
    expires_in_seconds: int = 3600
) -> str:
    """Issue a signed JWT token with standard header and payload."""
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    
    claims = dict(payload)
    now = int(time.time())
    if "iat" not in claims:
        claims["iat"] = now
    if "exp" not in claims:
        claims["exp"] = now + expires_in_seconds

    header_b64 = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    payload_b64 = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    
    signing_input = f"{header_b64}.{payload_b64}".encode()
    signature = hmac.new(secret_key.encode(), signing_input, hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def verify_jwt_token(
    token: str,
    secret_key: str = JWT_SECRET_KEY
) -> Dict[str, Any]:
    """Cryptographically verify token signature and extract claims.
    
    Validates expiration and well-formedness.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthenticationError("Malformed JWT token structure.")

    header_b64, payload_b64, sig_b64 = parts
    
    # Verify signature
    signing_input = f"{header_b64}.{payload_b64}".encode()
    expected_sig = hmac.new(secret_key.encode(), signing_input, hashlib.sha256).digest()
    
    # Pad base64
    rem = len(sig_b64) % 4
    padded_sig_b64 = sig_b64 + ("=" * (4 - rem) if rem else "")
    try:
        actual_sig = base64.urlsafe_b64decode(padded_sig_b64.encode())
    except Exception:
        raise AuthenticationError("Invalid JWT signature encoding.")

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise AuthenticationError("Invalid JWT token signature.")

    # Decode payload
    rem_p = len(payload_b64) % 4
    padded_payload_b64 = payload_b64 + ("=" * (4 - rem_p) if rem_p else "")
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded_payload_b64.encode()).decode())
    except Exception:
        raise AuthenticationError("Corrupt JWT payload.")

    # Expiration check
    exp = claims.get("exp")
    if exp and int(time.time()) > exp:
        raise AuthenticationError("JWT token has expired.")

    return claims
