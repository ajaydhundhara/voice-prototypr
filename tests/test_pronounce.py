import pytest

from voice_plane.pronounce import ONES, hindi_number, number_words, pronounce


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (7, "सात"),
        (75, "पचहत्तर"),
        (100, "एक सौ"),
        (1634, "एक हज़ार छह सौ चौंतीस"),
        (2026, "दो हज़ार छब्बीस"),
        (500000, "पाँच लाख"),
        (31875000, "तीन करोड़ अठारह लाख पचहत्तर हज़ार"),
        (1500000000, "एक सौ पचास करोड़"),
    ],
)
def test_hindi_numbers(n, words):
    assert hindi_number(n) == words


def test_every_number_below_100_has_its_own_word():
    assert len(ONES) == len(set(ONES)) == 100


@pytest.mark.parametrize(
    ("text", "words"),
    [("0.5", "आधा"), ("1.5", "डेढ़"), ("2.5", "ढाई"), ("3.5", "साढ़े तीन"), ("4.50", "साढ़े चार")],
)
def test_halves_use_hindi_forms(text, words):
    assert number_words(text) == words


def test_other_decimals_are_read_digit_by_digit():
    assert number_words("3.18") == "तीन दशमलव एक आठ"


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        (
            "3.5 BHK ka price 3 crore 18 lakh 75 hazaar rupaye hai.",
            "साढ़े तीन बीएचके ka price तीन करोड़ अठारह लाख पचहत्तर हज़ार रुपये hai.",
        ),
        (
            "4.5 BHK का RERA कार्पेट एरिया 1,634 sq ft है।",
            "साढ़े चार बीएचके का रेरा कार्पेट एरिया एक हज़ार छह सौ चौंतीस स्क्वेयर फीट है।",
        ),
        ("Price Rs 3,18,75,000 hai.", "Price तीन करोड़ अठारह लाख पचहत्तर हज़ार रुपये hai."),
        ("₹5,00,000 parking", "पाँच लाख रुपये parking"),
        ("Rs 3.5 crore", "साढ़े तीन करोड़ रुपये"),
        ("booking pe 10% aur 25 x 4 plan", "booking pe दस प्रतिशत aur पच्चीस बाई चार plan"),
        ("10th floor", "दस floor"),
        ("Sector 99A", "Sector निन्यानवे A"),
        ("AI assistant", "AI assistant"),
    ],
)
def test_sentences_are_rewritten_for_speech(text, spoken):
    assert pronounce(text) == spoken


def test_tenant_terms_apply_first_and_match_whole_words_only():
    lexicon = {"Grandstand": "ग्रैंडस्टैंड", "Dwarka Expressway": "द्वारका एक्सप्रेसवे"}
    assert pronounce("Grandstand, Dwarka Expressway par", lexicon) == ("ग्रैंडस्टैंड, द्वारका एक्सप्रेसवे par")
    assert pronounce("Grandstands", lexicon) == "Grandstands"
    assert pronounce("Oculus BHKs") == "Oculus BHKs"
