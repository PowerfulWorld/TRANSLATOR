"""Защита аббревиатур и идентификаторов от подмены моделью.

Проблема
--------
Hy-MT2 (и любая LLM) склонна «нормализовать» редкие аббревиатуры:
    PIN → VIN      (разные идентификаторы транспорта!)
    ПТС/ПСМ → VIN/PSM  (документ → номер, фактическая ошибка)

Причина — статистика обучения: VIN встречается в 1000 раз чаще PIN.
Промпт это НЕ лечит: 7B-модель слушает обучение, а не инструкцию.

Решение
-------
Двухуровневая защита:

1. «Жёсткая» защита: критичные аббревиатуры заменяются на маркеры
   ДО модели и восстанавливаются ПОСЛЕ из оригинала.  Модель их
   вообще не видит — подменить не может.

2. «Мягкая» защита: остальные аббревиатуры передаются как есть,
   но с явной инструкцией «при сомнении — транслитерировать и
   дублировать в скобках».

Транслитерация — ГОСТ 7.79-2000 (система Б), международный стандарт
для российских документов.
"""
from __future__ import annotations

import logging
import re
from typing import Iterable

log = logging.getLogger("engine.acronyms")


# ---------------------------------------------------------------------------
# Список «жёсткой» защиты — модель НИКОГДА не видит эти термины
# ---------------------------------------------------------------------------
# Правило: добавлять сюда только то, где ПОДМЕНА = фактическая ошибка.
# Не добавлять общеизвестные аббревиатуры (ИНН, ГОСТ, ОГРН) — их модель
# переводит правильно, а защита только замедлит работу.
PROTECTED_ACRONYMS: frozenset[str] = frozenset({
    # Идентификаторы транспортных средств — КРИТИЧНО
    "VIN", "PIN", "PSM", "PTS",
    # Русские аналоги (защищаем обе системы)
    "ПТС", "ПСМ", "СТС", "ПТС/ПСМ", "ПСМ/ПТС",
    # Регистрационные знаки
    "ГРЗ", "ГРНЗ",
    # Госномера (защищаем от «перевода» в цифры)
    "ИНН", "ОГРН", "КПП", "ОКПО", "ОКТМО", "СНИЛС",
    # Юридические формы (модель иногда «переводит» их в LLC/JSC — верно,
    # но теряет связь с оригиналом, что критично для юр. документов)
    "ООО", "ПАО", "АО", "ЗАО", "ИП",
})


# ---------------------------------------------------------------------------
# Транслитерация ГОСТ 7.79-2000 (система Б)
# ---------------------------------------------------------------------------
CYRILLIC_TRANSLIT: dict[str, str] = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D",
    "Е": "E", "Ё": "E", "Ж": "ZH", "З": "Z", "И": "I",
    "Й": "J", "К": "K", "Л": "L", "М": "M", "Н": "N",
    "О": "O", "П": "P", "Р": "R", "С": "S", "Т": "T",
    "У": "U", "Ф": "F", "Х": "KH", "Ц": "TS", "Ч": "CH",
    "Ш": "SH", "Щ": "SHCH", "Ъ": "", "Ы": "Y", "Ь": "",
    "Э": "E", "Ю": "YU", "Я": "YA",
}

# Исключения: там, где транслит НЕ совпадает с общепринятым эквивалентом
TRANSLITERATION_OVERRIDES: dict[str, str] = {
    "АО": "JSC",
    "ПАО": "PJSC",
    "ЗАО": "CJSC",
    "ООО": "LLC",
    "ИП": "IE",
    "ТУ": "TS",
    "ПФР": "SFR",
    "ФСС": "SFR",
    "ФОМС": "MHIF",
    "ИНН": "INN",
    "ОГРН": "OGRN",
    "КПП": "KPP",
    "ОКПО": "OKPO",
    "ОКТМО": "OKTMO",
    "СНИЛС": "SNILS",
    "ПТС": "PTS",
    "ПСМ": "PSM",
    "СТС": "STS",
}


# ---------------------------------------------------------------------------
# Регэкспы для автоматического обнаружения аббревиатур
# ---------------------------------------------------------------------------
# Кириллические аббревиатуры: 2+ заглавных, возможно с / и цифрами
_CYRILLIC_ACRONYM = re.compile(
    r"(?<![А-ЯЁA-Za-z0-9])"
    r"[А-ЯЁ]{2,}(?:/[А-ЯЁ]{2,})?"
    r"(?![А-ЯЁA-Za-z0-9])",
    re.UNICODE,
)

# Латинские аббревиатуры: 2+ заглавных, возможно с / и цифрами
_LATIN_ACRONYM = re.compile(
    r"(?<![A-Za-zА-ЯЁ0-9])"
    r"[A-Z]{2,}(?:/[A-Z]{2,})?"
    r"(?![A-Za-zА-ЯЁ0-9])",
)

