import difflib
import re

_NOISE = {"chapter", "chap", "ch", "episode", "ep", "vol", "volume", "bob", "qism",
          "raw", "uz", "eng", "final", "translated"}
_APOS = str.maketrans({"ʻ": "'", "ʼ": "'", "’": "'", "‘": "'", "`": "'"})


def normalize(s: str) -> str:
    s = (s or "").translate(_APOS).lower()
    s = re.sub(r"[_\-.]+", " ", s)
    s = re.sub(r"\d+", " ", s)
    s = re.sub(r"[^\w' ]", " ", s)
    return " ".join(w for w in s.split() if w not in _NOISE)


def detect_name(filename: str) -> str:
    """Fayl nomidan manhwa nomini ajratadi (bob raqami va shovqin so'zlarsiz)."""
    return normalize(re.sub(r"\.pdf$", "", filename or "", flags=re.I))


def find_matches(detected: str, candidates: dict) -> list:
    """candidates: {manhwa_id: [nomlar/aliaslar]}. Mos manhwa ID'lari ro'yxati."""
    if len(detected) < 3:
        return []
    normed = {mid: [n for n in (normalize(x) for x in names) if n] for mid, names in candidates.items()}
    exact = [mid for mid, names in normed.items() if detected in names]
    if exact:
        return exact
    fuzzy = []
    for mid, names in normed.items():
        for n in names:
            if ((len(n) >= 4 and n in detected) or (len(detected) >= 4 and detected in n)
                    or difflib.SequenceMatcher(None, detected, n).ratio() >= 0.85):
                fuzzy.append(mid)
                break
    return fuzzy
