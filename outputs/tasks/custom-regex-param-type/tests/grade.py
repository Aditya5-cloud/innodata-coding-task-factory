"""Container verifier script computing Harbor reward per Track 1 grading matrix."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _parse_junit_counts(xml_path: Path) -> tuple[int, int, int]:
    if not xml_path.is_file():
        return 0, 1, 0
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    tests = sum(int(s.attrib.get("tests", 0)) for s in suites)
    failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
    errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
    skipped = sum(int(s.attrib.get("skipped", 0)) for s in suites)
    passed = max(0, tests - failures - errors - skipped)
    return passed, failures + errors, tests


def main() -> int:
    app_dir = Path("/app")
    tests_mount = Path("/tests")
    verifier_logs = Path("/logs/verifier")
    verifier_logs.mkdir(parents=True, exist_ok=True)

    # Stage feature test file(s) from /tests into /app/tests only at grading time.
    staged_feature_paths: list[str] = []
    for test_file in sorted(tests_mount.glob("test_feature_*.py")):
        dest = app_dir / "tests" / test_file.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(test_file, dest)
        staged_feature_paths.append(f"tests/{test_file.name}")

    fail_to_pass = json.loads((tests_mount / "fail_to_pass.json").read_text(encoding="utf-8"))
    pass_to_pass = json.loads((tests_mount / "pass_to_pass.json").read_text(encoding="utf-8"))

    env = dict(os.environ)
    env["PYTHONPATH"] = str(app_dir / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    feat_xml = verifier_logs / "feature_junit.xml"
    feat_targets = fail_to_pass or staged_feature_paths
    feat_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={feat_xml}", *feat_targets],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    reg_xml = verifier_logs / "regression_junit.xml"
    reg_proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={reg_xml}", *pass_to_pass],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    feat_passed, feat_bad, feat_total = _parse_junit_counts(feat_xml)
    reg_passed, reg_bad, reg_total = _parse_junit_counts(reg_xml)

    if feat_proc.returncode not in (0, 1) and feat_total == 0:
        feat_bad = max(feat_bad, 1)
    if reg_proc.returncode not in (0, 1) and reg_total == 0:
        reg_bad = max(reg_bad, 1)

    if reg_bad > 0 or feat_total == 0:
        reward = 0.0
    elif feat_passed == feat_total and feat_bad == 0:
        reward = 1.0
    else:
        reward = round(feat_passed / feat_total, 4)

    (verifier_logs / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
    summary = {
        "reward": reward,
        "feature": {"passed": feat_passed, "failed_or_error": feat_bad, "total": feat_total, "rc": feat_proc.returncode},
        "regression": {"passed": reg_passed, "failed_or_error": reg_bad, "total": reg_total, "rc": reg_proc.returncode},
        "feature_tail": "\n".join((feat_proc.stdout + "\n" + feat_proc.stderr).splitlines()[-20:]),
        "regression_tail": "\n".join((reg_proc.stdout + "\n" + reg_proc.stderr).splitlines()[-15:]),
    }
    (verifier_logs / "grading_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Harbor grading complete: reward={reward} (feature {feat_passed}/{feat_total}, regression_bad={reg_bad})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