# Смешанные буквенно-цифровые коды: 4679А2-10, КС-55713-5К-3, X6S5814T6N0000345
# Кириллица + латиница + цифры, минимум 4 символа, хотя бы одна буква
_ALNUM_CODE = re.compile(
    r"(?<![А-ЯЁA-Za-z0-9])"
    r"[А-ЯЁA-Z0-9]{2,}[\-./]?[А-ЯЁA-Z0-9]+[\-./]?[А-ЯЁA-Z0-9]*"
    r"(?![А-ЯЁA-Za-z0-9])",
    re.UNICODE,
)


# ---------------------------------------------------------------------------
# Защита: замена на маркеры
# ---------------------------------------------------------------------------
class AcronymShield:
    """Изолирует аббревиатуры от модели на время перевода.

    Использование::

        shield = AcronymShield()
        shielded_text = shield.apply("ПТС/ПСМ: 164301026722800")
        # ... модель переводит shielded_text ...
        restored = shield.restore(translated_text)
        # restored содержит ПТС/ПСМ и 164301026722800 в исходном виде

    Маркер — «невидимый» для модели набор символов, который она
    переносит без изменений (проверено на Hy-MT2, Qwen, Gemma).
    """

    # Маркер, который модель гарантированно сохраняет как XML-тег (как и <c1/>, <t1>)
    TEMPLATE = "<a{n}/>"

    @staticmethod
    def _marker_pattern(n: int) -> re.Pattern:
        return re.compile(
            rf"</?[aаAА]{n}\s*/?>|"
            rf"(?<!\w)[aаAА]{n}\s*/|"
            rf"\[\s*[aаAА]{n}\s*\]|"
            rf"\(\s*[aаAА]{n}\s*\)|"
            rf"(?:\u2063|\[|<|\()?LIT{n}(?:\u2063|\]|>|/|\))?",
            re.IGNORECASE,
        )

    def __init__(self, protect_codes: bool = True, protect_acronyms: bool = True):
        self.protect_codes = protect_codes
        self.protect_acronyms = protect_acronyms
        self._items: dict[int, str] = {}
        self._counter = 0

    # ------------------------------------------------------------------
    def apply(self, text: str) -> str:
        """Заменяет защищённые элементы на маркеры."""
        self._items.clear()
        self._counter = 0

        if self.protect_acronyms:
            text = self._replace_acronyms(text)

        if self.protect_codes:
            text = self._replace_codes(text)

        return text

    def _replace_acronyms(self, text: str) -> str:
        """Защита «жёсткого» списка аббревиатур."""
        # Сортируем по длине (сначала длинные, чтобы ПТС/ПСМ сработал
        # раньше ПТС и ПСМ по отдельности)
        for acronym in sorted(PROTECTED_ACRONYMS, key=len, reverse=True):
            pattern = re.compile(
                rf"(?<![А-ЯЁA-Za-z0-9]){re.escape(acronym)}"
                rf"(?![А-ЯЁA-Za-z0-9])",
                re.UNICODE,
            )
            text = pattern.sub(
                lambda m: self._make_marker(m.group()),
                text,
            )
        return text

    def _replace_codes(self, text: str) -> str:
        """Защита буквенно-цифровых кодов (4679А2-10, X6S...)."""
        def replacer(match: re.Match) -> str:
            word = match.group()
            # Пропускаем обычные слова и числа
            if word.isdigit() and len(word) < 6:
                return word
            if word.isalpha() and word.islower():
                return word
            # Требуем хотя бы одну цифру ИЛИ заглавную
            if not (any(c.isdigit() for c in word) or
                    any(c.isupper() for c in word)):
                return word
            return self._make_marker(word)

        return _ALNUM_CODE.sub(replacer, text)

    def _make_marker(self, original: str) -> str:
        marker = self.TEMPLATE.format(n=self._counter)
        self._items[self._counter] = original
        self._counter += 1
        return marker

    # ------------------------------------------------------------------
    def restore(self, text: str, transliterate_unknown: bool = False, target_lang: str = "") -> str:
        """Восстанавливает оригиналы из маркеров.

        Если ``transliterate_unknown=True`` или ``target_lang in ('en', 'eng')``,
        кириллические аббревиатуры заменяются переводом/транслитом.
        """
        is_en = (target_lang.lower() in ("en", "eng", "english")) or transliterate_unknown
        dropped = []
        for n, original in self._items.items():
            pattern = self._marker_pattern(n)
            replacement = (
                TRANSLITERATION_OVERRIDES.get(original, transliterate(original))
                if is_en and (_is_cyrillic(original) or original in TRANSLITERATION_OVERRIDES)
                else original
            )
            if pattern.search(text):
                text = pattern.sub(replacement, text)
            else:
                dropped.append((n, original, replacement))

        # Восстановление маркеров, если модель их опустила:
        for n, original, replacement in dropped:
            log.warning("acronym marker dropped by model: a%d (%r), recovering as %r", n, original, replacement)
            if replacement not in text:
                text = f"{text} {replacement}".strip()

        # Окончательная зачистка любых оставшихся маркеров
        text = re.sub(r"</?[aаAА]\d+\s*/?>|(?<!\w)[aаAА]\d+\s*/|(?:\u2063|\[|<|\()?LIT\d+(?:\u2063|\]|>|/|\))?", "", text)
        return text

    # ------------------------------------------------------------------
    def missing(self, text: str) -> list[str]:
        """Список оригиналов, чьи маркеры не найдены в тексте."""
        lost = []
        for n, original in self._items.items():
            pattern = self._marker_pattern(n)
            if not pattern.search(text):
                lost.append(original)
        return lost


