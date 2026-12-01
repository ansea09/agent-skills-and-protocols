#!/usr/bin/env python3
"""Exercise plugin prompts and source/bundle comparison in disposable fixtures."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--results', type=Path, help='Optional JSON evidence destination')
    args = parser.parse_args()
    repo = args.repo.resolve()
    validator = repo / 'scripts/validate-plugins.sh'
    support = repo / 'scripts/lib/skills-publication.sh'
    manifest_path = repo / 'plugins/doc-to-md/.codex-plugin/plugin.json'
    source_manifest = json.loads(manifest_path.read_text())
    missing = object()
    # Expected outcomes are from the public prompt contract, not the validator.
    cases = [
        ('candidate_manifest', source_manifest['interface']['defaultPrompt'], True, None),
        ('optional_field_absent', missing, True, None),
        ('optional_field_null', None, True, None),
        ('empty_array', [], True, None),
        ('empty_string', [''], True, None),
        ('three_empty_strings', ['', '', ''], True, None),
        ('three_prompts', ['First', 'Second', 'Third'], True, None),
        ('ascii_512', ['A' * 512], True, None),
        ('cyrillic_512', ['я' * 512], True, None),
        ('astral_emoji_512', ['😀' * 512], True, None),
        ('combining_512_codepoints', ['e\u0301' * 256], True, None),
        ('four_prompts', ['First', 'Second', 'Third', 'Fourth'], False, 'at most 3 prompts'),
        ('string_instead_of_array', 'First', False, 'must be an array of strings or null'),
        ('object_instead_of_array', {'text': 'First'}, False, 'must be an array of strings or null'),
        ('integer_instead_of_array', 1, False, 'must be an array of strings or null'),
        ('boolean_instead_of_array', False, False, 'must be an array of strings or null'),
        ('null_element', [None], False, 'defaultPrompt[0] must be a string'),
        ('boolean_element', [True], False, 'defaultPrompt[0] must be a string'),
        ('object_element', [{'text': 'First'}], False, 'defaultPrompt[0] must be a string'),
        ('nested_array_element', [['First']], False, 'defaultPrompt[0] must be a string'),
        ('mixed_string_integer', ['First', 2], False, 'defaultPrompt[1] must be a string'),
        ('ascii_513', ['A' * 513], False, 'at most 512 characters'),
        ('cyrillic_513', ['я' * 513], False, 'at most 512 characters'),
        ('astral_emoji_513', ['😀' * 513], False, 'at most 512 characters'),
        ('combining_514_codepoints', ['e\u0301' * 257], False, 'at most 512 characters'),
    ]
    result = {
        'tested_at_utc': datetime.now(timezone.utc).isoformat(),
        'validator': str(validator),
        'validator_sha256': hashlib.sha256(validator.read_bytes()).hexdigest(),
        'manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        'scope': 'Actual shell validator, isolated minimal valid plugin fixtures; no conversion runtime or app-server',
        'results': [],
    }
    env = dict(os.environ)
    env.pop('PLUGINS_VALIDATE_ONLY', None)
    env['PLUGINS_VALIDATE_ONLY'] = 'doc-to-md'
    with tempfile.TemporaryDirectory(prefix='plugin-prompt-contract-') as temp:
        fixture = Path(temp)
        for relative, original in (
            ('scripts/validate-plugins.sh', validator),
            ('scripts/lib/skills-publication.sh', support),
        ):
            target = fixture / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
        plugin = fixture / 'plugins/doc-to-md'
        (plugin / '.codex-plugin').mkdir(parents=True)
        skill = plugin / 'skills/doc-to-md'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: doc-to-md\ndescription: Test fixture.\n---\n')
        marketplace = fixture / '.agents/plugins/marketplace.json'
        marketplace.parent.mkdir(parents=True)
        marketplace.write_text(json.dumps({
            'name': 'fixture-marketplace',
            'plugins': [{'name': 'doc-to-md',
                         'source': {'source': 'local', 'path': './plugins/doc-to-md'},
                         'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'}}],
        }))
        def check_fixture(name, accepted, diagnostic):
            completed = subprocess.run(['sh', str(fixture / 'scripts/validate-plugins.sh')],
                                       cwd=fixture, env=env, capture_output=True, text=True, timeout=10)
            output = completed.stdout + completed.stderr
            assertions = {
                'expected_exit': completed.returncode == (0 if accepted else 1),
                'expected_diagnostic': diagnostic is None or diagnostic in output,
                'no_traceback': 'Traceback' not in output,
                'success_message': (not accepted) or 'OK: plugins passed structural validation' in output,
            }
            result['results'].append({'case': name, 'expected_acceptance': accepted,
                                      'returncode': completed.returncode, 'assertions': assertions,
                                      'passed': all(assertions.values()),
                                      'stdout': completed.stdout.strip(), 'stderr': completed.stderr.strip()})

        for name, value, accepted, diagnostic in cases:
            manifest = copy.deepcopy(source_manifest)
            if value is missing:
                manifest['interface'].pop('defaultPrompt', None)
            else:
                manifest['interface']['defaultPrompt'] = value
            (plugin / '.codex-plugin/plugin.json').write_text(json.dumps(manifest, ensure_ascii=False))
            check_fixture(name, accepted, diagnostic)


        # Generated Python caches must not mask substantive source/bundle drift.
        (plugin / '.codex-plugin/plugin.json').write_text(json.dumps(source_manifest, ensure_ascii=False))
        (skill / 'scripts').mkdir()
        (skill / 'scripts/convert.py').write_text('VALUE = 1\n')
        staged = fixture / 'skills/doc-to-md'
        staged.parent.mkdir()
        copy_cases = [
            ('source_bundle_identical', {}, True),
            ('source_bytecode_cache_ignored', {'scripts/__pycache__/convert.cpython-313.pyc': b'generated cache'}, True),
            ('source_standalone_pyc_ignored', {'scripts/convert.pyc': b'generated cache'}, True),
            ('substantive_python_difference_rejected', {'scripts/convert.py': b'VALUE = 2\n'}, False),
            ('source_only_python_file_rejected', {'scripts/new_helper.py': b'HELPER = True\n'}, False),
            ('cache_does_not_hide_source_difference', {
                'scripts/__pycache__/convert.cpython-313.pyc': b'generated cache',
                'scripts/convert.py': b'VALUE = 2\n',
            }, False),
        ]
        for name, changed_files, accepted in copy_cases:
            if staged.exists():
                shutil.rmtree(staged)
            shutil.copytree(skill, staged)
            for relative, payload in changed_files.items():
                target = staged / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            diagnostic = None if accepted else "bundled skill 'doc-to-md' differs from skills/doc-to-md"
            check_fixture(name, accepted, diagnostic)
    result['case_count'] = len(result['results'])
    result['passed_count'] = sum(row['passed'] for row in result['results'])
    result['all_passed'] = result['passed_count'] == result['case_count']
    if args.results:
        args.results.parent.mkdir(parents=True, exist_ok=True)
        args.results.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: result[key] for key in ('case_count', 'passed_count', 'all_passed')}))
    for row in result['results']:
        if not row['passed']:
            print(json.dumps(row, ensure_ascii=False))
    raise SystemExit(0 if result['all_passed'] else 1)


if __name__ == '__main__':
    main()
