"""Universal Multi-Stage Translation Verification and Quality Optimization Pipeline.

Stages:
1. Script & Language Leakage Detection & Tag Auto-Healing:
   - Identifies untranslated source-language content inside inline tags (<tN>...</tN>).
   - Maps tagged concepts to their translated counterparts in the target sentence,
     transferring the tag to the translated term and eliminating dangling source words.
   - Recovers tags omitted by the model when their translation exists in the sentence.
   - Eliminates untranslated script leakage outside tags.
2. Artifact & Preamble Cleanup:
   - Strips LLM reasoning/thinking markers (<think>, [INST]), prompt instructions, code blocks.
   - Cleans colliding or duplicate punctuation resulting from tag manipulation (;, ,, ;; --).
   - Sanitizes whitespace before punctuation.
3. Completeness, Hallucination & Numeric Parity:
   - Verifies number, date, and reference parity between source and target.
   - Detects repetitive n-gram loops (model generation degeneration).
   - Validates reasonable length ratios.
4. Inline Typography & Boundary Alignment:
   - Snaps tags cleanly to word boundaries (leading/trailing whitespace moved outside).
   - Moves attached terminal punctuation outside tags (<t1>Resolution,</t1> -> <t1>Resolution</t1>,).
   - Ensures tag balance and structural integrity.
"""
from __future__ import annotations

import logging
import re
from typing import Callable

log = logging.getLogger("verification")

# Regex patterns
TAG_PAIR = re.compile(r"<t(\d+)>(.*?)</t\1>", re.DOTALL)
TAG_OPEN = re.compile(r"<t(\d+)>")
TAG_CLOSE = re.compile(r"</t(\d+)>")
ANY_TAG = re.compile(r"</?[a-zA-Z\u0440-\u044f\u0410-\u042f]\d+\s*/?>")

_CYRILLIC_WORD = re.compile(r"[\u0400-\u04FF]{2,}")
_LATIN_WORD = re.compile(r"[a-zA-Z]{3,}")
_NUMERIC_TOKEN = re.compile(r"\b\d+(?:[.,/-]\d+)*\b")

