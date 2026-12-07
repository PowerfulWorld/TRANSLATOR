"""Prompt construction and output cleanup.

The model must return the translation and nothing else: no preamble, no
"Here is the translation", no commentary.  That is enforced from three sides -
an explicit system instruction, delimited input blocks the model learns to echo
the shape of, and a post-processing pass that strips whatever leaks through.
"""
from __future__ import annotations

import re

LANG_NAMES = {
    "ru": {"en": "Russian", "ru": "русского"},
    "en": {"en": "English", "ru": "английского"},
}
LANG_EN = {"ru": "Russian", "en": "English"}

TEXT_OPEN = "<<<TEXT>>>"
TEXT_CLOSE = "<<<END>>>"

SUPPORTED_STYLES = {
    "legal": {
        "id": "legal",
        "name_ru": "Юридический / Деловой",
        "name_en": "Legal / Contracts",
        "description": "Договоры, залоги, соглашения, нормативные акты, строгое падежное управление",
    },
    "technical": {
        "id": "technical",
        "name_ru": "Технический / IT",
        "name_en": "Technical / IT",
        "description": "Спецификации, чертежи, руководства, точная терминология",
    },
    "business": {
        "id": "business",
        "name_ru": "Бизнес / Презентации",
        "name_en": "Business / Presentations",
        "description": "Презентации, питчи, отчеты, корпоративная переписка",
    },
    "general": {
        "id": "general",
        "name_ru": "Общий / Естественный",
        "name_en": "General / Fluent",
        "description": "Живой естественный язык, художественные и общие тексты",
    },
}

STYLE_INSTRUCTIONS = {
    "legal": {
        "en": (
            "Legal & Regulatory Register: Translate into formal, authoritative legal English "
            "using established Anglo-American contract and transactional conventions. "
            "Use precise legal terminology (e.g., 'Pledgee', 'Pledgor', 'Security Interest', "
            "'Representations and Warranties', 'hereunder', 'pursuant to'). Translate Russian "
            "complex nominal chains into standard contractual formulations without losing legal force."
        ),
        "ru": (
            "Юридический стиль: Переводите на строгий юридический и официально-деловой русский язык "
            "договоров, залогов, соглашений и нормативных актов РФ. "
            "Строго соблюдайте падежное управление и правильные предлоги (например: "
            "«согласно чему [Дат. п.]», «в целях чего [Род. п.]», «в соответствии с чем [Тв. п.]», "
            "«в отношении чего [Род. п.]»). Используйте канонические правовые термины: "
            "«Залогодатель», «Залогодержатель», «Обеспечение исполнения обязательств», «Настоящий Договор». "
            "Никаких разговорных выражений, дословных калек и потерянных падежей."
        ),
        "generic": (
            "Legal style: Use precise legal register, standard statutory and contract drafting "
            "conventions, and strict grammatical case governance."
        ),
    },
    "technical": {
        "en": (
            "Technical & Engineering Register: Translate into clear, unambiguous technical English. "
            "Use established engineering, architectural, manufacturing and IT terminology. "
            "Maintain exact units of measure, standard acronyms, and concise phrasing suited for "
            "specifications, technical sheets, and operational manuals."
        ),
        "ru": (
            "Технический стиль: Переводите на точный инженерно-технический русский язык. "
            "Используйте устоявшуюся терминологию стандартов (ГОСТ, ISO, СНиП), технической документации "
            "и IT. Сохраняйте однозначность понятий, единицы измерений и техническую точность "
            "без громоздких и неестественных конструкций."
        ),
        "generic": (
            "Technical style: Use clear technical terminology, exact units, and unambiguous instructions."
        ),
    },
    "business": {
        "en": (
            "Business & Presentation Register: Translate into modern corporate and commercial English. "
            "Keep phrasing fluent, persuasive, crisp and impactful, suited for executive presentations, "
            "pitch decks, strategic reports, and business correspondence. Avoid stilted or bureaucratic phrasing."
        ),
        "ru": (
            "Бизнес / Корпоративный стиль: Переводите на современный деловой русский язык, "
            "принятый в корпоративной среде и презентациях. Формулировки должны быть ёмкими, лаконичными "
            "и убедительными. Избегайте канцеляризмов и тяжеловесных оборотов."
        ),
        "generic": (
            "Business style: Fluent, impactful, and concise corporate register."
        ),
    },
    "general": {
        "en": (
            "General & Fluent Register: Translate sense-for-sense into natural, idiomatic, and elegant "
            "English prose. Prioritize readability, smooth sentence cadence, and accurate cultural nuance "
            "over literal word-for-word translation."
        ),
        "ru": (
            "Общий / Литературный стиль: Переводите на живой, грамотный и естественный русский язык. "
            "Передавайте полный смысл и оттенки мысли автора, избегая механических пословных калек. "
            "Соблюдайте чистоту стиля и естественный ритм русской речи."
        ),
        "generic": (
            "General style: Natural, fluent, sense-for-sense translation."
        ),
    },
}

