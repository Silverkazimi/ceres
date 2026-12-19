"""Write exact pytest IDs to the Actions summary without changing pytest outcomes."""
import os
from html import escape
from pathlib import Path


def read_ids(path):
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}


def summary(stats, known, label, exitstatus):
    lines = [f"### {escape(label)} (pytest exit {exitstatus})",
             " · ".join(f"{len(stats.get(key, []))} {key}"
                        for key in ("passed", "failed", "error", "skipped", "xfailed", "xpassed"))]
    groups = {"Errors and unlisted failures": [], "Previously failing IDs": [],
              "Previously failing IDs now passing": []}
    for status in ("error", "failed", "passed"):
        for report in stats.get(status, []):
            node = report.nodeid
            if status == "passed":
                if node in known:
                    groups["Previously failing IDs now passing"].append(node)
            elif status == "failed" and node in known:
                groups["Previously failing IDs"].append(node)
            else:
                groups["Errors and unlisted failures"].append(node)
    for title, nodes in groups.items():
        if nodes:
            lines += ["", f"**{title} ({len(nodes)})**", ""]
            lines += [f"- <code>{escape(node[:512])}</code>" for node in sorted(nodes)[:40]]
            if len(nodes) > 40:
                lines.append("See the JUnit artifact for the complete list.")
    return "\n".join(lines) + "\n"


def pytest_terminal_summary(terminalreporter, exitstatus):
    if "GITHUB_STEP_SUMMARY" not in os.environ:
        return
    root = Path(__file__).parent
    known = read_ids(root / "ci-baseline.txt") | read_ids(root / "tests/ceres/browser_extended.txt")
    label = os.environ.get("CERES_BROWSER_SET", "Unit") + " " + os.environ.get("CERES_TEST_SHARD", "")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        output.write(summary(terminalreporter.stats, known, label.strip(), exitstatus))
