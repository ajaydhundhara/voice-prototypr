"""Bounded sentence streaming and the harness's replaceable speech gate."""

from collections.abc import AsyncIterator

ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "rs", "st", "vs", "etc", "e.g", "i.e"}


def boundary(text: str, final: bool = False) -> int | None:
    for i, char in enumerate(text):
        if char not in ".!?।":
            continue
        if i + 1 == len(text) and not final:
            return None
        if i + 1 < len(text) and not text[i + 1].isspace():
            continue
        if char == ".":
            word = text[:i].split()[-1].lower() if text[:i].split() else ""
            # Single Latin letters are initials ("A. Sharma"); Devanagari letters are words.
            if word in ABBREVIATIONS or (len(word) == 1 and word.isascii() and word.isalpha()):
                continue
        return i + 1
    return None


def terminate(text: str) -> str:
    devanagari = any("ऀ" <= char <= "ॿ" for char in text)
    return text.rstrip(",;:-–— ") + ("।" if devanagari else ".")


async def sentences(chunks: AsyncIterator[str]) -> AsyncIterator[str]:
    pending, count, words = "", 0, 0
    async for chunk in chunks:
        pending += chunk
        if len(pending) > 4000:
            raise ValueError("response_too_long")
        while (end := boundary(pending)) is not None:
            sentence, pending = pending[:end].strip(), pending[end:].lstrip()
            size = len(sentence.split())
            if words + size > 80:
                return
            words += size
            count += 1
            yield sentence
            if count == 2:
                return
    # The model finished normally, so a trailing unpunctuated clause is its complete final
    # sentence. Truncated streams must raise in the adapter instead of ending here.
    while pending.strip() and count < 2:
        end = boundary(pending, final=True)
        if end is None:
            sentence, pending = terminate(pending.strip()), ""
        else:
            sentence, pending = pending[:end].strip(), pending[end:].lstrip()
        if not any(char.isalnum() for char in sentence):
            return
        size = len(sentence.split())
        if words + size > 80:
            return
        count += 1
        words += size
        yield sentence


class HarnessValidator:
    def allow(self, text: str) -> bool:
        return (
            bool(text.strip())
            and len(text.split()) <= 80
            and not any(
                marker in text for marker in ("```", "<", ">", "http://", "https://", "\x00")
            )
            and text[-1] in ".!?।"
        )
