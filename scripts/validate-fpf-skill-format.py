#!/usr/bin/env python3
"""Local Agent Skills format and authoring checks with a pinned toolchain."""
import argparse
import importlib.metadata as metadata
import json
from pathlib import Path
import re
import sys
import tempfile


def absolute_directory(value):
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("--skill-dir must be an absolute path")
    return path


def check_toolchain(requirements):
    if sys.version_info < (3, 11):
        raise ValueError("Python 3.11 or newer is required")
    checked = set()
    reference_commit = None
    for raw in requirements.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        reference = re.fullmatch(
            r"skills-ref @ git\+https://github\.com/agentskills/agentskills\.git@"
            r"([0-9a-f]{40})#subdirectory=skills-ref", line
        )
        pin = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s]+)", line)
        if reference:
            if reference_commit is not None:
                raise ValueError("duplicate skills-ref pin")
            reference_commit = reference.group(1)
            provenance = json.loads(
                metadata.distribution("skills-ref").read_text("direct_url.json") or "{}"
            )
            vcs_info = provenance.get("vcs_info", {}) if isinstance(provenance, dict) else {}
            if not isinstance(vcs_info, dict) or vcs_info.get("commit_id") != reference_commit:
                raise ValueError("skills-ref does not match the pinned Git commit")
        elif pin:
            name, version = pin.groups()
            if name in checked:
                raise ValueError(f"duplicate dependency pin: {name}")
            if metadata.version(name) != version:
                raise ValueError(f"wrong version of {name}; expected {version}")
            checked.add(name)
        else:
            raise ValueError("unsupported or unpinned validation requirement")
    if reference_commit is None or not {"click", "strictyaml", "python-dateutil", "six"} <= checked:
        raise ValueError("validation requirements are missing required pins")
    return reference_commit


def authoring_errors(frontmatter, body):
    """Retain the bundled quick-validator's TODO checks and fence semantics."""
    description = frontmatter.get("description", "")
    if isinstance(description, str) and description.strip().startswith("[TODO:"):
        return ["Description contains an unfinished TODO placeholder"]
    fence_marker = None
    fence_length = 0
    for line in body.splitlines():
        fence = re.match(r"^[ \t]*(?:(?:[-+*]|\d+[.)])[ \t]+)?(`{3,}|~{3,})(.*)$", line)
        if fence:
            marker = fence.group(1)
            if fence_marker is None:
                fence_marker = marker[0]
                fence_length = len(marker)
            elif marker[0] == fence_marker and len(marker) >= fence_length and not fence.group(2).strip():
                fence_marker = None
                fence_length = 0
            continue
        if fence_marker is None and re.fullmatch(r"[ ]{0,3}\[TODO:[^\n]*\][ \t]*", line):
            return ["Skill instructions contain an unfinished TODO placeholder"]
    return []


def validate_skill(path):
    from skills_ref.errors import ParseError
    from skills_ref.parser import find_skill_md, parse_frontmatter
    from skills_ref.validator import validate_metadata
    # StrictYAML intentionally treats plain scalars as strings. Its pinned,
    # bundled safe YAML 1.2 loader lets us enforce the compatibility value's
    # scalar type without adding a dependency or constructing arbitrary objects.
    from strictyaml.ruamel import YAML
    from strictyaml.ruamel.error import YAMLError

    if not path.is_dir():
        return [f"Not a skill directory: {path}"]
    skill_md = find_skill_md(path)
    if skill_md is None:
        return ["Missing required file: SKILL.md"]
    try:
        content = skill_md.read_text(encoding="utf-8")
        frontmatter, _ = parse_frontmatter(content)
        match = re.match(r"^---\n(.*?)\n---", content, re.DOTALL)
        if match is None:
            return ["Invalid frontmatter format"]
        loader = YAML(typ="safe", pure=True)
        loader.version = (1, 2)
        typed_frontmatter = loader.load(match.group(1))
    except (OSError, UnicodeError, ParseError, YAMLError) as error:
        return [f"Cannot read skill frontmatter: {error}"]
    errors = validate_metadata(frontmatter, path)
    if "compatibility" in typed_frontmatter:
        compatibility = typed_frontmatter["compatibility"]
        if not isinstance(compatibility, str):
            errors.append("Field 'compatibility' must be a string")
        elif not compatibility:
            errors.append("Field 'compatibility' must not be empty")
    # Do not use parse_frontmatter's stripped body: leading indentation is
    # meaningful to the original quick-validator's placeholder/fence check.
    errors.extend(authoring_errors(frontmatter, content[match.end():]))
    return list(dict.fromkeys(errors))


def self_test():
    with tempfile.TemporaryDirectory(prefix="skill-format-") as tmp:
        skill = Path(tmp) / "example"
        skill.mkdir()
        prefix = "---\nname: example\ndescription: Format fixture.\n"
        cases = (
            ("", False),
            ("compatibility: Requires Bash\n", False),
            ('compatibility: "123"\n', False),
            ("compatibility: " + "я" * 500 + "\n", False),
            ("compatibility:\n  runtime: Bash\n", True),
            ("compatibility: 123\n", True),
            ('compatibility: ""\n', True),
            ("compatibility: " + "x" * 501 + "\n", True),
            ("unknown_field: value\n", True),
        )
        for content, must_fail in cases:
            (skill / "SKILL.md").write_text(prefix + content + "---\n# Example\n", encoding="utf-8")
            if bool(validate_skill(skill)) != must_fail:
                raise RuntimeError(f"format validator regression: {content[:60]}")
    print(f"Format self-test passed: {len(cases)} positive/negative fixtures.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--skill-dir", type=absolute_directory,
                        help="Check this exact absolute directory instead of the three release copies")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    requirements = Path(__file__).resolve().with_name("requirements-skill-validation.txt")
    try:
        reference_commit = check_toolchain(requirements)
        from skills_ref import validate  # noqa: F401: fail before reporting a usable toolchain
        from strictyaml.ruamel import YAML  # noqa: F401
    except (ImportError, metadata.PackageNotFoundError, OSError, UnicodeError, ValueError) as error:
        print(f"ERROR: validation toolchain unavailable or mismatched: {error}")
        print(f"Install {requirements} in a Python 3.11+ development venv; no auto-install performed.")
        return 2
    print(f"VALIDATION_REFERENCE_COMMIT={reference_commit}")
    print(f"VALIDATION_PYTHON={sys.executable}")
    paths = [args.skill_dir] if args.skill_dir is not None else [root / p for p in (
        "skills/fpf-work-guide", "plugins/fpf-work-guide/skills/fpf-work-guide",
        "claude-code/fpf-work-guide",
    )]
    failed = False
    for path in paths:
        errors = validate_skill(path)
        label = path if args.skill_dir is not None else path.relative_to(root)
        print(f"{label}: " + ("; ".join(errors) if errors else "format and authoring checks valid"))
        failed = failed or bool(errors)
    if args.self_test:
        self_test()
    print("Format validation does not establish runtime compatibility or answer correctness.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
