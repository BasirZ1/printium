import time

import jwt


def is_token_expired(access_token):
    try:
        payload = jwt.decode(access_token, options={"verify_signature": False})
        exp = payload.get("exp")
        return time.time() > exp
    except Exception:
        return True  # If decoding fails, treat as expired
