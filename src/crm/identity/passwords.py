"""Password hashing with Argon2id. Hashing runs in a thread so it never blocks other requests."""

import asyncio
from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH, MAX_LENGTH = 12, 256


@cache
def hasher(profile: str) -> PasswordHasher:
    if profile == "fast":  # tests only
        return PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1)
    return PasswordHasher()


@cache
def _dummy_hash(profile: str) -> str:
    return hasher(profile).hash("not a real password, used to even out timing")


async def hash_password(profile: str, password: str) -> str:
    return await asyncio.to_thread(hasher(profile).hash, password)


async def verify_password(profile: str, stored: str | None, password: str) -> bool:
    """True when the password matches. An unknown user is checked against a dummy hash, so a
    wrong email takes as long to refuse as a wrong password."""

    def check() -> bool:
        try:
            return hasher(profile).verify(stored or _dummy_hash(profile), password) and bool(stored)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    return await asyncio.to_thread(check)
