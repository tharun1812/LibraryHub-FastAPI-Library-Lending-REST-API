"""Generate README.md from scripts/readme_template.md and measured facts.

Every number in the README comes from reports/seed_facts.json, the rule constants
in libraryhub.rules, the live OpenAPI schema, or pytest's own test collection.
Run after capture_examples.py:

    python scripts/build_readme.py
"""

from __future__ import annotations

import json
import re
from collections import Counter
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # so the stress-test constants can be quoted, not retyped

from libraryhub import rules
from libraryhub.config import DEFAULT_SCRYPT_N, Settings
from libraryhub.main import create_app
from libraryhub.security import SCRYPT_P, SCRYPT_R
from tests.test_stress import SEEDS, STEPS
TEMPLATE = ROOT / "scripts" / "readme_template.md"


def dollars(cents: int) -> str:
    return f"${cents / 100:.2f}"


def endpoint_table() -> str:
    app = create_app(Settings(secret="readme-builder-secret-0123456789", database_url="sqlite://"))
    rows = ["| Method | Path | Summary |", "|---|---|---|"]
    for path, ops in app.openapi()["paths"].items():
        for method, op in ops.items():
            rows.append(f"| `{method.upper()}` | `{path}` | {op['summary']} |")
    return "\n".join(rows)


def collected_tests() -> Counter:
    """Tests per file, as pytest itself collects them."""
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return Counter(line.split("::")[0] for line in out.splitlines() if "::" in line)


def test_table(counts: Counter) -> str:
    rows = ["| File | Tests |", "|---|---|"]
    rows += [f"| `{name}` | {n} |" for name, n in sorted(counts.items())]
    return "\n".join(rows)


def refusal_table(refusals: dict[str, int]) -> str:
    rows = ["| Refusal (service message) | Times |", "|---|---|"]
    rows += [f"| {reason} | {n} |" for reason, n in refusals.items()]
    return "\n".join(rows)


def popular_table(items: list[dict]) -> str:
    rows = ["| Title | Loans |", "|---|---|"]
    rows += [f"| {i['title']} | {i['loans']} |" for i in items]
    return "\n".join(rows)


def main() -> None:
    facts = json.loads((ROOT / "reports" / "seed_facts.json").read_text(encoding="utf-8"))
    summary = facts["summary_at_end"]
    tests = collected_tests()
    endpoints = endpoint_table()
    values = {
        "TESTS": str(sum(tests.values())),
        "TEST_TABLE": test_table(tests),
        "ENDPOINTS": endpoints,
        "ENDPOINT_COUNT": str(len(endpoints.splitlines()) - 2),
        "EXAMPLES": (ROOT / "reports" / "api_examples.md").read_text(encoding="utf-8").strip(),
        "STRESS_STEPS": str(STEPS),
        "STRESS_SEEDS": str(len(SEEDS)),
        "SCRYPT": f"n=2^{DEFAULT_SCRYPT_N.bit_length() - 1}, r={SCRYPT_R}, p={SCRYPT_P}",
        "TOKEN_MINUTES": str(Settings(secret="x" * 32).token_minutes),
        "LOAN_DAYS": str(rules.LOAN_PERIOD.days),
        "RENEW_DAYS": str(rules.RENEWAL_PERIOD.days),
        "MAX_RENEWALS": str(rules.MAX_RENEWALS),
        "MAX_LOANS": str(rules.MAX_OPEN_LOANS),
        "FINE_DAY": f"{rules.FINE_PER_DAY_CENTS} cents",
        "FINE_CAP": dollars(rules.FINE_CAP_CENTS),
        "FINE_BLOCK": dollars(rules.FINE_BLOCK_CENTS),
        "HOLD_DAYS": str(rules.HOLD_READY_PERIOD.days),
        "SIM_DAYS": str(facts["simulated_days"]),
        "SIM_BOOKS": str(facts["books"]),
        "SIM_USERS": str(facts["users"]),
        "SIM_MEMBERS": str(facts["members"]),
        "SIM_LOANS": str(facts["loans_total"]),
        "SIM_RETURNED": str(facts["loans_returned"]),
        "SIM_LATE": str(facts["loans_returned_late"]),
        "SIM_LATE_PCT": f"{facts['late_return_share'] * 100:.1f}%",
        "SIM_FINES": str(facts["fines_issued"]),
        "SIM_FINES_TOTAL": dollars(facts["fines_total_cents"]),
        "SIM_FINES_CAPPED": str(facts["fines_capped"]),
        "SIM_HOLDS": str(sum(facts["holds_by_status"].values())),
        "SIM_HOLDS_FULFILLED": str(facts["holds_by_status"].get("fulfilled", 0)),
        "SIM_HOLDS_EXPIRED": str(facts["holds_by_status"].get("expired", 0)),
        "SIM_RENEWALS": str(facts["actions"].get("renew", 0)),
        "SIM_REFUSALS": str(sum(facts["refusals"].values())),
        "REFUSAL_TABLE": refusal_table(facts["refusals"]),
        "POPULAR_TABLE": popular_table(facts["popular_last_30_days"]),
        "END_ACTIVE": str(summary["loans_active"]),
        "END_OVERDUE": str(summary["loans_overdue"]),
        "END_UNPAID": dollars(summary["fines_unpaid_cents"]),
    }
    text = TEMPLATE.read_text(encoding="utf-8")
    missing = set(re.findall(r"\{\{(\w+)\}\}", text)) - set(values)
    if missing:
        raise KeyError(f"template placeholders without a value: {sorted(missing)}")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    out = ROOT / "README.md"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(out)
    print(f"wrote README.md ({values['TESTS']} tests, {values['ENDPOINT_COUNT']} endpoints)")


if __name__ == "__main__":
    main()
