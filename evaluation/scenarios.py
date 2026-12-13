from dataclasses import dataclass
from pathlib import Path

from backend.app.repository import git


@dataclass(frozen=True)
class Scenario:
    name: str
    report: str
    signature: str
    broken: str
    fixed: str
    check: str

    @property
    def source(self) -> str:
        return f"{self.signature}\n{self.broken}\n"

    def prepare(self, _url: str, path: Path) -> None:
        path.mkdir(parents=True)
        function = self.signature.split("(")[0].removeprefix("def ")
        (path / "target.py").write_text(self.source, encoding="utf-8")
        (path / "helpers.py").write_text("def describe(value):\n    return str(value)\n", encoding="utf-8")
        (path / "test_target.py").write_text(
            f"import pytest\nfrom target import {function}\n\n\ndef test_regression():\n{self.check}\n", encoding="utf-8",
        )
        git(path, "init", "-q")
        git(path, "add", ".")
        git(path, "-c", "user.name=CodePilot", "-c", "user.email=benchmark@example.invalid", "commit", "-qm", "Fixture")


SCENARIOS = (
    Scenario("free-shipping", "Orders of exactly 50 should qualify for free shipping.", "def qualifies(total):",
             "    return total > 50", "    return total >= 50",
             "    assert qualifies(50)\n    assert not qualifies(49)"),
    Scenario("inclusive-days", "days should list every day from 1 through the last day, inclusive.", "def days(last):",
             "    return list(range(1, last))", "    return list(range(1, last + 1))",
             "    assert days(3) == [1, 2, 3]\n    assert days(1) == [1]"),
    Scenario("area", "rectangle_area should return the area of the rectangle.", "def rectangle_area(width, height):",
             "    return width + height", "    return width * height",
             "    assert rectangle_area(3, 4) == 12\n    assert rectangle_area(0, 4) == 0"),
    Scenario("quantity-validation", "quantity should raise ValueError for a negative number and allow zero.", "def quantity(value):",
             "    return value", "    if value < 0:\n        raise ValueError('Quantity must be non-negative')\n    return value",
             "    with pytest.raises(ValueError):\n        quantity(-1)\n    assert quantity(0) == 0"),
    Scenario("integer-fallback", "parse_count should return zero for non-numeric strings and None.", "def parse_count(value):",
             "    try:\n        return int(value)\n    except TypeError:\n        return 0",
             "    try:\n        return int(value)\n    except (TypeError, ValueError):\n        return 0",
             "    assert parse_count('bad') == 0\n    assert parse_count(None) == 0\n    assert parse_count('3') == 3"),
    Scenario("unique-order", "unique should preserve first-seen order while dropping duplicate strings.", "def unique(items):",
             "    return sorted(set(items))", "    return list(dict.fromkeys(items))",
             "    assert unique(['z', 'a', 'z']) == ['z', 'a']\n    assert unique([]) == []"),
    Scenario("clamp", "clamp should keep values in the inclusive interval from zero through 100.", "def clamp(value):",
             "    return max(100, min(0, value))", "    return max(0, min(100, value))",
             "    assert clamp(40) == 40\n    assert clamp(-1) == 0\n    assert clamp(101) == 100"),
    Scenario("normalize-label", "normalize should strip whitespace and lowercase a label.", "def normalize(label):",
             "    return label.lower()", "    return label.strip().lower()",
             "    assert normalize('  Go!  ') == 'go!'\n    assert normalize('   ') == ''"),
    Scenario("active-total", "active_total should add amounts for active records only.", "def active_total(records):",
             "    return sum(row['amount'] for row in records)",
             "    return sum(row['amount'] for row in records if row['active'])",
             "    assert active_total([{'amount': 4, 'active': True}, {'amount': 7, 'active': False}]) == 4\n    assert active_total([]) == 0"),
    Scenario("mean", "mean should compute a fractional average when needed and return zero for an empty list.", "def mean(values):",
             "    return sum(values) // len(values) if values else 0",
             "    return sum(values) / len(values) if values else 0",
             "    assert mean([1, 2]) == 1.5\n    assert mean([]) == 0"),
    Scenario("latest-event", "latest should select the event with the greatest timestamp.", "def latest(events):",
             "    return min(events, key=lambda event: event['timestamp'])",
             "    return max(events, key=lambda event: event['timestamp'])",
             "    assert latest([{'timestamp': 8}, {'timestamp': 1}]) == {'timestamp': 8}"),
    Scenario("empty-prefix", "prefix should return up to size items. For size zero, it should return an empty list.", "def prefix(items, size):",
             "    return items[:size or None]", "    return items[:size]",
             "    assert prefix([1, 2], 0) == []\n    assert prefix([1, 2], 1) == [1]"),
)
