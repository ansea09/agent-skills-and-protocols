#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import json
import re
import sys


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def frontmatter(text: str, path: Path) -> str:
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError(f"{path} must start with YAML frontmatter")
    for index, line in enumerate(lines[1:], start=1):
        if line == "---":
            return "\n".join(lines[1:index])
    raise ValueError(f"{path} frontmatter is not closed")


def parse_legacy_compatibility(block: str) -> dict[str, object]:
    compatibility: dict[str, object] = {}
    in_compat = False
    current_list: str | None = None

    for line in block.splitlines():
        if line == "compatibility:":
            in_compat = True
            current_list = None
            continue
        if not in_compat:
            continue
        if line and not line.startswith(" "):
            break

        key_match = re.match(r"^  ([A-Za-z_][A-Za-z0-9_]*):(.*)$", line)
        if key_match:
            key = key_match.group(1)
            raw_value = key_match.group(2).strip()
            if raw_value:
                compatibility[key] = unquote(raw_value)
                current_list = None
            else:
                compatibility[key] = []
                current_list = key
            continue

        list_match = re.match(r"^    -\s+(.*)$", line)
        if list_match and current_list:
            values = compatibility.setdefault(current_list, [])
            if not isinstance(values, list):
                raise ValueError(f"compatibility.{current_list} mixes scalar and list values")
            values.append(unquote(list_match.group(1)))

    return compatibility


def load_compatibility(skill_dir: Path, block: str) -> dict[str, object]:
    reference = "references/compatibility.json"
    manifest = skill_dir / reference
    references = []
    in_metadata = False
    indent = None
    legacy = False
    seen_metadata = False
    for line in block.splitlines():
        key, separator, value = line.partition(":")
        # The supported pointer is a fixed path without spaces or a hash.
        value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            if separator and key == "metadata":
                if seen_metadata:
                    raise ValueError("duplicate metadata in SKILL.md frontmatter")
                seen_metadata = True
            in_metadata = key == "metadata" and bool(separator) and not value.strip()
            legacy |= key == "compatibility" and bool(separator)
            indent = None
        elif in_metadata:
            depth = len(line) - len(line.lstrip(" "))
            if indent is None:
                indent = depth
            if depth == indent and key.strip() == "compatibility" and separator:
                references.append(unquote(value))

    if legacy and not references and not manifest.exists():
        return parse_legacy_compatibility(block)
    if legacy or references != [reference]:
        raise ValueError(f"expected metadata.compatibility to point to {reference}")
    summary = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(summary, dict):
        raise ValueError(f"{reference} must contain a JSON object")
    for field in ("runtime_requirement", "trust_boundary", "python_profile_policy", "primary_runtime"):
        if not isinstance(summary.get(field), str) or not summary[field].strip():
            raise ValueError(f"compatibility.{field} must be a nonempty string")
    for field in ("required_commands", "optional_commands", "supported_runtimes", "candidate_runtimes",
                  "experimental_runtimes", "unsupported_runtimes", "hash_profiles"):
        values = summary.get(field)
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError(f"compatibility.{field} must be a list of nonempty strings")
    if not summary["required_commands"]:
        raise ValueError("compatibility.required_commands must not be empty")
    return summary


def canonical_environment(value: str) -> str:
    value = value.split(" when ", 1)[0].strip()
    replacements = {
        "Codex on macOS, arm64": "Codex on macOS arm64",
        "Codex on macOS, Intel": "Codex on Intel macOS",
        "Native Windows PowerShell/CMD": "native Windows PowerShell/CMD",
    }
    return replacements.get(value, value)


def parse_support_matrix(path: Path) -> dict[str, str]:
    matrix: dict[str, str] = {}
    in_environments = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line.startswith("|"):
            if in_environments:
                break
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[:2] == ["Environment", "Status"]:
            in_environments = True
        elif in_environments and len(cells) >= 3 and not cells[0].startswith("---"):
            matrix[canonical_environment(cells[0]).lower()] = cells[1].lower()
    return matrix


