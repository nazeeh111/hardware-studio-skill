"""Recipient checks run with Python alone against the retained native exports."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
import zipfile

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parents[1]
SMALL = ROOT / 'docs/presentation/checked-cad.zip'
SAMPLES = ROOT / 'examples/project-cad-handoff'
sys.path.insert(0, str(TOOLS))
from handoff import MANIFEST, inspect_handoff, inventory  # noqa: E402
from project import archive_entries, sha  # noqa: E402


class TestHandoff(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = archive_entries(SMALL.read_bytes(), source=False)
        self.manifest = json.loads(self.files.pop(MANIFEST))

    def edited(self, *, update=False):
        path = self.root / 'revision.zip'
        if update:
            self.manifest['files'] = inventory(self.files)
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for filename, data in self.files.items():
                archive.writestr(filename, data)
            archive.writestr(MANIFEST, json.dumps(self.manifest))
        return path

    def test_every_retained_completed_handoff(self):
        for path in [SMALL, *SAMPLES.glob('*.zip')]:
            with self.subTest(path=path.name):
                report = inspect_handoff(path)
                self.assertEqual(report['archive_sha256'], sha(path.read_bytes()))
                self.assertEqual(report['payloads'], 23 if path == SMALL else 45)
                self.assertEqual(len(report['pairs']), 1 if path == SMALL else 10)
                self.assertEqual(report['recorded_status'],
                                 'interference' if path.name == 'interference-bundle.zip' else 'passed')
        self.assertEqual(inspect_handoff(SMALL)['pairs'][0]['gap_mm'], 3)
        self.assertGreater(inspect_handoff(SAMPLES/'interference-bundle.zip')['pairs'][0]['overlap_mm3'], 4093)

    def test_external_source_is_optional_and_must_match_exact_bytes(self):
        source = SMALL.with_name('captured-source.zip')
        result = inspect_handoff(SMALL, source, sha(source.read_bytes()))
        self.assertTrue(result['external_source_matched'])
        with self.assertRaisesRegex(ValueError, 'source ZIP differs'):
            inspect_handoff(SMALL, SMALL)
        with self.assertRaisesRegex(ValueError, 'expected SHA'):
            inspect_handoff(SMALL, expected='1' * 64)
        with self.assertRaisesRegex(ValueError, 'combined'):
            inspect_handoff(source)

    def test_inventory_and_captured_root_are_independent_checks(self):
        self.files['review.txt'] += b'Another revision'
        with self.assertRaisesRegex(ValueError, 'inventory'):
            inspect_handoff(self.edited())
        with self.assertRaisesRegex(ValueError, 'nested source'):
            inspect_handoff(self.edited(update=True))

    def test_generated_file_does_not_become_valid_when_outer_hash_changes(self):
        self.files['generated-cad/assembly/instances/instance-002.step'] += b'changed'
        with self.assertRaisesRegex(ValueError, 'Placement identity'):
            inspect_handoff(self.edited(update=True))

    def test_reject_shifted_placement_even_if_both_file_hashes_are_updated(self):
        spec_name = 'generated-cad/assembly/spec.json'
        spec = json.loads(self.files[spec_name])
        spec['instances'][1]['position'][0] = 9
        self.files[spec_name] = json.dumps(spec).encode()
        name = 'generated-cad/assembly/verification.json'
        verification = json.loads(self.files[name])
        verification['sha256']['spec.json'] = sha(self.files[spec_name])
        self.files[name] = json.dumps(verification).encode()
        with self.assertRaisesRegex(ValueError, 'Generated source'):
            inspect_handoff(self.edited(update=True))

    def test_inconsistent_branch_status_manifest_and_pair_are_refused(self):
        self.manifest['status'] = 'interference'
        with self.assertRaisesRegex(ValueError, 'status'):
            inspect_handoff(self.edited())
        self.manifest['status'] = 'passed'
        name = 'generated-cad/assembly/verification.json'
        original = self.files[name]
        for edits in ([], [{'firstId':'spacer-a', 'secondId':'spacer-b', 'overlap_mm3':32,
                            'minimum_distance_mm':0, 'interference':False}]):
            record = json.loads(original)
            record['pairs'] = edits
            self.files[name] = json.dumps(record).encode()
            with self.assertRaises(ValueError):
                inspect_handoff(self.edited(update=True))
        self.files[name] = original
        self.manifest['branches'] = []
        with self.assertRaisesRegex(ValueError, 'branch count'):
            inspect_handoff(self.edited(update=True))

    def test_cli_is_read_only_and_preserves_both_receipt_and_source(self):
        target = self.root / 'handoff.html'
        previous = SMALL.read_bytes()
        cmd = [sys.executable, '-B', '-S', str(TOOLS/'project.py'), '--check', str(SMALL),
               '--html', str(target)]
        result = subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(json.loads(result.stdout)['archive_sha256'], sha(previous))
        data = target.read_bytes()
        self.assertIn(sha(previous).encode(), data)
        self.assertNotIn(b'notes', data)
        self.assertNotIn(b'https://', data)
        conflict = subprocess.run(cmd, capture_output=True)
        self.assertEqual(conflict.returncode, 1)
        self.assertIn('existing receipt', json.loads(conflict.stderr)['error'])
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(SMALL.read_bytes(), previous)
        self.assertEqual(list(self.root.iterdir()), [target])
