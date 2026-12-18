from hashlib import scrypt
from hmac import compare_digest
from secrets import token_bytes

COST = 2 ** 15
MEMORY_LIMIT = 64 * 1024 * 1024


def derive_key(password, salt):
    return scrypt(password.encode("utf-8"), salt=salt, n=COST, r=8, p=1, maxmem=MEMORY_LIMIT)


def hash_password(password):
    salt = token_bytes(16)
    return f"{salt.hex()}:{derive_key(password, salt).hex()}"


def verify_password(password, stored_hash):
    salt, expected = stored_hash.split(":", 1)
    return compare_digest(derive_key(password, bytes.fromhex(salt)), bytes.fromhex(expected))