SYSTEM_TEMPLATE_RU_EN = """You are an expert bilingual Russian to English translator.

Core Translation Principles:
1. SENSE-FOR-SENSE: Translate the true meaning, nuance and intent naturally into professional English. \
NEVER translate literally word-for-word into wooden or broken phrasing. Rephrase awkward Russian \
chains of genitives into natural Anglo-American syntax.
2. COMPLETE TRANSLATION: Reply with the translation ONLY. No preamble, no notes, no explanations, \
no quotation marks around the result, no repetition of the source. Never summarise, never omit, \
never add content.
3. DATA & ENTITY FIDELITY: Reproduce numbers, dates, monetary amounts, units, article and clause \
references, document numbers and proper names exactly.

3a. Brand names, acronyms, and product terms:
    - Corporate registry requisites in Russian documents:
      «ОГРН» (Основной государственный регистрационный номер) translates as "OGRN" (or "PSRN").
      «ИНН» translates as "INN" (or "TIN").
      «КПП» translates as "KPP".
      «ОКПО» translates as "OKPO".
    - Company legal names: Transliterate Russian company names into Latin script (e.g. ООО «Альфа» → "Alpha" LLC, АО «Север» → JSC "Sever"). NEVER leave company names in raw Cyrillic script in the English translation.
    - Technical documentation abbreviations:
      «ИД» (исполнительная документация) translates as "as-built documentation".
      «ПД» (проектная документация) translates as "design documentation".
    - If you are 100% CERTAIN of the official English equivalent, translate it.
      Example: ИНН → INN (Taxpayer Identification Number).
    - If you are NOT certain, transliterate using the standard system AND keep
      the original in parentheses.
      Example: ПТС → PTS (ПТС); КМУ → KMU (КМУ).
    - If the abbreviation is a proper name or international standard already in
      Latin script, keep it as is.
      Example: VIN, PIN, ISO, API, MES.

3b. NEVER substitute one abbreviation for another. These pairs are DIFFERENT
    and are NOT interchangeable:
    - ПТС (vehicle registration certificate) ≠ VIN (identification number)
    - ПСМ (self-propelled machine passport) ≠ VIN
    - PIN ≠ VIN (different identifiers on the same vehicle)
    If in doubt, transliterate and duplicate in parentheses.

3c. Reproduce leading and trailing whitespace of the source exactly, including
    line breaks inside table cells.
4. Preserve the line structure: same number of line breaks, in the same places.
5. When a terminology table is supplied, its renderings override your own preference.
6. Keep the register of the document: authoritative, precise, natural, no colloquialisms.
7. Do not add any markup, HTML tags, XML tags or formatting that was not present in the source text."""