def check_runtimes(errors: list[str], matrix: dict[str, str], compat: dict[str, object]) -> None:
    reported = set()
    fields = {"primary_runtime": "supported", "supported_runtimes": "supported",
              "candidate_runtimes": "candidate", "experimental_runtimes": "experimental",
              "unsupported_runtimes": "unsupported"}
    for key, status in fields.items():
        values = compat.get(key)
        if values is None and key == "supported_runtimes":  # Optional in the legacy frontmatter.
            continue
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or not values:
            errors.append(f"compatibility.{key} must declare at least one runtime")
            continue
        for value in values:
            environment = canonical_environment(str(value)).lower()
            if matrix.get(environment) != status:
                errors.append(f"compatibility.{key} value {value!r} must match support-matrix status {status!r}")
            reported.add(environment)
    for environment in sorted(set(matrix) - reported):
        errors.append(f"compatibility does not list support-matrix environment {environment!r}")


def parse_hash_profiles(values: object, errors: list[str]) -> dict[str, list[str]]:
    if not isinstance(values, list) or not values:
        errors.append("compatibility.hash_profiles must list maintained hash profiles")
        return {}

    profiles: dict[str, list[str]] = {}
    valid_components = {"core", "book", "ocr"}
    for raw_value in values:
        value = str(raw_value)
        if ":" not in value:
            errors.append(f"compatibility.hash_profiles value {value!r} must use 'profile: components'")
            continue
        profile, raw_components = value.split(":", 1)
        profile = profile.strip()
        if not re.match(r"^[a-z0-9][a-z0-9_.+-]*-py[0-9]{2,3}$", profile):
            errors.append(f"compatibility.hash_profiles profile {profile!r} must include a Python tag like py313")
            continue
        components = [component.strip().lower() for component in raw_components.split(",") if component.strip()]
        if not components:
            errors.append(f"compatibility.hash_profiles profile {profile!r} has no components")
            continue
        unknown = [component for component in components if component not in valid_components]
        if unknown:
            errors.append(
                f"compatibility.hash_profiles profile {profile!r} has unsupported components: "
                f"{', '.join(unknown)}"
            )
            continue
        if profile in profiles or len(components) != len(set(components)):
            errors.append(f"duplicate compatibility.hash_profiles entry or component in {value!r}")
        profiles[profile] = components
    return profiles


def require_hash_profile_files(
    errors: list[str],
    skill_dir: Path,
    profile_register: Path,
    profiles: dict[str, list[str]],
) -> None:
    register_text = profile_register.read_text(encoding="utf-8") if profile_register.is_file() else ""
    maintained = {}
    for line in register_text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[1].casefold() == "supported hash-locked profile":
            maintained[cells[0].strip("`")] = {c.strip().lower() for c in cells[2].split(",")}
    if {profile: set(components) for profile, components in profiles.items()} != maintained:
        errors.append("compatibility.hash_profiles must match all maintained profiles and components "
                      "in references/python-profiles.md")
    for profile, components in profiles.items():
        for component in components:
            path = skill_dir / f"requirements-{component}.{profile}.hashes.txt"
            if not path.is_file():
                errors.append(f"hash profile {profile!r} is missing {path.name}")


def main(argv: list[str]) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    skill_dir = Path(argv[1]) if len(argv) > 1 else repo_root / "skills" / "doc-to-md"
    skill_md = skill_dir / "SKILL.md"
    support_matrix = skill_dir / "references" / "support-matrix.md"
    profile_register = skill_dir / "references" / "python-profiles.md"

    errors: list[str] = []
    if not skill_md.is_file():
        errors.append(f"missing {skill_md}")
    if not support_matrix.is_file():
        errors.append(f"missing {support_matrix}")
    if not profile_register.is_file():
        errors.append(f"missing {profile_register}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    try:
        compat = load_compatibility(skill_dir, frontmatter(skill_md.read_text(encoding="utf-8"), skill_md))
        matrix = parse_support_matrix(support_matrix)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if compat.get("canonical_reference") != "references/support-matrix.md":
        errors.append("compatibility.canonical_reference must be references/support-matrix.md")

    check_runtimes(errors, matrix, compat)
    if "Python minor version" not in str(compat.get("python_profile_policy", "")):
        errors.append("compatibility.python_profile_policy must state the Python minor version boundary")

    profiles = parse_hash_profiles(compat.get("hash_profiles"), errors)
    require_hash_profile_files(errors, skill_dir, profile_register, profiles)

    if errors:
        for error in errors:
            print(f"ERROR: doc-to-md compatibility drift: {error}", file=sys.stderr)
        return 1

    print("OK: doc-to-md compatibility summary matches support-matrix.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
