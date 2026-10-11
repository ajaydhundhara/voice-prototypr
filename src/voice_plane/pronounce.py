"""Rewrite a reply sentence into text the local TTS pronounces reliably.

Qwen3-TTS has no Hindi training: in Hinglish sentences it misread digits and acronyms
("1,634" -> "664", "3.5" -> "teen paints", "RERA" -> "carrera"). Hindi number words and
acronyms spelled in Devanagari were read correctly and identically across runs, so this runs on
every sentence before synthesis. The transcript and policy checks keep the original text.
"""

import re

ONES = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह "
    "उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस "
    "तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस "
    "पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन "
    "अट्ठावन उनसठ साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर "
    "बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी "
    "चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे "
    "छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()
assert len(ONES) == 100

# Terms the model misreads in Latin script. Tenants add their own names and places.
LEXICON = {
    "BHK": "बीएचके",
    "HARERA": "हरेरा",
    "RERA": "रेरा",
    "GST": "जीएसटी",
    "TDS": "टीडीएस",
    "PLC": "पीएलसी",
    "EDC": "ईडीसी",
    "IDC": "आईडीसी",
    "IFMS": "आईएफएमएस",
    "KVA": "केवीए",
    "NRI": "एनआरआई",
    "OC": "ओसी",
    "crore": "करोड़",
    "lakh": "लाख",
    "hazaar": "हज़ार",
    "hazar": "हज़ार",
    "rupaye": "रुपये",
    "rupees": "रुपये",
}

NUMBER = r"\d+(?:,\d+)*(?:\.\d+)?"
SCALE = r"(?:crore|lakh|करोड़|लाख)"


def hindi_number(n: int) -> str:
    if n < 100:
        return ONES[n]
    parts = []
    for size, word in ((10**7, "करोड़"), (10**5, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        count, n = divmod(n, size)
        if count:
            parts.append(f"{hindi_number(count)} {word}")
    if n:
        parts.append(ONES[n])
    return " ".join(parts)


def number_words(text: str) -> str:
    whole, _, fraction = text.replace(",", "").partition(".")
    n = int(whole)
    if fraction.rstrip("0") == "5":
        return {0: "आधा", 1: "डेढ़", 2: "ढाई"}.get(n, f"साढ़े {hindi_number(n)}")
    if fraction.rstrip("0"):
        return f"{hindi_number(n)} दशमलव " + " ".join(ONES[int(d)] for d in fraction.rstrip("0"))
    return hindi_number(n)


def _replace_terms(text: str, lexicon: dict[str, str]) -> str:
    for term in sorted(lexicon, key=len, reverse=True):
        text = re.sub(rf"(?<![\w]){re.escape(term)}(?![\w])", lexicon[term], text, flags=re.I)
    return text


def pronounce(text: str, lexicon: dict[str, str] | None = None) -> str:
    if lexicon:
        text = _replace_terms(text, lexicon)  # tenant names first, so they win over defaults
    text = re.sub(
        rf"(?:₹|\bRs\.?|\bINR)\s*({NUMBER})(\s*{SCALE})?",
        lambda m: f"{number_words(m[1])}{m[2] or ''} रुपये",
        text,
    )
    text = re.sub(rf"({NUMBER})\s*%", lambda m: f"{number_words(m[1])} प्रतिशत", text)
    text = re.sub(r"(\d)\s*[xX×]\s*(\d)", r"\1 बाई \2", text)
    text = re.sub(r"\bsq\.?\s?ft\b\.?|\bsqft\b", "स्क्वेयर फीट", text, flags=re.I)

    # Ordinals ("10th") are read as cardinals; a letter suffix ("99A") is kept as a separate word.
    def number(m: re.Match) -> str:
        followed_by_letter = m.end() < len(m.string) and m.string[m.end()].isalpha()
        return number_words(m[1]) + (" " if followed_by_letter else "")

    text = re.sub(rf"(?<![\d.,])({NUMBER})(?![\d])(?:(?:st|nd|rd|th)(?![A-Za-z]))?", number, text)
    return _replace_terms(text, LEXICON)