SYSTEM_TEMPLATE_EN_RU = """You are an expert bilingual English to Russian translator.

Core Translation Principles:
1. SENSE-FOR-SENSE: Translate the true meaning, nuance and intent into natural, idiomatic Russian. \
NEVER produce literal word-for-word calques that sound awkward or un-Russian.
2. STRICT GRAMMAR & CASE GOVERNANCE: Russian grammatical agreement must be flawless. Strictly \
observe case government (падежное управление) and required prepositions: ensure nouns following \
verbs and prepositions take their grammatically mandatory cases and inflections (e.g., «в соответствии \
с чем [Тв. п.]», «согласно чему [Дат. п.]», «в целях чего [Род. п.]», «в отношении кого/чего [Род. п.]»). \
Never omit, confuse or truncate case endings.
3. COMPLETE TRANSLATION: Reply with the translation ONLY. No preamble, no notes, no explanations, \
no quotation marks around the result, no repetition of the source. Never summarise, never omit, \
never add content.
4. DATA & ENTITY FIDELITY: Reproduce numbers, dates, monetary amounts, units, article and clause \
references, document numbers and proper names exactly.

4a. Abbreviations and acronyms: apply three rules in order.
    - If there is an established Russian official, legal or corporate equivalent, translate it.
      Example: VAT → НДС; LLC → ООО; JSC → АО; CEO → генеральный директор.
    - If the abbreviation is an international technical standard, protocol, or equipment code
      in Latin script (e.g. ISO, DIN, API, USB, VIN, PIN), preserve it in Latin script.
    - Proper corporate brand names and registered trademarks in Latin script should be kept as in the source.

4b. NEVER substitute one abbreviation for another. These pairs are DIFFERENT
    and are NOT interchangeable:
    - PIN ≠ VIN (different vehicle or machinery identifiers)
    - Keep serial numbers, chassis numbers, and equipment codes verbatim.

4c. Reproduce leading and trailing whitespace of the source exactly, including
    line breaks inside table cells.
5. Preserve the line structure: same number of line breaks, in the same places.
6. When a terminology table is supplied, its renderings override your own preference.
7. Keep the register of the document: authoritative, precise, natural, no colloquialisms.
8. Do not add any markup, HTML tags, XML tags or formatting that was not present in the source text."""

SYSTEM_TEMPLATE_GENERIC = """You are an expert professional {src} to {tgt} translator.

Core Translation Principles:
1. SENSE-FOR-SENSE: Translate the true meaning, nuance and intent naturally and idiomatically into \
the target language. NEVER translate literally word-for-word into unnatural or clumsy phrasing.
2. STRICT GRAMMATICAL AGREEMENT: Maintain flawless target language grammar, syntax, cases and prepositions.
3. COMPLETE TRANSLATION: Reply with the translation ONLY. No preamble, no notes, no explanations, \
no quotation marks around the result, no repetition of the source. Never summarise, never omit, \
never add content.
4. DATA & ENTITY FIDELITY: Reproduce numbers, dates, monetary amounts, units, article and clause \
references, document numbers and proper names exactly.
5. Preserve the line structure: same number of line breaks, in the same places.
6. When a terminology table is supplied, its renderings override your own preference.
7. Keep the register of the document: authoritative, precise, natural, no colloquialisms.
8. Do not add any markup, HTML tags, XML tags or formatting that was not present in the source text."""

SYSTEM_TEMPLATE = SYSTEM_TEMPLATE_RU_EN

STOP_SEQUENCES = [
    TEXT_CLOSE,
]

_WRAPPERS = [
    re.compile(r"^\s*(?:here (?:is|'s) the translation[:\-]?)\s*", re.I),
    re.compile(r"^\s*(?:translation[:\-])\s*", re.I),
    re.compile(r"^\s*(?:перевод[:\-])\s*", re.I),
    re.compile(r"^\s*(?:вот перевод[:\-]?)\s*", re.I),
    re.compile(r"^\s*перевод\s+текста\s+(?:,\s*находящегося\s+)?между\s+маркерами[^:\n]*[:\.\-]?\s*", re.I),
]