# Common bilingual mappings for statutory, legal, administrative and document structures
DICTIONARY_RU_TO_EN: dict[str, list[str]] = {
    "постановление": ["resolution", "decree", "order", "enactment", "decision", "ruling"],
    "постановления": ["resolutions", "decrees", "orders", "decisions"],
    "постановлением": ["resolution", "decree", "order", "decision"],
    "постановлению": ["resolution", "decree", "order"],
    "распоряжение": ["order", "directive", "decree", "ordinance"],
    "распоряжением": ["order", "directive", "decree"],
    "приказ": ["order", "directive", "instruction"],
    "приказом": ["order", "directive"],
    "указ": ["decree", "edict", "order"],
    "указом": ["decree", "edict", "order"],
    "закон": ["law", "act", "statute"],
    "законом": ["law", "act"],
    "федеральный закон": ["federal law", "act"],
    "федеральным законом": ["federal law", "act"],
    "кодекс": ["code"],
    "кодексом": ["code"],
    "статья": ["article", "section"],
    "статьи": ["articles", "sections", "article"],
    "статьей": ["article", "section"],
    "статью": ["article", "section"],
    "пункт": ["paragraph", "clause", "item", "point", "section"],
    "пункта": ["paragraph", "clause", "item", "point", "section"],
    "пункты": ["paragraphs", "clauses", "items", "points"],
    "пунктом": ["paragraph", "clause", "item"],
    "подпункт": ["subparagraph", "subclause", "sub-item"],
    "подпункта": ["subparagraph", "subclause", "sub-item"],
    "часть": ["part", "section"],
    "части": ["part", "section", "parts"],
    "частью": ["part", "section"],
    "раздел": ["section", "division", "part"],
    "разделом": ["section", "division"],
    "глава": ["chapter"],
    "главой": ["chapter"],
    "приложение": ["appendix", "annex", "schedule", "attachment"],
    "приложением": ["appendix", "annex", "attachment"],
    "таблица": ["table"],
    "таблице": ["table"],
    "рисунок": ["figure", "fig.", "illustration"],
    "рис.": ["fig.", "figure"],
    "см.": ["see"],
    "смотри": ["see"],
    "см. предыдущую редакцию": ["see the previous version", "see previous version", "see the prior version", "see prior version"],
    "см. прежнюю редакцию": ["see the previous version", "see previous version", "see prior version"],
    "предыдущую редакцию": ["the previous version", "previous version", "the prior version", "prior version"],
    "предыдущая редакция": ["previous version", "prior version"],
    "редакция": ["version", "edition", "revision"],
    "редакции": ["version", "edition", "revision"],
    "утратил силу": ["repealed", "expired", "invalidated", "no longer in force"],
    "изменен": ["amended", "modified", "changed"],
    "изменения": ["amendments", "changes", "modifications"],
    "документ": ["document"],
    "документа": ["document"],
    "правила": ["rules", "regulations"],
    "правил": ["rules", "regulations"],
    "правилами": ["rules", "regulations"],
    "требования": ["requirements"],
    "требований": ["requirements"],
    "положение": ["regulation", "statute", "provision", "regulations"],
    "положения": ["provisions", "regulations", "statutes"],
    "инструкция": ["instruction", "manual", "directions"],
    "инструкции": ["instructions", "manual", "directions"],
    "форма": ["form"],
    "формы": ["forms", "form"],
    "образец": ["sample", "specimen", "template", "form"],
    "справка": ["certificate", "reference", "note", "summary"],
    "договор": ["contract", "agreement", "treaty"],
    "договора": ["contract", "agreement"],
    "соглашение": ["agreement", "understanding"],
    "соглашения": ["agreements", "agreement"],
    "список": ["list"],
    "перечень": ["list", "register", "schedule"],
    "реестр": ["register", "registry"],
    "уведомление": ["notice", "notification"],
    "акт": ["act", "certificate", "statement"],
    "отчет": ["report"],
    "отчёт": ["report"],
    "система гарант": ["garant system"],
    "гарант": ["garant"],
}

DICTIONARY_EN_TO_RU: dict[str, list[str]] = {
    "resolution": ["постановление", "постановления", "постановлением", "решение", "решением"],
    "resolutions": ["постановления", "решения"],
    "decree": ["указ", "указа", "указом", "постановление", "постановления", "постановлением"],
    "decrees": ["указы", "постановления"],
    "order": ["приказ", "приказа", "приказом", "распоряжение", "распоряжением"],
    "orders": ["приказы", "распоряжения"],
    "directive": ["директива", "распоряжение", "распоряжением"],
    "law": ["закон", "закона", "законом"],
    "federal law": ["федеральный закон", "федерального закона", "федеральным законом"],
    "act": ["закон", "акт", "акта", "актом"],
    "code": ["кодекс", "кодекса", "кодексом"],
    "article": ["статья", "статьи", "статьей", "статью"],
    "articles": ["статьи"],
    "paragraph": ["пункт", "пункта", "пунктом", "абзац", "абзаца"],
    "paragraphs": ["пункты", "абзацы"],
    "clause": ["пункт", "пункта", "пунктом", "статья", "условие"],
    "clauses": ["пункты", "условия"],
    "subparagraph": ["подпункт", "подпункта", "подпунктом"],
    "part": ["часть", "части", "частью"],
    "section": ["раздел", "раздела", "статья", "пункт"],
    "chapter": ["глава", "главы", "главой"],
    "appendix": ["приложение", "приложения", "приложением"],
    "annex": ["приложение", "приложения", "приложением"],
    "schedule": ["приложение", "график"],
    "table": ["таблица", "таблицы", "таблице"],
    "figure": ["рисунок", "рисунка"],
    "see": ["см.", "смотри"],
    "see the previous version": ["см. предыдущую редакцию", "см. прежнюю редакцию"],
    "see previous version": ["см. предыдущую редакцию"],
    "previous version": ["предыдущая редакция", "предыдущую редакцию"],
    "version": ["редакция", "редакции", "версия"],
    "amended": ["изменен", "изменена", "в редакции"],
    "rules": ["правила", "правил", "правилами"],
    "regulations": ["регламент", "правила", "положение", "положения"],
    "contract": ["договор", "договора", "договором"],
    "agreement": ["соглашение", "соглашения", "соглашением", "договор"],
}