# ---------------------------------------------------------------------------
# Транслитерация
# ---------------------------------------------------------------------------
def transliterate(text: str) -> str:
    """Кириллица → латиница по ГОСТ 7.79-2000 (система Б)."""
    # Сначала проверяем override
    if text in TRANSLITERATION_OVERRIDES:
        return TRANSLITERATION_OVERRIDES[text]

    # Транслитерируем посимвольно, сохраняя регистр
    result: list[str] = []
    for ch in text:
        if ch in CYRILLIC_TRANSLIT:
            result.append(CYRILLIC_TRANSLIT[ch])
        elif ch.lower() in CYRILLIC_TRANSLIT:
            # Строчная — та же транслитерация, но в нижнем регистре
            result.append(CYRILLIC_TRANSLIT[ch.lower()].lower())
        else:
            result.append(ch)   # латиница, цифры, дефисы — как есть
    return "".join(result)


def _is_cyrillic(text: str) -> bool:
    """True, если в тексте есть хотя бы одна кириллическая буква."""
    return any("\u0400" <= ch <= "\u04FF" for ch in text)


# ---------------------------------------------------------------------------
# Аудит: поиск потерянных аббревиатур в переводе
# ---------------------------------------------------------------------------
def audit_acronyms(source: str, translated: str) -> list[dict]:
    """Находит аббревиатуры источника, которых нет в переводе.

    Возвращает список словарей:
        {"text": "ПТС", "kind": "missing", "detail": "..."}
        {"text": "VIN", "kind": "added",   "detail": "..."}
    """
    issues: list[dict] = []

    src_acronyms = _extract_acronyms(source)
    tgt_acronyms = _extract_acronyms(translated)

    for acr in src_acronyms:
        # Проверяем: присутствует оригинал ИЛИ транслит
        translit = transliterate(acr)
        if acr in translated or translit in translated:
            continue
        issues.append({
            "text": acr,
            "kind": "missing",
            "detail": f"abbreviation '{acr}' (or transliteration '{translit}') "
                      f"missing from translation",
        })

    for acr in tgt_acronyms:
        if acr in source:
            continue
        # Игнорируем общеизвестные латинские аббревиатуры
        if acr in {"OK", "ID", "PDF", "DOC", "URL", "API", "HTTP"}:
            continue
        issues.append({
            "text": acr,
            "kind": "added",
            "detail": f"abbreviation '{acr}' appears in translation "
                      f"but not in source",
        })

    return issues


def _extract_acronyms(text: str) -> set[str]:
    """Все аббревиатуры из текста (кириллические + латинские)."""
    found: set[str] = set()
    found.update(_CYRILLIC_ACRONYM.findall(text))
    found.update(_LATIN_ACRONYM.findall(text))
    # Исключаем общеизвестные латинские
    found -= {"OK", "ID", "PDF", "DOC", "URL", "API", "HTTP", "HTML"}
    return found


def audit_mixed_script(text: str) -> list[dict]:
    """Находит буквенно-цифровые коды со смешанным алфавитом.

    Пример: 4679А2-10 (кириллическая А + латинские цифры) —
    признак ошибки в исходном PDF или в OCR.
    """
    issues: list[dict] = []
    for match in _ALNUM_CODE.finditer(text):
        word = match.group()
        has_cyr = _is_cyrillic(word)
        has_lat = any("A" <= ch <= "z" for ch in word)
        if has_cyr and has_lat:
            issues.append({
                "text": word,
                "kind": "mixed_script",
                "detail": f"mixed Cyrillic and Latin in '{word}' — "
                          f"likely a data-entry or OCR error",
            })
    return issues