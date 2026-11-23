"""Check project files, installed entry points and core behavior."""

import argparse
import compileall
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]


def check_files(*, without_local_evidence: bool = False) -> int:
    """Validate files and return the number of omitted local evidence links."""
    for directory in (ROOT / "src", ROOT / "scripts"):
        if not compileall.compile_dir(directory, quiet=1):
            raise ValueError(f"Invalid Python syntax in {directory}")
    with (ROOT / "pyproject.toml").open("rb") as source:
        tomllib.load(source)
    for directory in ("reports", "configs", "schemas", "src"):
        for path in (ROOT / directory).rglob("*.json"):
            json.loads(path.read_text(encoding="utf-8"))

    markdown = [ROOT / "README.md", ROOT / "CONTRIBUTING.md"]
    if (ROOT / "AGENTS.md").is_file():
        markdown.append(ROOT / "AGENTS.md")
    for directory in (
        "docs", "reports", "configs", "maps", "schemas",
        "examples", "tests", "web",
    ):
        markdown.extend((ROOT / directory).rglob("*.md"))
    artifact_readme = ROOT / "artifacts" / "README.md"
    if artifact_readme.is_file():
        markdown.append(artifact_readme)
    markdown.append(ROOT / "bedwars_sim_research_resources.md")
    evidence_root = (ROOT / "artifacts").resolve()
    omitted_evidence = 0
    for path in markdown:
        content = path.read_text(encoding="utf-8")
        content = re.sub(r"^```[^\n]*\n.*?^```[^\n]*$", "", content, flags=re.M | re.S)
        content = re.sub(r"`[^`\n]*`", "", content)
        for target in re.findall(r"\[[^\]]*\]\(([^\s)]+)\)", content):
            link = urlsplit(target.strip("<>"))
            if link.scheme or link.netloc or not link.path:
                continue
            destination = (path.parent / unquote(link.path)).resolve()
            if destination.exists():
                continue
            if (without_local_evidence and path != artifact_readme and
                    destination != artifact_readme.resolve() and
                    destination.is_relative_to(evidence_root)):
                omitted_evidence += 1
                continue
            raise ValueError(f"Broken link in {path.relative_to(ROOT)}: {target}")
    return omitted_evidence


def check_entry_points() -> None:
    """Run installed module and console entry points outside the checkout."""
    console = Path(sys.executable).parent / "bedwars-arena"
    with tempfile.TemporaryDirectory(prefix="bedwars-arena-smoke-") as directory:
        for command in (
            [sys.executable, "-m", "bedwars_arena", "--help"],
            [sys.executable, "-m", "bedwars_arena", "--version"],
            [str(console), "--help"],
        ):
            subprocess.run(command, cwd=directory, check=True, capture_output=True, text=True)
        result = subprocess.run(
            [str(console), "info", "--json"],
            cwd=directory,
            check=True,
            capture_output=True,
            text=True,
        )
        json.loads(result.stdout)
        result = subprocess.run(
            [str(console), "validate-l1", "--json"],
            cwd=directory, check=True, capture_output=True, text=True,
        )
        definitions = json.loads(result.stdout)
        if definitions.get("valid") is not True or definitions.get("simulation_available") is not True:
            raise ValueError("Installed L1 definition validation returned an invalid status")
        result = subprocess.run(
            [str(console), "validate-l2", "--json"],
            cwd=directory, check=True, capture_output=True, text=True,
        )
        definitions = json.loads(result.stdout)
        if definitions.get("valid") is not True or definitions.get("simulation_available") is not True:
            raise ValueError("Installed L2 standard definitions must validate and be available")


def check_behavior() -> None:
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                   cwd=ROOT, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--without-local-evidence", action="store_true",
                        help="allow missing ignored artifacts/ evidence in a clean checkout")
    args = parser.parse_args()
    try:
        omitted_evidence = check_files(without_local_evidence=args.without_local_evidence)
        check_entry_points()
        check_behavior()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Project check failed: {error}", file=sys.stderr)
        raise SystemExit(1)
    print("Project checks passed: syntax, metadata, JSON, local links, installed CLI, L1/L2 definitions and tests.")
    if omitted_evidence:
        print(f"Local evidence links not checked: {omitted_evidence} (ignored artifacts are not present).")
