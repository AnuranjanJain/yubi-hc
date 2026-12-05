"""Report the transcript heuristic's coverage on a labeled paraphrase set."""

import argparse
import json
from collections import Counter
from pathlib import Path

from callaudit.policy import Intent, completion_intent, handoff_intent

CLASSIFIERS = {"handoff": handoff_intent, "completion": completion_intent}


def measure(cases: list[dict[str, str]]) -> dict:
    results = {}
    for rule, classifier in CLASSIFIERS.items():
        subset = [case for case in cases if case["rule"] == rule]
        counts: Counter[str] = Counter()
        errors = []
        for case in subset:
            actual = classifier(case["text"]).name
            expected = case["expected"]
            counts["review"] += actual == Intent.UNCERTAIN.name
            counts["tp"] += expected == actual == Intent.EXPLICIT.name
            counts["fp"] += expected != Intent.EXPLICIT.name and actual == Intent.EXPLICIT.name
            counts["fn"] += expected == Intent.EXPLICIT.name and actual != Intent.EXPLICIT.name
            if expected != actual:
                errors.append({**case, "actual": actual})
        counts["cases"] = len(subset)
        results[rule] = {
            **counts,
            "precision": counts["tp"] / max(1, counts["tp"] + counts["fp"]),
            "recall": counts["tp"] / max(1, counts["tp"] + counts["fn"]),
            "review_rate": counts["review"] / max(1, len(subset)),
            "errors": errors,
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name("language_cases.json").read_text(encoding="utf-8"))
    result = json.dumps(measure(cases), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()
