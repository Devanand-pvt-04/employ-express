"""Print fresh secrets for .env. Uses only the standard library.

    python scripts/gen_keys.py >> .env
"""

import base64
import secrets

print(f"EE_SESSION_SECRET={secrets.token_urlsafe(48)}")
# A Fernet key is 32 random bytes, url-safe base64 encoded.
print(f"EE_ENCRYPTION_KEY={base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}")
