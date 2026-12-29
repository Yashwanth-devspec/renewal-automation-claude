"""The dashboard names the Worker version it needs; both numbers must be raised together."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def number(path: str, name: str) -> int:
    found = re.findall(rf"\b{name} = (\d+)\b", (ROOT / path).read_text(encoding="utf-8"))
    assert len(found) == 1, f"{name} must be set exactly once in {path}"
    return int(found[0])


class WorkerVersion(unittest.TestCase):
    def test_dashboard_requires_the_worker_version_in_this_repo(self):
        self.assertEqual(number("frontend/src/components/CallsPage.tsx", "REQUIRED_WORKER_VERSION"),
                         number("cloud/src/api.ts", "WORKER_VERSION"))


if __name__ == "__main__":
    unittest.main()
