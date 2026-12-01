#!/usr/bin/env python3
"""Sequential, local fixtures for explicit skill-validation profiles."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import mock


def fingerprint(directory):
    return {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in directory.rglob('*') if path.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', default=sys.executable, help='Existing pinned Python 3.11+ venv interpreter')
    parser.add_argument('--quick-python', default='/opt/anaconda3/bin/python')
    parser.add_argument('--quick-validator', type=Path,
                        default=Path.home() / '.codex/skills/.system/skill-creator/scripts/quick_validate.py')
    parser.add_argument('--results', type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    backend = repo / 'scripts/validate-fpf-skill-format.py'
    dispatcher = repo / 'scripts/codex-validate-skill'
    requirements = backend.with_name('requirements-skill-validation.txt')
    if not args.quick_validator.is_file() or not Path(args.quick_python).is_file():
        parser.error('the configured unchanged quick-validator and interpreter are required for parity fixtures')
    quick_before = hashlib.sha256(args.quick_validator.read_bytes()).hexdigest()
    rows = []
    base_env = dict(os.environ)
    for key in ('CODEX_SKILL_VALIDATION_PYTHON', 'CODEX_SKILL_VALIDATION_BACKEND_DIR',
                'CODEX_QUICK_VALIDATION_PYTHON', 'CODEX_QUICK_VALIDATOR'):
        base_env.pop(key, None)
    base_env.update(CODEX_SKILL_VALIDATION_PYTHON=args.python,
                    CODEX_SKILL_VALIDATION_BACKEND_DIR=str(backend.parent),
                    CODEX_QUICK_VALIDATION_PYTHON=args.quick_python,
                    CODEX_QUICK_VALIDATOR=str(args.quick_validator),
                    PYTHONDONTWRITEBYTECODE='1')

    with tempfile.TemporaryDirectory(prefix='skill-validation-fixtures-') as temp:
        root = Path(temp)
        skill = root / 'external directory with spaces' / 'example'
        skill.mkdir(parents=True)
        document = skill / 'SKILL.md'
        sentinel = root / 'quick-called'
        fake_quick = root / 'unexpected-fallback.py'
        fake_quick.write_text('from pathlib import Path\nPath(' + repr(str(sentinel)) + ').touch()\n')

        def write_skill(extra='', body='# Example\n', description='Format fixture.'):
            document.write_text('---\nname: example\ndescription: ' + json.dumps(description) + '\n'
                                + extra + '---\n' + body, encoding='utf-8')

        def check(name, command, code, contains=None, changes=None):
            before = fingerprint(skill)
            env = dict(base_env)
            env.update(changes or {})
            completed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=20)
            output = completed.stdout + completed.stderr
            checks = {'exit_code': completed.returncode == code,
                      'diagnostic': contains is None or contains in output,
                      'input_unchanged': fingerprint(skill) == before,
                      'no_traceback': 'Traceback' not in output,
                      'no_fallback': not sentinel.exists()}
            row = {'case': name, 'passed': all(checks.values()), 'checks': checks,
                   'exit_code': completed.returncode, 'stdout': completed.stdout.strip(),
                   'stderr': completed.stderr.strip()}
            rows.append(row)
            return row

        direct = [args.python, '-B', str(backend), '--skill-dir', str(skill)]
        profiled = ['sh', str(dispatcher), '--profile', 'fpf', '--skill-dir', str(skill)]
        quick = ['sh', str(dispatcher), '--profile', 'codex-quick', '--skill-dir', str(skill)]
        format_cases = [
            ('compatibility_absent', '', 0, 'checks valid'),
            ('compatibility_string', 'compatibility: Requires Bash\n', 0, 'checks valid'),
            ('compatibility_unicode_500', 'compatibility: ' + 'я' * 500 + '\n', 0, 'checks valid'),
            ('compatibility_unicode_501', 'compatibility: ' + 'я' * 501 + '\n', 1, '500 character limit'),
            ('compatibility_object', 'compatibility:\n  runtime: Bash\n', 1, 'must be a string'),
            ('compatibility_number', 'compatibility: 123\n', 1, 'must be a string'),
            ('compatibility_boolean', 'compatibility: true\n', 1, 'must be a string'),
            ('compatibility_null', 'compatibility: null\n', 1, 'must be a string'),
            ('compatibility_quoted_number', 'compatibility: "123"\n', 0, 'checks valid'),
            ('compatibility_quoted_null', 'compatibility: "null"\n', 0, 'checks valid'),
            ('compatibility_empty', 'compatibility: ""\n', 1, 'must not be empty'),
            ('unknown_frontmatter_key', 'unknown_field: value\n', 1, 'Unexpected fields'),
        ]
        for name, extra, code, diagnostic in format_cases:
            write_skill(extra=extra)
            check(name, direct, code, diagnostic)

        todo_cases = [
            ('body_todo', '[TODO: finish]\n', 'Format fixture.', 1),
            ('body_three_spaces_todo', '   [TODO: finish]\n', 'Format fixture.', 1),
            ('body_four_spaces_todo', '    [TODO: indented code]\n', 'Format fixture.', 0),
            ('inline_todo_mention', 'Explain [TODO: markers] here.\n', 'Format fixture.', 0),
            ('description_todo', '# Example\n', '  [TODO: describe]', 1),
            ('description_todo_mention', '# Example\n', 'Explain TODO markers.', 0),
            ('backtick_fence', '```text\n[TODO: example]\n```\n', 'Format fixture.', 0),
            ('tilde_fence', '~~~text\n[TODO: example]\n~~~\n', 'Format fixture.', 0),
            ('list_prefixed_fence', '- ```text\n[TODO: example]\n  ```\n', 'Format fixture.', 0),
            ('numbered_fence', '1. ```text\n[TODO: example]\n   ```\n', 'Format fixture.', 0),
            ('short_close_keeps_fence', '````\n```\n[TODO: example]\n````\n', 'Format fixture.', 0),
            ('trailing_close_text_keeps_fence', '```\n``` text\n[TODO: example]\n```\n', 'Format fixture.', 0),
            ('different_marker_keeps_fence', '```\n~~~\n[TODO: example]\n```\n', 'Format fixture.', 0),
            ('todo_after_closed_fence', '```\nexample\n```\n[TODO: finish]\n', 'Format fixture.', 1),
        ]
        for name, body, description, code in todo_cases:
            write_skill(body=body, description=description)
            check('fpf_' + name, direct, code)
            check('quick_' + name, quick, code)

        write_skill(extra='compatibility: Requires Bash\n')
        check('profile_fpf_exact_external_spaces', profiled, 0, 'VALIDATION_SKILL_DIR=' + str(skill))
        check('quick_keeps_compatibility_rejection', quick, 1, 'Unexpected key(s)')
        check('explicit_profile_required', ['sh', str(dispatcher), '--skill-dir', str(skill)], 2, 'explicit --profile')
        check('unknown_profile', ['sh', str(dispatcher), '--profile', 'other', '--skill-dir', str(skill)], 2, 'explicit --profile')
        check('skill_directory_required', ['sh', str(dispatcher), '--profile', 'fpf'], 2, '--skill-dir is required')
        check('dispatcher_relative_path_rejected', ['sh', str(dispatcher), '--profile', 'fpf', '--skill-dir', 'example'], 2, 'absolute path')
        check('backend_relative_path_rejected', [args.python, '-B', str(backend), '--skill-dir', 'example'], 2, 'absolute path')
        check('unknown_flag_rejected', profiled + ['--install'], 2, 'unknown argument')
        check('missing_runtime_no_fallback', profiled, 2, 'interpreter unavailable',
              {'CODEX_SKILL_VALIDATION_PYTHON': str(root / 'missing-python'), 'CODEX_QUICK_VALIDATOR': str(fake_quick)})
        check('relative_runtime_override_rejected', profiled, 2, 'absolute path',
              {'CODEX_SKILL_VALIDATION_PYTHON': 'python3'})
        check('missing_backend_no_fallback', profiled, 2, 'validator unavailable',
              {'CODEX_SKILL_VALIDATION_BACKEND_DIR': str(root / 'missing-backend'), 'CODEX_QUICK_VALIDATOR': str(fake_quick)})
        check('anaconda_too_old_for_fpf', profiled, 2, 'Python 3.11 or newer',
              {'CODEX_SKILL_VALIDATION_PYTHON': args.quick_python})
        write_skill(extra='compatibility: ""\n')
        check('format_error_no_fallback', profiled, 1, 'must not be empty',
              {'CODEX_QUICK_VALIDATOR': str(fake_quick)})
        write_skill()
        check('quick_profile_valid', quick, 0, 'Skill is valid!')
        check('missing_skill_directory', [args.python, '-B', str(backend), '--skill-dir', str(root / 'missing-skill')],
              1, 'Not a skill directory')

        faulty_backend = root / 'isolated backend with spaces'
        faulty_backend.mkdir()
        shutil.copyfile(backend, faulty_backend / backend.name)
        dependency_text = requirements.read_text()
        for name, content, expected in (
            ('dependency_pin_mismatch', dependency_text.replace('click==8.5.0', 'click==0.0.0'), 'wrong version of click'),
            ('reference_pin_mismatch', dependency_text.replace('69ef37e9424c0a7ea9dd2293b559e43ec8176379', '0' * 40), 'pinned Git commit'),
            ('incomplete_pin_file', '# no pins\n', 'missing required pins'),
            ('malformed_pin_file', 'click>=8\n', 'unsupported or unpinned'),
            ('missing_pin_file', None, 'toolchain unavailable'),
        ):
            pin_file = faulty_backend / requirements.name
            if content is None:
                pin_file.unlink()
            else:
                pin_file.write_text(content)
            check(name, profiled, 2, expected,
                  {'CODEX_SKILL_VALIDATION_BACKEND_DIR': str(faulty_backend), 'CODEX_QUICK_VALIDATOR': str(fake_quick)})

        check('default_three_release_copies', [args.python, '-B', str(backend)], 0,
              'claude-code/fpf-work-guide: format and authoring checks valid')
        if not all(name in rows[-1]['stdout'] for name in (
                'skills/fpf-work-guide:', 'plugins/fpf-work-guide/skills/fpf-work-guide:', 'claude-code/fpf-work-guide:')):
            rows[-1]['passed'] = False

        # Test malformed metadata through a substitute distribution object,
        # without modifying the real venv or installing any packages.
        spec = importlib.util.spec_from_file_location('validator_under_test', backend)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for bad_provenance in ('[]', '{"vcs_info": []}'):
            with mock.patch.object(module.metadata, 'distribution') as distribution:
                distribution.return_value.read_text.return_value = bad_provenance
                try:
                    module.check_toolchain(requirements)
                except ValueError as error:
                    passed = 'pinned Git commit' in str(error)
                else:
                    passed = False
                rows.append({'case': 'malformed_provenance_' + bad_provenance,
                             'passed': passed, 'scope': 'mocked distribution only'})

    unchanged = hashlib.sha256(args.quick_validator.read_bytes()).hexdigest() == quick_before
    rows.append({'case': 'system_validator_unchanged', 'passed': unchanged})
    report = {'case_count': len(rows), 'passed_count': sum(row['passed'] for row in rows),
              'all_passed': all(row['passed'] for row in rows), 'results': rows,
              'backend_sha256': hashlib.sha256(backend.read_bytes()).hexdigest(),
              'dispatcher_sha256': hashlib.sha256(dispatcher.read_bytes()).hexdigest(),
              'quick_validator_sha256': quick_before,
              'scope': 'Sequential local fixtures; no dependency installation, refresh, LLM, or live skill changes'}
    if args.results:
        args.results.parent.mkdir(parents=True, exist_ok=True)
        args.results.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('case_count', 'passed_count', 'all_passed')}))
    for row in rows:
        if not row['passed']:
            print(json.dumps(row, ensure_ascii=False))
    return 0 if report['all_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
