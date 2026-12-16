from __future__ import annotations

from app.persona.template_banks import get_template_line


def wrap_task_result(
    facts_string: str,
    is_error: bool = False,
    is_serious: bool = False,
    is_destructive: bool = False,
    roast_level: int = 1,
    language: str = "hinglish",
    nickname: str = "Boss",
    hour: int | None = None,
    banter_while_working: bool = True,
    seed: int | None = None,
    persona_enabled: bool = True,
) -> str:
    """
    Wraps the machine-written truth (facts string) with persona intro and optional outro lines.

    CRITICAL INVARIANTS:
    1. The facts string is the deterministic truth of a task result or error.
       It MUST appear VERBATIM in the output, unchanged, unshortened, and untranslated.
    2. Failure format (Req 5): A flavor line ONLY before OR after the facts, not both!
       No repeated 'details neeche'.
    3. Destructive actions, safety steps, or serious mode enforce roast=0 (strictly ZERO jokes).
    4. If banter_while_working=False, running banter returns empty.
    5. If persona_enabled=False, returns raw verbatim facts only (no flavor lines).
    """
    raw_facts = str(facts_string or "").strip()
    if not raw_facts:
        return ""

    if not persona_enabled:
        return raw_facts

    if is_serious or is_destructive or roast_level == 0:
        effective_roast = 0
    else:
        effective_roast = max(0, min(3, roast_level))

    if is_destructive:
        intro_cat = "serious_confirm"
        intro = get_template_line(
            intro_cat,
            language=language,
            roast_level=effective_roast,
            nickname=nickname,
            hour=hour,
            seed=seed,
            banter_while_working=banter_while_working,
        )
        return f"{intro}\n\n{raw_facts}" if intro else raw_facts

    if is_error:
        # Failure format: exactly ONE flavor line before facts, never both
        intro = get_template_line(
            "failure",
            language=language,
            roast_level=effective_roast,
            nickname=nickname,
            hour=hour,
            seed=seed,
            banter_while_working=banter_while_working,
        )
        return f"{intro}\n\n{raw_facts}" if intro else raw_facts

    # Non-error success task
    intro = get_template_line(
        "success",
        language=language,
        roast_level=effective_roast,
        nickname=nickname,
        hour=hour,
        seed=seed,
        banter_while_working=banter_while_working,
    )
    outro = get_template_line(
        "idle",
        language=language,
        roast_level=effective_roast,
        nickname=nickname,
        hour=hour,
        seed=seed + 1 if seed is not None else None,
        banter_while_working=banter_while_working,
    )

    parts: list[str] = []
    if intro:
        parts.append(intro)
    parts.append(raw_facts)
    if outro and outro != intro:
        parts.append(outro)

    result = "\n\n".join(parts) if len(parts) > 1 else raw_facts

    assert raw_facts in result, "CRITICAL ERROR: Persona wrapper broke verbatim facts invariant!"
    return result
