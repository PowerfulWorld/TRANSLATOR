"""Structured logs, so quality is a number rather than an impression.

The question these logs exist to answer is "which formats fail most often and
which documents needed a human" - not "what went wrong just now".  That means
one JSON object per line with per-document counters, which is what is asserted
here.  The console stays human-readable; only the file is machine-readable.
"""
from __future__ import annotations

import json
import logging

from localtr.logging_setup import JsonFormatter


def record(**kwargs) -> logging.LogRecord:
    rec = logging.LogRecord("docs.service", logging.INFO, __file__, 10,
                            "translated %s", ("notice.pdf",), None)
    for key, value in kwargs.items():
        setattr(rec, key, value)
    return rec


class TestJsonFormatter:
    def test_one_object_per_line(self):
        line = JsonFormatter().format(record())
        assert "\n" not in line
        payload = json.loads(line)
        assert payload["message"] == "translated notice.pdf"
        assert payload["level"] == "INFO" and payload["logger"] == "docs.service"

    def test_the_timestamp_is_machine_readable(self):
        payload = json.loads(JsonFormatter().format(record()))
        import datetime

        parsed = datetime.datetime.fromisoformat(payload["time"])
        assert parsed.tzinfo is not None      # naive timestamps cannot be compared

    def test_quality_fields_are_merged_in(self):
        payload = json.loads(JsonFormatter().format(record(fields={
            "event": "document_translated", "format": ".pdf",
            "literals_protected": 61, "literals_altered": 0,
            "ocr_fallback": True, "needs_review": ["VTN"],
        })))
        assert payload["format"] == ".pdf"
        assert payload["literals_protected"] == 61
        assert payload["ocr_fallback"] is True
        assert payload["needs_review"] == ["VTN"]

    def test_cyrillic_is_not_escaped(self):
        line = JsonFormatter().format(record(fields={"document": "Уведомление.pdf"}))
        assert "Уведомление" in line

    def test_an_unserialisable_value_does_not_lose_the_line(self):
        from pathlib import Path

        payload = json.loads(JsonFormatter().format(
            record(fields={"output": Path("C:/out/notice.pdf")})))
        assert "notice.pdf" in payload["output"]

    def test_exceptions_are_included(self):
        try:
            raise ValueError("model hiccup")
        except ValueError:
            import sys

            rec = record()
            rec.exc_info = sys.exc_info()
        payload = json.loads(JsonFormatter().format(rec))
        assert "ValueError" in payload["exception"]


class TestDocumentTelemetry:
    def test_a_translated_document_reports_its_counters(self, tmp_path, translator,
                                                        config, caplog):
        from localtr.docs.service import translate_document

        source = tmp_path / "notice.txt"
        source.write_text("Договор N БП-002151 от 23.04.2025 подписан.",
                          encoding="utf-8")
        with caplog.at_level(logging.INFO, logger="docs.service"):
            translate_document(source, translator, "ru", "en", config=config)

        entries = [r for r in caplog.records
                   if getattr(r, "fields", {}).get("event") == "document_translated"]
        assert entries, "no telemetry was emitted"
        fields = entries[0].fields
        assert fields["format"] == ".txt"
        assert fields["literals_protected"] >= 1      # БП-002151 and the date
        assert fields["literals_altered"] == 0
        assert "seconds" in fields and "segments" in fields

    def test_an_altered_code_is_surfaced_to_the_user(self, tmp_path, translator,
                                                    config):
        """With protection off the mock transliterates the code; the audit must
        then say so in the result rather than let it pass."""
        from localtr.docs.service import translate_document

        config.set("translation.protect_literals", False)
        source = tmp_path / "notice.txt"
        source.write_text("Договор N БП-002151 подписан сегодня.", encoding="utf-8")
        result = translate_document(source, translator, "ru", "en", config=config)

        altered = [a for a in result.anomalies if a["kind"] == "altered"]
        assert altered, "the audit missed a corrupted code"
        assert any("БП-002151" in a["text"] for a in altered)
        assert any("code changed" in w for w in result.warnings)

    def test_a_clean_document_reports_no_anomalies(self, tmp_path, translator, config):
        from localtr.docs.service import translate_document

        source = tmp_path / "notice.txt"
        source.write_text("Договор N БП-002151 подписан сегодня.", encoding="utf-8")
        result = translate_document(source, translator, "ru", "en", config=config)
        assert [a for a in result.anomalies if a["kind"] == "altered"] == []
