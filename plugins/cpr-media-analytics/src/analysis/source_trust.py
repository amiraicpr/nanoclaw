"""Source trust tiers for CPR media analytics.

Tier A = official / verifiable: news outlets (rss/web + their TG mirrors) and
         government channels (district hokimliks, official announcements).
Tier B = bloggers / experts / insiders — opinion, occasionally newsworthy.
Tier C = unverified — citizen-complaint / thematic / compromat channels and
         Facebook keyword search.

Confirmed with the user 2026-06-06. New / unknown sources default to Tier C
(treat as unverified until explicitly classified) — the safe direction after
the false-positive incident that over-trusted a citizen channel
(«Яшнабадский район»). See [[cpr-media-analyst-correctness]].
"""

TIER_LABELS = {
    "A": "🟢 офиц. источник",
    "B": "🟡 блогер/эксперт",
    "C": "🔴 непроверенный",
}

# Telegram channels keyed by lowercased display name (as stored in source_name).
_TG_A = {
    "kun.uz tg", "kun.uz tg (ru)", "daryo tg", "gazeta.uz tg", "anhor.uz tg",
    "qalampir.uz tg", "podrobno.uz tg", "kursiv tg", "spot.uz tg", "bugun.uz tg",
    "tez news tg", "troll.uz tg", "insider.uz", "platforma.uz", "kapital.uz",
    "mirobod tumani hokimligi", "shayxontohur tuman hokimligi",
    "bektemir tumani hokimligi", "rasmiy xabarlar",
}
_TG_B = {
    "подслушано в ташкенте", "нетипичный ташкент", "tashkent today", "kurbanoff.net",
    "пик скартариса", "alimoff", "эфект макаренко", "bakiroo", "latipov",
    "ташкент вокруг", "urikguli", "davletov", "rasul kusherbayev", "юлий юсупов",
    "аъзамхўжаев", "наблюдения под чинарой", "muxbir daliev", "mufasa", "xushnudbek",
}
_TG_C = {
    "эколог уз", "huquqiy axborot", "правовая информация", "kompromat.uz",
    "потребитель.уз", "яшнабадский район", "чиланзарцы", "мирзо-улугбекский район",
    "sergeli city", "uchtepa city", "bektemir mahallalari", "xalq nazorati",
}

# Substrings that reliably mark an official outlet / government TG channel even
# if the exact display name drifts (e.g. "Kun.uz TG (RU)" vs "Kun.uz").
_A_HINTS = (
    "kun.uz", "gazeta.uz", "daryo", "anhor", "qalampir", "podrobno", "kursiv",
    "spot.uz", "bugun", "tez news", "troll.uz", "hokimlig", "rasmiy",
)


def _norm(s: str) -> str:
    return " ".join((s or "").strip().lower().split())


def tier_of(source_name: str, source_type: str = "") -> str:
    """Return the trust tier ('A' | 'B' | 'C') for a source."""
    st = (source_type or "").strip().lower()
    if st in ("rss", "web"):
        return "A"          # news outlets
    if st == "facebook":
        return "C"          # keyword search — unverified
    n = _norm(source_name)
    if n in _TG_A:
        return "A"
    if n in _TG_B:
        return "B"
    if n in _TG_C:
        return "C"
    if any(h in n for h in _A_HINTS):
        return "A"
    return "C"              # unknown → unverified (safe default)


def tier_label(tier: str) -> str:
    return TIER_LABELS.get(tier, TIER_LABELS["C"])


def tag(source_name: str, source_type: str = "") -> str:
    """Convenience: a short '[🟢 офиц. источник]' tag for a source."""
    return f"[{tier_label(tier_of(source_name, source_type))}]"
