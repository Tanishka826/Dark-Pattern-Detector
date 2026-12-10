"""Local, offline analysis of an extraction file with the Stage 5C pipeline.

    PYTHONPATH=backend python -m app.signals.cli extraction.json [--pairs pairs.json] [--full]

Prints a JSON report and, on stderr, how many rules reached a conclusion versus stayed inconclusive.
Reads files only; makes no network calls. The text classifier is never run from the CLI.
"""
import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from app.pipeline import AnalysisReport, analyze_extraction
from app.rules.taxonomy import DISCLAIMER
from app.signals.extraction import ExtractionError
from app.signals.mapping import PairHint


def compact_view(report: AnalysisReport) -> dict:
    r = report.rules
    return {
        "summary": {
            "rules_total": r.total,
            "rules_assessed": r.assessed,
            "rules_inconclusive": r.inconclusive,
            "rules_triggered": r.triggered,
            "assessment": r.assessment,
            "text": r.summary,
            "outcome": report.outcome,
        },
        "source": report.source.model_dump(),
        "fields": [f.model_dump() for f in report.fields],
        "warnings": list(report.coverage_warnings),
        "rules": [
            {
                "rule_id": s.rule_id,
                "status": s.status,
                "assessed": s.assessed,
                "evidence_subjects": list(s.evidence_subjects),
                "missing_signals": [m.model_dump() for m in s.missing],
            }
            for s in r.per_rule
        ],
        "findings": [
            {
                "finding_id": rf.finding.finding_id,
                "category": rf.finding.category,
                "subject_kind": rf.finding.subject_kind,
                "subject_id": rf.finding.subject_id,
                "element_ids": list(rf.element_ids),
                "sources": [s.source_id for s in rf.finding.sources],
            }
            for rf in report.findings
        ],
        "classifier_enabled": report.classifier_enabled,
        "interpretation_notice": report.interpretation_notice,
        "disclaimer": DISCLAIMER,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyse an extension extraction locally (rules only).")
    parser.add_argument("extraction", type=Path, help="JSON copied from the extension popup")
    parser.add_argument("--pairs", type=Path, help='JSON list of {"pair_id","accept_element_id","decline_element_id"}')
    parser.add_argument("--full", action="store_true", help="print the complete report instead of the compact view")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.extraction.read_text(encoding="utf-8"))
        hints = None
        if args.pairs:
            hints = [PairHint.model_validate(h) for h in json.loads(args.pairs.read_text(encoding="utf-8"))]
        report = analyze_extraction(payload, hints)
    except (OSError, json.JSONDecodeError, ExtractionError, ValidationError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(report.rules.summary, file=sys.stderr)
    out = json.loads(report.model_dump_json()) if args.full else compact_view(report)
    json.dump(out, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
