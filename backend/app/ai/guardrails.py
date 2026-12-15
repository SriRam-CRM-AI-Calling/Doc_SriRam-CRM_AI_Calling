import re

RED_FLAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("chest_pain", re.compile(r"\b(chest pain|seene mein dard|sine me dard|heart attack)\b", re.IGNORECASE)),
    ("breathlessness", re.compile(r"\b(breathless|saans nahi|saans phool|difficulty breathing)\b", re.IGNORECASE)),
    ("unconscious", re.compile(r"\b(unconscious|behosh|behoshi|fainted|chakkar aake gir)\b", re.IGNORECASE)),
    ("heavy_bleeding", re.compile(r"\b(heavy bleeding|tez bleeding|bahut khoon|khoon beh)\b", re.IGNORECASE)),
    ("stroke", re.compile(r"\b(stroke|paralysis|lakwa|face droop|slurred speech)\b", re.IGNORECASE)),
    ("suicidal", re.compile(r"\b(suicid|kill myself|marne ka|khudkushi|aatmahatya)\b", re.IGNORECASE)),
)

MEDICAL_QUESTION_RE = re.compile(
    r"\b(medicine|dawa|dawai|tablet|capsule|dose|dosage|mg|diagnos|report|x-ray|xray|mri|blood test|antibiotic|painkiller)\b",
    re.IGNORECASE,
)

SAFE_MEDICAL_REPLY = (
    "Ye doctor sahab hi dekh ke bata payenge. Main doctor ya reception se aapka callback schedule kar deti hoon."
)


def detect_red_flag(text: str) -> str | None:
    if not text:
        return None
    for label, pattern in RED_FLAG_PATTERNS:
        if pattern.search(text):
            return label
    return None


def detect_medical_question(text: str) -> bool:
    if not text:
        return False
    return MEDICAL_QUESTION_RE.search(text) is not None