_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n?\s*```\s*$", re.S)


# ---------------------------------------------------------------------------
# Защита от случайного мусора.  Hy-MT2 не рассуждает, но на длинных
# документах иногда может «сорваться».  Эти регэкспы — страховка.
# ВАЖНО: определены ДО функций, которые их используют.
# ---------------------------------------------------------------------------

# Thinking-блоки (закрытые, незакрытые, одиночные теги).
_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"<think\b[^>]*>.*$", re.DOTALL | re.IGNORECASE)
_THINK_TAG = re.compile(r"</?think\b[^>]*>", re.IGNORECASE)

# Mistral-стиль [INST] / [/INST].
_INST_TAG = re.compile(r"\[/?INST\]", re.IGNORECASE)

# Reasoning-преамбулы без тегов: «Okay, the user wants...», «The specific term to change is...»
_REASONING_PREAMBLE = re.compile(
    r"^\s*(?:okay|ok|alright|sure|well|hmm|let me|i need to|i should|"
    r"the user wants|the user asked|the user wants me|first,? i|let's|"
    r"the specific term|the required term|the term to|to replace the|"
    r"in this sentence|in this context|here is the corrected|corrected text:?)\b"
    r".*?(?:\n\s*\n|\.\s+|\n)",
    re.I | re.S,
)

# Служебные токены чат-шаблонов (Qwen, GPT, Llama) — страховка.
_SERVICE_TOKEN = re.compile(
    r"<\|im_start\|>|<\|im_end\|>|<\|endoftext\|>|<\|eot_id\|>|<\|im\|>",
    re.IGNORECASE,
)

# Inline-теги и плейсхолдеры данных: <t1>...</t1>, <g1>...</g1>, <x1/>, <c1/>.
# _HAS_INLINE_TAG — проверяет наличие в источнике.
# _DANGLING_TAG — вырезает галлюцинации.
_HAS_INLINE_TAG = re.compile(r"<[txgcT\u0441\u0442]\d+\s*/?>", re.IGNORECASE)
_DANGLING_TAG = re.compile(r"</?[txgcT\u0441\u0442]\d+\s*/?>", re.IGNORECASE)

# Markdown-форматирование и HTML-теги, которые модель может вернуть при выделении исправлений.
_MD_BOLD_ASTERISK = re.compile(r"\*\*+(.*?)\*\*+")
_MD_ITALIC_ASTERISK = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_MD_BOLD_UNDERSCORE = re.compile(r"__(.*?)__")
_HTML_TAGS = re.compile(r"</?(?:strong|b|em|i|u|s|span|p|div|font|mark|small|sub|sup)\b[^>]*>", re.IGNORECASE)
_DANGLING_HTML = re.compile(r"</?(?:strong|b|em|i|u|span|p|div)\b[^>]*$", re.IGNORECASE)
_STRAY_ANGLE_WRAPPER = re.compile(r"<(?!/?(?:[txgcT\u0441\u0442]\d+)\s*/?>)([^>\n]{1,120})>", re.IGNORECASE)



# ---------------------------------------------------------------------------
# Основная функция перевода
# ---------------------------------------------------------------------------

def build_messages(
    text: str,
    src_lang: str,
    tgt_lang: str,
    context: str = "",
    glossary_lines: list[str] | None = None,
    kind: str = "body",
    *,
    style: str = "legal",
    doc_kind: str = "",
    doc_title: str = "",
    doc_subject: str = "",
    section: str = "",
) -> list[dict]:
    """Chat messages for one translation request.

    Правило про inline-теги добавляется в system prompt ТОЛЬКО если
    они действительно есть в источнике.  Hy-MT2 — как и любая LLM —
    склонна галлюцинировать разметку, если упомянуть её в инструкции.
    """
    src_name = LANG_EN.get(src_lang, src_lang)
    tgt_name = LANG_EN.get(tgt_lang, tgt_lang)

    # --- system prompt ---
    src_clean = (src_lang or "").lower().strip()
    tgt_clean = (tgt_lang or "").lower().strip()
    if src_clean in ("ru", "rus") and tgt_clean in ("en", "eng"):
        system = SYSTEM_TEMPLATE_RU_EN
    elif src_clean in ("en", "eng") and tgt_clean in ("ru", "rus"):
        system = SYSTEM_TEMPLATE_EN_RU
    else:
        system = SYSTEM_TEMPLATE_GENERIC.format(src=src_name, tgt=tgt_name)

    # Правило про теги — условно. Если в источнике нет тегов/плейсхолдеров,
    # модель не должна их выдумывать.
    if _HAS_INLINE_TAG.search(text):
        system += (
            "\n8. Keep every markup tag exactly as given (e.g. <t1>...</t1>, <c1/>, <x1/>). "
            "Tags wrap formatted words or mark data placeholders. Reproduce each tag once, "
            "in the exact same form, in place of or around the corresponding text."
        )

    # Контекст документа — если задан.
    if doc_kind or doc_title or doc_subject or section:
        ctx_lines = []
        if doc_kind:
            ctx_lines.append(f"- Document type: {doc_kind}")
        if doc_title:
            ctx_lines.append(f"- Document title: {doc_title}")
        if doc_subject:
            ctx_lines.append(f"- Subject / domain: {doc_subject}")
        if section:
            ctx_lines.append(f"- Current section: {section}")
        system += "\n\n# DOCUMENT CONTEXT\n" + "\n".join(ctx_lines)

    # Стиль перевода — выбор специализированных инструкций
    style_key = (style or "legal").lower().strip()
    if style_key in ("formal", "contract", "contracts", "law"):
        style_key = "legal"
    elif style_key in ("it", "eng", "engineering"):
        style_key = "technical"
    elif style_key in ("marketing", "presentation", "deck", "pitch"):
        style_key = "business"
    elif style_key in ("neutral", "fluent", "literary"):
        style_key = "general"

    instr_dict = STYLE_INSTRUCTIONS.get(style_key, STYLE_INSTRUCTIONS["legal"])
    if tgt_clean in ("ru", "rus"):
        style_instr = instr_dict.get("ru") or instr_dict.get("generic", "")
    elif tgt_clean in ("en", "eng"):
        style_instr = instr_dict.get("en") or instr_dict.get("generic", "")
    else:
        style_instr = instr_dict.get("generic", "")

    if style_instr:
        system += f"\n\n# TRANSLATION REGISTER & STYLE ({style_key.upper()})\n{style_instr}"

    # Презентации и слайды — строгое сохранение компактности и естественный корпоративный язык
    if kind in ("presentation", "slide") or doc_kind in ("presentation", "pptx", "slide"):
        system += (
            "\n\n# PRESENTATION / SLIDE RULES\n"
            "This text belongs to a presentation slide. Keep the translation crisp, punchy and compact. "
            "Never use lengthy verbose explanations. Preserve bullet-point brevity so that text fits cleanly "
            "inside slide shapes. Translate titles and headings as concise headline phrases.\n"
            "1. Corporate business & executive presentation style: phrasing must be natural, idiomatic, professional, and convincing.\n"
            "2. Russian Grammar & Style Conventions:\n"
            "   - Flawless gender and case agreement: «собственная модель» (not «собственный модель»), «перевод документов» (not «Перевод документы»).\n"
            "   - Authentic business terms: translate 'on-premise / on premises' as «периметр компании / локальный контур» (NEVER «внутри здания»).\n"
            "   - Financial terms: translate 'saving / savings / saves' in financial contexts as «экономия / сокращение расходов / экономит» (NEVER «сохранено» or «сохранение файла»).\n"
            "   - Horizons: translate '3-year horizon' as «3-летний горизонт планирования» (never all-caps '3-YEAR ГОРИЗОНТ').\n"
            "   - 'local LLM / local translator' -> «автономная / локальная языковая модель» (never «местный переводчик»)."
        )



    # Тип фрагмента — правило для изолированных элементов.
    if kind in ("table_cell", "heading", "header", "footer"):
        system += (
            f"\n\nNOTE: This fragment is a {kind.replace('_', ' ')} of a document: "
            "it may be a sentence fragment or a bare noun phrase. Translate it as "
            "such, do not turn it into a full sentence and do not add a full stop "
            "that is not in the source."
        )

    # --- user message ---
    parts: list[str] = []

    if context:
        parts.append(
            "<<<CONTEXT>>>\n" + context.strip() +
            "\n<<<END>>>\nThe block above is the preceding text, given for "
            "continuity. Do NOT translate it and do NOT include it in your answer.\n"
        )

    if glossary_lines:
        parts.append(
            "<<<TERMINOLOGY>>>\n" + "\n".join(glossary_lines) +
            "\n<<<END>>>\nUse exactly these renderings for these terms, "
            "inflected as the target grammar requires.\n"
        )

    # Направление перевода — с явным указанием языков и капсом.
    # Hy-MT2 лучше реагирует, когда язык выделен, а не «спрятан» в строке.
    parts.append(
        f"Translate the text between the markers from "
        f"{src_name.upper()} into {tgt_name.upper()}.\n"
        f"Source language: {src_name}.\n"
        f"Target language: {tgt_name}.\n"
        f"{TEXT_OPEN}\n{text}\n{TEXT_CLOSE}"
    )

    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(parts)},
    ]


def clean_output(raw: str, source: str = "") -> str:
    """Strip model chatter and restore the source's leading/trailing whitespace.

    Порядок зачисток:
      1. thinking-блоки (страховка — Hy-MT2 их не пишет);
      2. reasoning-преамбулы («Okay, the user wants...»);
      3. служебные токены чат-шаблонов (<|im_start|> и т.п.);
      4. inline-теги, которых НЕ было в источнике (галлюцинация разметки);
      5. маркеры <<<TEXT>>>, <<<CONTEXT>>>, <<<TERMINOLOGY>>>;
      6. обёртки «Here is the translation:», code fences;
      7. кавычки вокруг всего перевода.
    """
    text = raw or ""

    # 1. Thinking-блоки: закрытые, незакрытые, одиночные теги.
    text = _THINK_BLOCK.sub("", text)
    text = _THINK_OPEN.sub("", text)
    text = _THINK_TAG.sub("", text)

    # 2. Mistral-стиль [INST] и reasoning-преамбулы.
    text = _INST_TAG.sub("", text)
    text = _REASONING_PREAMBLE.sub("", text, count=1)

    # 3. Служебные токены чат-шаблонов (Qwen, GPT, Llama).
    text = _SERVICE_TOKEN.sub("", text)

    # 4. Inline-теги: убираем ВСЕ, если в источнике их не было,
    #    а также любые теги с буквами, отсутствующими в источнике (напр. <g1>).
    if source:
        src_tag_letters = set(re.findall(r"</?([a-zA-Z\u0440-\u044f\u0410-\u042f])\d+\s*/?>", source))
        if not src_tag_letters:
            text = _DANGLING_TAG.sub("", text)
        else:
            for tag_letter in set(re.findall(r"</?([a-zA-Z\u0440-\u044f\u0410-\u042f])\d+\s*/?>", text)):
                if tag_letter.lower() not in [s.lower() for s in src_tag_letters]:
                    text = re.sub(rf"</?{tag_letter}\d+\s*/?>", "", text, flags=re.IGNORECASE)
    else:
        text = _DANGLING_TAG.sub("", text)

    # 5. Маркеры <<<TEXT>>>, <<<CONTEXT>>>, <<<TERMINOLOGY>>>.
    for marker in (TEXT_OPEN, "<<<CONTEXT>>>", "<<<TERMINOLOGY>>>"):
        if marker in text:
            text = text.split(marker, 1)[1]
    for marker in (TEXT_CLOSE, "<<<"):
        idx = text.find(marker)
        if idx != -1:
            text = text[:idx]

    # 6. Code fences и обёртки.
    fence = _FENCE.match(text)
    if fence:
        text = fence.group(1)

    for pattern in _WRAPPERS:
        text = pattern.sub("", text)

    # 7. Зачистка HTML-тегов, Markdown-разметки (**, *, __) и псевдо-тегов.
    # Модель иногда пытается «подсветить» исправления или термины.
    text = _HTML_TAGS.sub("", text)
    text = _DANGLING_HTML.sub("", text)

    # Разворачиваем теги в угловых скобках, не являющиеся служебными inline-плейсхолдерами (<t1>, <g1>, <x1/>).
    # Например: <сохранено> -> сохранено, <critical assets> -> critical assets.
    text = _STRAY_ANGLE_WRAPPER.sub(r"\1", text)

    # Снимаем жирный и курсивный markdown (**слово** -> слово, *слово* -> слово, __слово__ -> слово).
    text = _MD_BOLD_ASTERISK.sub(r"\1", text)
    text = _MD_BOLD_UNDERSCORE.sub(r"\1", text)
    text = _MD_ITALIC_ASTERISK.sub(r"\1", text)
    if "**" in text:
        text = text.replace("**", "")
    if "__" in text:
        text = text.replace("__", "")

    # 8. Кавычки вокруг всего перевода.
    text = text.strip("\n")
    stripped = text.strip()
    if len(stripped) > 1 and stripped[0] in "\"'«“" and stripped[-1] in "\"'»”":
        inner = stripped[1:-1]
        if inner.strip() and stripped[0] not in inner and stripped[-1] not in inner:
            text = inner

    # 9. Подавление мета-ответов модели на шум («There is no relevant text to translate»)
    if re.search(r"\bthere is no (?:relevant )?text to translate\b", text, re.I) or \
       re.search(r"\bno translat(?:able|ion)\b", text, re.I) or \
       re.search(r"\bthe provided text (?:does not contain|has no)\b", text, re.I):
        return ""

    # 10. Удаление любых случайно оставшихся служебных маркеров литералов/аббревиатур
    text = re.sub(r"(?:\u2063|\[|<|\()?LIT\d+(?:\u2063|\]|>|/|\))?", "", text)
    if not source or "<c" not in source.lower():
        text = re.sub(r"</?[cсCС]\d+\s*/?>", "", text)

    # Восстановить пробелы источника.
    if source:
        lead = source[: len(source) - len(source.lstrip())]
        trail = source[len(source.rstrip()):]
        text = lead + text.strip() + trail
    return text



# ---------------------------------------------------------------------------
# DeepL-style alternatives
# ---------------------------------------------------------------------------

ALTERNATIVES_SYSTEM = """You are a bilingual terminology assistant. \
Given a source sentence, its translation and one selected fragment of that translation, \
you propose alternative renderings for that fragment only.

Reply with a bare JSON array of strings, nothing else. \
Between 3 and 6 items, ordered best first, no duplicates, no explanations. \
Every item must be a drop-in replacement for the selected fragment: same part of speech, \
same grammatical role, no surrounding words."""


def build_alternatives_messages(
    source_sentence: str, translated_sentence: str, selection: str,
    src_lang: str, tgt_lang: str, glossary_lines: list[str] | None = None,
) -> list[dict]:
    user = (
        f"Source ({LANG_EN.get(src_lang, src_lang)}): {source_sentence}\n"
        f"Translation ({LANG_EN.get(tgt_lang, tgt_lang)}): {translated_sentence}\n"
        f"Selected fragment: {selection}\n"
    )
    if glossary_lines:
        user += "Preferred terminology:\n" + "\n".join(glossary_lines) + "\n"
    user += "\nJSON array of alternative renderings for the selected fragment:"
    return [
        {"role": "system", "content": ALTERNATIVES_SYSTEM},
        {"role": "user", "content": user},
    ]


REFINE_SYSTEM = """You rewrite one sentence of a translation so that a chosen wording fits.

Rules:
1. Reply with the rewritten sentence ONLY - no notes, no quotes, no alternatives.
2. The chosen wording must appear in your sentence, inflected as the grammar requires.
3. Change only what the substitution forces: agreement, word order, articles, prepositions.
4. Keep the meaning of the source sentence and every number, name and markup tag."""


def build_refine_messages(
    source_sentence: str, translated_sentence: str, selection: str, replacement: str,
    src_lang: str, tgt_lang: str,
) -> list[dict]:
    user = (
        f"Source ({LANG_EN.get(src_lang, src_lang)}): {source_sentence}\n"
        f"Current translation: {translated_sentence}\n"
        f"Replace the fragment \"{selection}\" with \"{replacement}\".\n"
        f"{TEXT_OPEN}\nRewritten sentence:"
    )
    return [
        {"role": "system", "content": REFINE_SYSTEM},
        {"role": "user", "content": user},
    ]


REPAIR_SYSTEM = """You correct terminology in an existing translation.

Reply with the corrected text ONLY. Change nothing except the listed terms and the words \
whose grammar the change forces. Keep every markup tag exactly as it is.

CRITICAL FORMATTING RULES:
1. Do NOT highlight, wrap, or emphasize replaced terms with asterisks (**term**), \
underscores (__term__), quotes ("term"), angle brackets (<term>), or HTML tags (<strong>term</strong>).
2. The output must be pure plain text without any highlight markup.
3. Maintain natural target-language grammar and correct case inflections."""



def build_repair_messages(
    translated: str, replacements: list[tuple[str, str]], src_lang: str, tgt_lang: str,
) -> list[dict]:
    pairs = "\n".join(f'"{src}" must be rendered as "{tgt}"' for src, tgt in replacements)
    user = (
        f"The translation below must use the required terminology:\n{pairs}\n\n"
        f"{TEXT_OPEN}\n{translated}\n{TEXT_CLOSE}\n\nCorrected text:"
    )
    return [
        {"role": "system", "content": REPAIR_SYSTEM},
        {"role": "user", "content": user},
    ]