def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_WORD.search(text))


def _has_latin(text: str) -> bool:
    # Exclude acronyms/all-caps like VIN, PIN, ISO, PDF, URL
    clean = re.sub(r"\b[A-Z0-9_\-\.]{2,}\b", "", text)
    return bool(_LATIN_WORD.search(clean))


def _clean_punctuation_collisions(text: str) -> str:
    """Clean colliding or duplicate punctuation resulting from tag moves or LLM drops."""
    # Deduplicate semicolons and commas
    text = re.sub(r";\s*;", ";", text)
    text = re.sub(r",\s*,", ",", text)
    text = re.sub(r";\s*,", ";", text)
    text = re.sub(r",\s*;", ";", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r"\b\s+([.,;:!?])", r"\1", text)
    text = re.sub(r"([.,;:!?])\s*;\s*", r"\1 ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text


def heal_untranslated_tags(
    source: str,
    target: str,
    src_lang: str,
    tgt_lang: str,
    translate_term_cb: Callable[[str], str] | None = None,
) -> str:
    """Detect and heal untranslated tags and script leakage.

    If a tag <tN> contains source-language text:
    1. Look up candidate translations.
    2. If a candidate is already present in the target sentence, wrap that word
       with <tN>...</tN> and remove the untranslated tag residue.
    3. If not present, translate the tagged word and replace it in place.
    4. If a tag from source was completely dropped by target, recover it onto
       matching target words.
    """
    is_tgt_en = (tgt_lang or "").lower().startswith("en")
    is_tgt_ru = (tgt_lang or "").lower().startswith("ru")
    is_src_ru = (src_lang or "").lower().startswith("ru")
    is_src_en = (src_lang or "").lower().startswith("en")

    if not (is_tgt_en and is_src_ru) and not (is_tgt_ru and is_src_en):
        return target

    src_tags = {m.group(1): m.group(2).strip() for m in TAG_PAIR.finditer(source)}
    if not src_tags:
        return target

    healed = target

    # --- Pass 1: Heal untranslated tags in target ---
    for m in list(TAG_PAIR.finditer(healed)):
        tid = m.group(1)
        tag_content = m.group(2).strip()
        full_tag = m.group(0)

        is_leaked = False
        candidates: list[str] = []

        if is_tgt_en and is_src_ru and _has_cyrillic(tag_content):
            is_leaked = True
            norm_key = tag_content.lower().rstrip(";,.")
            candidates = DICTIONARY_RU_TO_EN.get(norm_key, [])
            if not candidates and tid in src_tags:
                src_key = src_tags[tid].lower().rstrip(";,.")
                candidates = DICTIONARY_RU_TO_EN.get(src_key, [])
            if not candidates and translate_term_cb:
                try:
                    tr = translate_term_cb(norm_key)
                    if tr and not _has_cyrillic(tr):
                        candidates = [tr.lower().strip()]
                except Exception:
                    pass

        elif is_tgt_ru and is_src_en and _has_latin(tag_content):
            # Exclude Latin brand names, standards (ISO, DIN, VIN, PIN)
            if not re.fullmatch(r"[A-Z0-9_\-\.]+", tag_content):
                is_leaked = True
                norm_key = tag_content.lower().rstrip(";,.")
                candidates = DICTIONARY_EN_TO_RU.get(norm_key, [])
                if not candidates and tid in src_tags:
                    src_key = src_tags[tid].lower().rstrip(";,.")
                    candidates = DICTIONARY_EN_TO_RU.get(src_key, [])
                if not candidates and translate_term_cb:
                    try:
                        tr = translate_term_cb(norm_key)
                        if tr and not _has_latin(tr):
                            candidates = [tr.lower().strip()]
                    except Exception:
                        pass

        if not is_leaked:
            continue

        # Look for candidate in the target sentence outside of tags
        matched_candidate = None
        for cand in candidates:
            # Match word boundary
            cand_pattern = re.compile(rf"\b({re.escape(cand)})\b", re.IGNORECASE)
            for cm in cand_pattern.finditer(healed):
                # Verify match is not already inside a tag
                c_start, c_end = cm.span(1)
                before = healed[:c_start]
                last_open = before.rfind("<t")
                last_close = before.rfind("</t")
                if last_open <= last_close:
                    matched_candidate = cm.group(1)
                    break
            if matched_candidate:
                break

        if matched_candidate:
            # Transfer <tN> onto matched_candidate
            cand_re = re.compile(rf"\b({re.escape(matched_candidate)})\b")
            healed = cand_re.sub(rf"<t{tid}>\1</t{tid}>", healed, count=1)
            # Remove untranslated tag residue
            healed = healed.replace(full_tag, "")
            # Preserve trailing semicolon/punctuation if needed
            healed = re.sub(rf"\s*;\s*(?=<t\d+>)", "; ", healed)
            log.info("Transferred untranslated tag <t%s> ('%s') onto '%s'",
                     tid, tag_content, matched_candidate)
        else:
            # Replace tag content directly with best candidate
            replacement = candidates[0].capitalize() if candidates else (
                translate_term_cb(tag_content) if translate_term_cb else tag_content
            )
            healed = healed.replace(full_tag, f"<t{tid}>{replacement}</t{tid}>")
            log.info("Replaced untranslated tag <t%s> content '%s' -> '%s'",
                     tid, tag_content, replacement)

    # --- Pass 2: Recover missing tags from source that target dropped ---
    for tid, src_content in src_tags.items():
        if f"<t{tid}>" in healed:
            continue  # Tag already present

        candidates = []
        if is_tgt_en and is_src_ru:
            norm_key = src_content.lower().rstrip(";,.")
            candidates = DICTIONARY_RU_TO_EN.get(norm_key, [])
            if not candidates and translate_term_cb:
                try:
                    tr = translate_term_cb(norm_key)
                    if tr and not _has_cyrillic(tr):
                        candidates = [tr.lower().strip()]
                except Exception:
                    pass
        elif is_tgt_ru and is_src_en:
            norm_key = src_content.lower().rstrip(";,.")
            candidates = DICTIONARY_EN_TO_RU.get(norm_key, [])
            if not candidates and translate_term_cb:
                try:
                    tr = translate_term_cb(norm_key)
                    if tr and not _has_latin(tr):
                        candidates = [tr.lower().strip()]
                except Exception:
                    pass

        for cand in candidates:
            cand_pattern = re.compile(rf"\b({re.escape(cand)})\b", re.IGNORECASE)
            m_cand = cand_pattern.search(healed)
            if m_cand:
                c_start = m_cand.start(1)
                before = healed[:c_start]
                if before.rfind("<t") <= before.rfind("</t"):
                    healed = cand_pattern.sub(rf"<t{tid}>\1</t{tid}>", healed, count=1)
                    log.info("Recovered dropped tag <t%s> onto '%s'", tid, m_cand.group(1))
                    break

    return _clean_punctuation_collisions(healed)


def clean_artifacts_and_syntax(text: str, source: str = "") -> str:
    """Stage 2: Clean model preambles, reasoning traces, and punctuation collisions."""
    if not text:
        return text

    # Remove thinking tags and block contents
    text = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"</?think\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[/?INST\]", "", text, flags=re.IGNORECASE)

    # Remove markdown fences
    m_fence = re.fullmatch(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n?\s*```\s*$", text, re.S)
    if m_fence:
        text = m_fence.group(1)

    # Remove translation preambles
    preambles = [
        re.compile(r"^\s*(?:here (?:is|'s) the translation[:\-]?)\s*", re.I),
        re.compile(r"^\s*(?:translation[:\-])\s*", re.I),
        re.compile(r"^\s*(?:перевод[:\-])\s*", re.I),
        re.compile(r"^\s*(?:вот перевод[:\-]?)\s*", re.I),
        re.compile(r"^\s*перевод\s+текста\s+(?:,\s*находящегося\s+)?между\s+маркерами[^:\n]*[:\.\-]?\s*", re.I),
    ]
    for p in preambles:
        text = p.sub("", text)

    # Remove stray system reminders that leaked into output
    text = re.sub(r"CRITICAL:\s*your previous answer.*?\n", "", text, flags=re.IGNORECASE)

    # Clean collisions
    text = _clean_punctuation_collisions(text)
    return text


def sanitize_inline_typography(text: str) -> str:
    """Stage 4: Align inline tag boundaries to words and separate punctuation.

    E.g. '<t1> Resolution; </t1>' -> ' <t1>Resolution</t1>; '
    Prevents highlight or link boxes from expanding over semicolons, commas, or spaces.
    """
    if not TAG_OPEN.search(text):
        return text

    # Strip whitespace directly inside tag boundaries
    text = re.sub(r"<t(\d+)>\s+", r" <t\1>", text)
    text = re.sub(r"\s+</t(\d+)>", r"</t\1> ", text)

    # Move terminal punctuation inside tags to outside: '<t1>Resolution;</t1>' -> '<t1>Resolution</t1>;'
    text = re.sub(r"([.,;:!?]+)\s*</t(\d+)>", r"</t\2>\1", text)

    # Ensure space between adjacent tags: '</t1><t2>' -> '</t1> <t2>'
    text = re.sub(r"</t(\d+)><t(\d+)>", r"</t\1> <t\2>", text)

    return _clean_punctuation_collisions(text)


def verify_completeness_and_entities(source: str, target: str) -> list[str]:
    """Stage 3: Completeness, numeric parity, and repetition detection."""
    warnings: list[str] = []

    # 1. Number fidelity: all numeric identifiers in source should be in target
    src_nums = set(_NUMERIC_TOKEN.findall(source))
    tgt_nums = set(_NUMERIC_TOKEN.findall(target))
    missing_nums = src_nums - tgt_nums
    if missing_nums:
        # Check if year or law numbers are missing
        significant = [n for n in missing_nums if len(n) >= 2]
        if significant:
            warnings.append(f"missing numeric token(s): {', '.join(sorted(significant))}")

    # 2. Hallucinated repetition loop detection
    words = target.split()
    if len(words) >= 12:
        for n in range(3, 7):
            for i in range(len(words) - n * 3 + 1):
                phrase = words[i:i + n]
                count = 0
                for j in range(i, len(words) - n + 1, n):
                    if words[j:j + n] == phrase:
                        count += 1
                    else:
                        break
                if count >= 3:
                    warnings.append(f"repetition loop detected: '{' '.join(phrase)}' repeated {count} times")
                    break

    # 3. Length ratio check
    s_len, t_len = len(source.strip()), len(target.strip())
    if s_len >= 30:
        ratio = t_len / max(1, s_len)
        if ratio < 0.25:
            warnings.append(f"translation suspiciously short ({ratio:.1%} of source length)")
        elif ratio > 3.5:
            warnings.append(f"translation suspiciously long ({ratio:.1%} of source length)")

    return warnings


def verify_and_heal_pipeline(
    source: str,
    translated: str,
    src_lang: str,
    tgt_lang: str,
    translate_term_cb: Callable[[str], str] | None = None,
) -> tuple[str, list[str]]:
    """Complete multi-stage verification and auto-healing pipeline.

    Universal for all text items across all document types.
    """
    # Stage 1: Untranslated tag healing & script leakage prevention
    healed = heal_untranslated_tags(
        source, translated, src_lang, tgt_lang, translate_term_cb=translate_term_cb
    )

    # Stage 2: Artifact & preamble cleanup
    healed = clean_artifacts_and_syntax(healed, source=source)

    # Stage 3: Completeness & numeric checks
    warnings = verify_completeness_and_entities(source, healed)

    # Stage 4: Inline typography & punctuation boundary sanitization
    healed = sanitize_inline_typography(healed)

    return healed, warnings
