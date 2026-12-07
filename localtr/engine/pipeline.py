"""Translation orchestration: glossary -> chunking -> model -> validation.

This is the single place that knows how a piece of text becomes a translated
piece of text.  Every document handler feeds it plain strings (with inline
markup tags) and gets strings back, so DOCX, PDF, HTML, ODT and TXT all share
exactly one translation path - and one set of bugs to fix.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import acronyms as acronyms_mod
from . import inline as inline_mod
from . import literals
from . import prompt as prompt_mod
from . import verification as verification_mod
from .backends.base import Backend, GenerationParams, ModelNotLoaded
from .chunker import build_chunks, estimate_tokens, join_chunks
from .glossary import Glossary, Match

log = logging.getLogger("pipeline")

_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
ProgressCb = Callable[[int, int, str], None]


@dataclass
class TextItem:
    """One unit of text to translate, as produced by a document handler."""

    text: str
    kind: str = "body"
    context: str = ""
    key: str | None = None          # handler-side identifier, echoed back untouched
    doc_kind: str = ""
    style: str = ""
    page: int = 1


@dataclass
class Stats:
    requests: int = 0
    cache_hits: int = 0
    skipped: int = 0
    tag_repairs: int = 0
    glossary_repairs: int = 0
    literals_protected: int = 0
    literals_recovered: int = 0
    acronyms_protected: int = 0       # NEW: сколько аббревиатур защищено
    acronyms_recovered: int = 0       # NEW: сколько восстановлено
    acronyms_lost: int = 0            # NEW: сколько потеряно моделью
    errors: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def bump(self, field_name: str, amount: int = 1) -> None:
        with self._lock:
            setattr(self, field_name, getattr(self, field_name) + amount)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


class Translator:
    """Turns text into translated text using a backend, glossary and config."""

    def __init__(self, backend: Backend, config=None, glossary: Glossary | None = None):
        from ..config import get_config
        from .glossary import get_glossary

        self.backend = backend
        self.config = config or get_config()
        self.glossary = glossary if glossary is not None else get_glossary()
        self._cache: dict[tuple, str] = {}
        self._cache_lock = threading.Lock()
        self.stats = Stats()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def translate_text(
        self,
        text: str,
        src_lang: str | None = None,
        tgt_lang: str | None = None,
        use_glossary: bool | None = None,
        kind: str = "body",
        context: str = "",
        progress: ProgressCb | None = None,
        doc_kind: str = "",
        style: str | None = None,
    ) -> str:
        """Translate one string, chunking it if it is long."""
        src_lang = src_lang or self.config.get("translation.source_lang", "ru")
        tgt_lang = tgt_lang or self.config.get("translation.target_lang", "en")
        style = style or self.config.get("translation.style", "legal")
        if use_glossary is None:
            use_glossary = bool(self.config.get("glossary.enabled", True))

        if not self._translatable(text):
            self.stats.bump("skipped")
            return text

        target = int(self.config.get("translation.chunk_target_tokens", 500))
        maximum = int(self.config.get("translation.chunk_max_tokens", 900))
        if estimate_tokens(text) <= maximum:
            return self._translate_one(text, src_lang, tgt_lang, use_glossary, kind, context, doc_kind=doc_kind, style=style)

        chunks = build_chunks(
            text,
            target_tokens=target,
            max_tokens=maximum,
            context_sentences=int(self.config.get("translation.context_sentences", 2)),
        )
        out: list[str] = []
        for i, chunk in enumerate(chunks):
            chunk_context = chunk.context or (context if i == 0 else "")
            out.append(
                self._translate_one(chunk.text, src_lang, tgt_lang, use_glossary, kind, chunk_context, doc_kind=doc_kind, style=style)
            )
            if progress:
                progress(i + 1, len(chunks), "chunk")
        return join_chunks(out)

    def translate_items(
        self,
        items: Sequence[TextItem],
        src_lang: str | None = None,
        tgt_lang: str | None = None,
        use_glossary: bool | None = None,
        progress: ProgressCb | None = None,
        cancelled: Callable[[], bool] | None = None,
        style: str | None = None,
    ) -> list[str]:
        """Translate many items, keeping order.

        Worker threads overlap glossary matching, cache lookups and the
        no-letters short circuit; the model call itself serialises inside the
        backend, which is how the GPU runs them anyway.
        """
        src_lang = src_lang or self.config.get("translation.source_lang", "ru")
        tgt_lang = tgt_lang or self.config.get("translation.target_lang", "en")
        style = style or self.config.get("translation.style", "legal")
        if use_glossary is None:
            use_glossary = bool(self.config.get("glossary.enabled", True))

        results: list[str] = [""] * len(items)
        total = len(items)
        done = threading.Semaphore(0)
        counter = {"n": 0}
        counter_lock = threading.Lock()

        def work(index: int, item: TextItem) -> None:
            try:
                if cancelled and cancelled():
                    results[index] = item.text
                    return
                item_style = item.style or style
                results[index] = self.translate_text(
                    item.text, src_lang, tgt_lang, use_glossary, item.kind, item.context,
                    doc_kind=item.doc_kind, style=item_style,
                )
            except ModelNotLoaded:
                raise
            except Exception as exc:
                self.stats.bump("errors")
                log.exception("segment %s failed: %s", item.key or index, exc)
                results[index] = item.text          # keep the source rather than lose content
            finally:
                with counter_lock:
                    counter["n"] += 1
                    current = counter["n"]
                if progress:
                    try:
                        progress(current, total, item)
                    except Exception:
                        pass
                done.release()

        workers = max(1, int(self.config.get("translation.pipeline_workers", 4)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tr") as pool:
            for index, item in enumerate(items):
                pool.submit(work, index, item)
        return results

    # ------------------------------------------------------------------
    # DeepL-style alternatives
    # ------------------------------------------------------------------
    def alternatives(
        self, source_sentence: str, translated_sentence: str, selection: str,
        src_lang: str, tgt_lang: str, use_glossary: bool = True,
    ) -> list[str]:
        lines = []
        if use_glossary:
            matches = self._glossary_matches(selection or source_sentence, src_lang, tgt_lang)
            lines = Glossary.prompt_lines(matches)
        messages = prompt_mod.build_alternatives_messages(
            source_sentence, translated_sentence, selection, src_lang, tgt_lang, lines
        )
        raw = self.backend.complete(
            messages,
            GenerationParams(
                temperature=max(0.35, float(self.config.get("translation.temperature", 0.1))),
                top_p=0.95, top_k=60, repeat_penalty=1.0, max_tokens=256,
            ),
        )
        variants = _parse_json_list(raw)
        out: list[str] = []
        for variant in variants:
            variant = variant.strip().strip('"').strip()
            if variant and variant not in out:
                out.append(variant)
        if selection and selection in out:
            out.remove(selection)
            out.insert(0, selection)
        return out[:6]

    def refine(
        self, source_sentence: str, translated_sentence: str, selection: str,
        replacement: str, src_lang: str, tgt_lang: str,
    ) -> str:
        """Re-flow a sentence after the user picked a different rendering."""
        messages = prompt_mod.build_refine_messages(
            source_sentence, translated_sentence, selection, replacement, src_lang, tgt_lang
        )
        raw = self.backend.complete(
            messages,
            GenerationParams(
                temperature=float(self.config.get("translation.temperature", 0.1)),
                top_p=0.9, top_k=40, repeat_penalty=1.0,
                max_tokens=max(96, int(estimate_tokens(translated_sentence) * 2.2)),
                stop=tuple(prompt_mod.STOP_SEQUENCES),
            ),
        )
        text = prompt_mod.clean_output(raw)
        if replacement and replacement.lower() not in text.lower():
            # model ignored the substitution - fall back to a literal swap
            text = translated_sentence.replace(selection, replacement)
        return text.strip()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @staticmethod
    def _translatable(text: str) -> bool:
        """Skip whitespace, numbers, punctuation - no model call can improve them."""
        stripped = inline_mod.strip_tags(text)
        return bool(stripped.strip()) and bool(_HAS_LETTER.search(stripped))

    def _glossary_matches(self, text: str, src_lang: str, tgt_lang: str) -> list[Match]:
        if not self.glossary:
            return []
        try:
            return self.glossary.find_in(
                text, src_lang, tgt_lang,
                morphology=bool(self.config.get("glossary.match_morphology", True)),
                bidirectional=bool(self.config.get("glossary.bidirectional", True)),
            )
        except Exception as exc:
            log.warning("glossary lookup failed: %s", exc)
            return []

    def _cache_key(
        self, text: str, src: str, tgt: str, use_glossary: bool, kind: str, doc_kind: str = "", style: str = "",
    ) -> tuple:
        return (text, src, tgt, use_glossary, kind, doc_kind, style)

    def _translate_one(
        self, text: str, src_lang: str, tgt_lang: str, use_glossary: bool,
        kind: str, context: str, doc_kind: str = "", style: str = "",
    ) -> str:
        if not self._translatable(text):
            self.stats.bump("skipped")
            return text

        caching = bool(self.config.get("translation.cache_translations", True))
        key = self._cache_key(text, src_lang, tgt_lang, use_glossary, kind, doc_kind, style)
        if caching:
            with self._cache_lock:
                hit = self._cache.get(key)
            if hit is not None:
                if "LIT" in hit:
                    hit = re.sub(r"(?:\u2063|\[|<|\()?LIT\d+(?:\u2063|\]|>|/|\))?", "", hit)
                self.stats.bump("cache_hits")
                return hit

        # ---- 1. literals: коды, VIN-номера, длинные идентификаторы --------
        source = text
        codes: dict[int, str] = {}
        if bool(self.config.get("translation.protect_literals", True)):
            source, codes = literals.protect(text)
            if codes and not self._translatable(literals.MARKER.sub(" ", source)):
                # Nothing but codes - a table cell holding only "БП-002151".
                self.stats.bump("skipped")
                self.stats.bump("literals_protected", len(codes))
                return text
            self.stats.bump("literals_protected", len(codes))

        # ---- 2. acronyms: жёсткая защита аббревиатур ---------------------
        # PIN, VIN, ПТС, ПСМ и т.п. заменяются на маркеры ДО модели и
        # восстанавливаются ПОСЛЕ.  Hy-MT2 не может заменить PIN на VIN,
        # потому что не видит слово PIN.
        shield: acronyms_mod.AcronymShield | None = None
        if bool(self.config.get("translation.protect_acronyms", True)):
            shield = acronyms_mod.AcronymShield(
                protect_codes=False,        # коды уже защищены в шаге 1
                protect_acronyms=True,
            )
            source = shield.apply(source)
            if shield._counter:
                self.stats.bump("acronyms_protected", shield._counter)

        # ---- 3. glossary ------------------------------------------------
        mode = str(self.config.get("glossary.mode", "hybrid")).lower()
        matches = self._glossary_matches(source, src_lang, tgt_lang) if use_glossary else []
        glossary_lines = Glossary.prompt_lines(matches) if (matches and mode in ("prompt", "hybrid")) else []

        payload = source
        placeholders: dict[int, object] = {}
        if matches and mode == "placeholder":
            payload, placeholders = self.glossary.protect(source, matches)

        # ---- 4. модель --------------------------------------------------
        translated = self._request(
            payload, src_lang, tgt_lang, context, glossary_lines, kind, doc_kind=doc_kind, style=style,
        )

        if placeholders:
            translated = Glossary.restore(translated, placeholders)

        translated = self._enforce_tags(payload, translated, src_lang, tgt_lang, context,
                                        glossary_lines, kind, doc_kind=doc_kind, style=style)

        if matches and mode == "hybrid":
            translated = self._enforce_glossary(translated, matches, src_lang, tgt_lang)

        # ---- 5. восстановление аббревиатур ------------------------------
        if shield is not None:
            lost = shield.missing(translated)
            if lost:
                self.stats.bump("acronyms_lost", len(lost))
                log.warning(
                    "model dropped %d acronym marker(s): %s",
                    len(lost), lost,
                )
            transliterate_unknown = bool(tgt_lang and tgt_lang.lower() in ("en", "eng", "english"))
            translated = shield.restore(translated, transliterate_unknown=transliterate_unknown, target_lang=tgt_lang)

        # ---- 6. восстановление literals ---------------------------------
        if codes:
            translated = literals.restore(translated, codes)
            dropped = [i for i, code in codes.items() if code not in translated]
            if dropped:
                self.stats.bump("literals_recovered", len(dropped))
                log.warning("model dropped %d literal marker(s): %s",
                            len(dropped), [codes[i] for i in dropped])
                translated = literals.append_missing(translated, codes, dropped)

        # ---- 7. финальная многоэтапная верификация и зачистка -----------
        translated, v_warnings = verification_mod.verify_and_heal_pipeline(
            text, translated, src_lang, tgt_lang,
            translate_term_cb=lambda t: self.translate_text(t, src_lang, tgt_lang, kind="term", use_glossary=False, style=style),
        )
        if v_warnings:
            for w in v_warnings:
                log.warning("verification warning: %s for %r", w, text[:50])

        translated = prompt_mod.clean_output(translated, source=text)

        # Страховка от пустой строки: никогда не затирать непустой исходный фрагмент!
        if not translated.strip() and text.strip():
            log.warning("model returned empty translation for %r - falling back to source", text)
            translated = text

        if caching:
            with self._cache_lock:
                self._cache[key] = translated
        return translated


    def _request(
        self, text: str, src_lang: str, tgt_lang: str, context: str,
        glossary_lines: list[str], kind: str, extra_system: str = "", doc_kind: str = "", style: str = "",
    ) -> str:
        messages = prompt_mod.build_messages(
            text, src_lang, tgt_lang, context=context,
            glossary_lines=glossary_lines, kind=kind, doc_kind=doc_kind, style=style,
        )
        if extra_system:
            messages[0]["content"] += "\n" + extra_system

        ratio = float(self.config.get("translation.max_tokens_ratio", 2.6))
        budget = max(96, int(self.backend.count_tokens(text) * max(ratio, 3.2)) + 64)
        backend_name = str(getattr(self.backend, "_meta", {}).get("name", "")).lower()
        if "qwen3" in backend_name or "think" in backend_name or "r1" in backend_name:
            budget = max(budget, 1200)
        budget = min(budget, max(128, self.backend.context_size - 512))

        params = GenerationParams(
            temperature=float(self.config.get("translation.temperature", 0.1)),
            top_p=float(self.config.get("translation.top_p", 0.9)),
            top_k=int(self.config.get("translation.top_k", 40)),
            repeat_penalty=float(self.config.get("translation.repeat_penalty", 1.02)),
            max_tokens=budget,
            stop=tuple(prompt_mod.STOP_SEQUENCES),
        )
        self.stats.bump("requests")
        raw = self.backend.complete(messages, params)
        return prompt_mod.clean_output(raw, source=text)

    def _enforce_tags(
        self, source: str, translated: str, src_lang: str, tgt_lang: str,
        context: str, glossary_lines: list[str], kind: str, doc_kind: str = "", style: str = "",
    ) -> str:
        """Re-ask, then repair, when inline markup came back damaged."""
        if not self.config.get("translation.preserve_inline_tags", True):
            return translated
        if not inline_mod.ANY_TAG.search(source):
            return translated

        # Pre-emptively heal untranslated tags or language leakage inside tags
        translated = verification_mod.heal_untranslated_tags(
            source, translated, src_lang, tgt_lang,
            translate_term_cb=lambda t: self.translate_text(t, src_lang, tgt_lang, kind="term", use_glossary=False, style=style),
        )

        if inline_mod.tags_match(source, translated):
            return translated

        retries = int(self.config.get("translation.retry_on_tag_mismatch", 2))
        for attempt in range(retries):
            log.debug("tag mismatch (%s), retry %s/%s",
                      inline_mod.describe_mismatch(source, translated), attempt + 1, retries)
            translated = self._request(
                source, src_lang, tgt_lang, context, glossary_lines, kind,
                extra_system=(
                    "CRITICAL: your previous answer lost or duplicated markup tags. "
                    "Reproduce every <tN>...</tN>, <xN/> and <gN/> tag exactly once, "
                    "in the same order as the source."
                ),
                doc_kind=doc_kind,
                style=style,
            )
            translated = verification_mod.heal_untranslated_tags(
                source, translated, src_lang, tgt_lang,
                translate_term_cb=lambda t: self.translate_text(t, src_lang, tgt_lang, kind="term", use_glossary=False, style=style),
            )
            if inline_mod.tags_match(source, translated):
                return translated

        self.stats.bump("tag_repairs")
        log.info("tags could not be preserved (%s) - repairing",
                 inline_mod.describe_mismatch(source, translated))
        return translated

    def _enforce_glossary(
        self, translated: str, matches: list[Match], src_lang: str, tgt_lang: str
    ) -> str:
        missing = Glossary.check(translated, matches)
        if not missing:
            return translated
        self.stats.bump("glossary_repairs")
        pairs = [(term.source, term.target) for term in missing][:12]
        log.debug("glossary not honoured for %s - repairing", [p[0] for p in pairs])
        try:
            messages = prompt_mod.build_repair_messages(translated, pairs, src_lang, tgt_lang)
            raw = self.backend.complete(
                messages,
                GenerationParams(
                    temperature=0.0, top_p=0.9, top_k=40, repeat_penalty=1.0,
                    max_tokens=max(96, int(estimate_tokens(translated) * 2.2)),
                    stop=tuple(prompt_mod.STOP_SEQUENCES),
                ),
            )
            repaired = prompt_mod.clean_output(raw, source=translated)
            if repaired.strip() and inline_mod.tags_match(translated, repaired):
                orig_words = len(translated.split())
                rep_words = len(repaired.split())
                is_chatter = rep_words > max(orig_words * 1.6, orig_words + 4) or any(
                    repaired.lower().startswith(p) for p in (
                        "the specific", "the term", "to replace", "in this", "here is", "i will", "first,"
                    )
                )
                if not is_chatter:
                    return repaired
        except Exception as exc:
            log.warning("glossary repair failed: %s", exc)
        return translated


def _parse_json_list(raw: str) -> list[str]:
    """Tolerant extraction of a JSON string array from a model reply."""
    text = (raw or "").strip()
    match = re.search(r"\[.*\]", text, re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, list):
                return [str(x) for x in data]
        except json.JSONDecodeError:
            pass
    lines: list[str] = []
    for line in text.splitlines():
        line = line.strip().lstrip("-*0123456789.) ").strip()
        line = line.strip('",')
        if line:
            lines.append(line)
    return lines


def build_translator(backend_name: str | None = None) -> Translator:
    """Create a Translator with the backend named in the config."""
    from ..config import get_config

    cfg = get_config()
    name = (backend_name or cfg.get("model.backend", "llama")).lower()
    if name == "mock":
        from .backends.mock import MockBackend

        backend: Backend = MockBackend()
        backend.load()
    elif name == "server":
        # llama-server in router mode: one process holds the translation and
        # vision models, so a scanned document does not need two copies of
        # CUDA and two VRAM budgets.
        from .backends.server import ServerBackend

        backend = ServerBackend(
            endpoint=str(cfg.get("model.server_endpoint",
                                 "http://127.0.0.1:8080/v1/chat/completions")),
            model=str(cfg.get("model.server_model", "translator")),
            timeout=float(cfg.get("server.request_timeout_s", 900)),
            config=cfg,
        )
        if cfg.get("model.autoload_on_server_start", False):
            backend.load(n_ctx=int(cfg.get("model.n_ctx", 8192)))
    else:
        from .backends.llama import LlamaBackend

        backend = LlamaBackend()
    return Translator(backend, cfg)