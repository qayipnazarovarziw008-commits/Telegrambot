def plan_parts(sizes: list, limit: int, overhead: float = 1.1) -> list:
    """Sahifa hajmlari (bayt) bo'yicha PDF'ni limitga sig'adigan qismlarga bo'ladi.
    Qaytaradi: [(boshi, oxiri), ...] — 1 dan boshlanuvchi, ikkala chegara kiradi."""
    parts, start, acc = [], 0, 0.0
    for i, size in enumerate(sizes):
        cost = size * overhead
        if i > start and acc + cost > limit:
            parts.append((start + 1, i))
            start, acc = i, 0.0
        acc += cost
    parts.append((start + 1, len(sizes)))
    return parts
