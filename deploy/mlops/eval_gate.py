#!/usr/bin/env python3
"""MLOps Quality Gate for localtr + vLLM / OpenAI-compatible inference.

Validates before production promotion:
1. Strict preservation of numeric codes, VINs, INN, Cyrillic/Latin serials (literals).
2. Preservation of inline formatting markup tags (<t1>...</t1>) needed for DOCX/PDF layout.
3. Zero reasoning/chatter leaks (<think>, "Here is the translation:", etc.).
4. Acceptable p95 segment latency.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests
import yaml

TEST_CASES = [
    {
        "id": "inline_tags_legal",
        "src": "<t1>Договор поставки № БП-002151</t1> заключён в отношении оборудования с <t2>VIN X6S5814T6N0000345</t2>.",
        "must_contain": ["<t1>", "</t1>", "<t2>", "</t2>", "БП-002151", "X6S5814T6N0000345"],
        "must_not_contain": ["<think>", "Here is", "Translation:", "BP-002151"],
    },
    {
        "id": "pin_vs_vin_integrity",
        "src": "Идентификационный номер PIN (при наличии у самоходных машин), ИНН 7725675317.",
        "must_contain": ["PIN", "7725675317"],
        "must_not_contain": ["VIN", "<think>"],
    },
    {
        "id": "technical_table_cell",
        "src": "Коэффициент извлечения полезного компонента: <t1>+2,4%</t1> при температуре <t2>240 °C</t2>.",
        "must_contain": ["<t1>", "</t1>", "<t2>", "</t2>", "240"],
        "must_not_contain": ["<think>", "Note:"],
    },
]

SYSTEM_PROMPT = (
    "You are a professional technical and legal translator (Russian to English). "
    "Translate ONLY the user text inside <<<TEXT>>> and <<<END>>>. "
    "Preserve all XML/HTML-like inline tags (<t1>, </t1>, <t2>, </t2>) and all alphanumeric codes verbatim. "
    "Return ONLY the translation with no commentary or preamble."
)


def call_model(endpoint: str, model: str, text: str, timeout: float = 60.0) -> tuple[str, float]:
    t0 = time.perf_counter()
    resp = requests.post(
        endpoint,
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"<<<TEXT>>>\n{text}\n<<<END>>>"},
            ],
            "temperature": 0.1,
            "top_p": 0.6,
            "max_tokens": 1024,
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    latency = time.perf_counter() - t0
    content = resp.json()["choices"][0]["message"]["content"]
    content = re.sub(r"^<<<TEXT>>>\s*|\s*<<<END>>>$", "", content.strip())
    return content, latency


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--report", default="mlops-eval-report.json")
    args = parser.parse_args()

    registry = yaml.safe_load(Path(args.registry).read_text(encoding="utf-8"))
    thresholds = registry.get("quality_gate_thresholds", {})

    results = []
    failures = 0
    latencies = []

    for case in TEST_CASES:
        out, dt = call_model(args.endpoint, args.model, case["src"])
        latencies.append(dt)
        missing = [tok for tok in case["must_contain"] if tok not in out]
        forbidden = [tok for tok in case["must_not_contain"] if tok.lower() in out.lower()]
        passed = not missing and not forbidden
        if not passed:
            failures += 1
        results.append({
            "id": case["id"],
            "passed": passed,
            "latency_s": round(dt, 3),
            "missing": missing,
            "forbidden": forbidden,
            "output": out,
        })

    max_lat = max(latencies) if latencies else 0.0
    lat_limit = float(thresholds.get("max_latency_p95_seconds", 8.0))
    summary = {
        "total": len(TEST_CASES),
        "passed": len(TEST_CASES) - failures,
        "failed": failures,
        "max_latency_s": round(max_lat, 3),
        "latency_limit_s": lat_limit,
        "cases": results,
    }
    Path(args.report).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if failures > 0 or max_lat > lat_limit:
        print("MLOps Quality Gate FAILED", file=sys.stderr)
        return 1
    print("MLOps Quality Gate PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
