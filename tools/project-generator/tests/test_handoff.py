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

    def test_full_inventory_does_not_override_failed_readback(self):
        source = archive_entries((SAMPLES/'actual-browser-bundle.zip').read_bytes(), source=False)
        manifest = json.loads(source.pop(MANIFEST))
        expected = sha(source['captured-source.zip'])
        examples = [
            ('assembly/verification', ['readback'], 'failed'),
            ('assembly/verification', ['readback'], None),
            ('tray/build-report', ['solid_valid'], False),
            ('tray/verification', ['lid'], None),
            ('tray/verification', ['lid', 'seated_overlap_mm3'], 2),
            ('tray/verification', ['lid', 'shifted_overlap_mm3'], 0),
            ('tray/verification', ['lid', 'window', 'aperture_probe_overlap_mm3'], 1),
            ('tray/strict-mesh-verification', ['parts', 'lid', 'stl_export', 'final_sha256'], '0'*64),
            ('tray/strict-mesh-verification', ['parts', 'lid', 'stl_export_readback', 'exact_byte_replay'], False),
            ('shared-solid/verification', ['rebuilt_source'], None),
            ('shared-solid/verification', ['rebuilt_source', 'matched'], False),
            ('shared-solid/verification', ['rebuilt_source', 'symmetric_difference_mm3'], 3),
            ('shared-solid/verification', ['stl_check', 'closed_oriented_topology'], False),
        ]
        for key, value in [('checked_triangle_centers', 0), ('step_surface_witnesses', []),
                           ('maximum_center_distance_mm', .2), ('volume_tolerance_mm3', 1e9)]:
            examples.append(('assembly/verification', ['instances', 0, 'stl_check', key], value))
        self.manifest = dict(manifest, readback='failed')
        self.files = source
        with self.assertRaisesRegex(ValueError, 'readback'):
            inspect_handoff(self.edited(update=True), expected=expected)
        self.manifest = manifest
        for document, keys, value in examples:
            with self.subTest(document=document, keys=keys):
                self.files = source.copy()
                path = 'generated-cad/' + document + '.json'
                record = json.loads(source[path])
                target = record
                for key in keys[:-1]:
                    target = target[key]
                if value is None:
                    del target[keys[-1]]
                else:
                    target[keys[-1]] = value
                self.files[path] = json.dumps(record).encode()
                with self.assertRaisesRegex(ValueError, document.split('/')[0]):
                    inspect_handoff(self.edited(update=True), expected=expected)

    def test_unbound_geometry_and_existing_receipt(self):
        folder = 'generated-cad/assembly/instances/'
        self.files[folder+'instance-003.stl'] = self.files[folder+'instance-001.stl']
        target = self.root/'prior.html'
        target.write_bytes(b'previous')
        result = subprocess.run([sys.executable, '-B', '-S', str(TOOLS/'project.py'), '--check',
                                 str(self.edited(update=True)), '--html', str(target)], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('assembly', json.loads(result.stderr)['error'])
        self.assertFalse(result.stdout)
        self.assertEqual(target.read_bytes(), b'previous')

    def test_preserved_normalization_replays_only_zero_area_removals(self):
        # Extend a retained test fixture with a degenerate copy of its first facet.
        # Both variants have consistent hashes, counts and a purported passing replay.
        stem = 'generated-cad/assembly/'
        final = self.files[stem+'instances/instance-001.stl']
        count = int.from_bytes(final[80:84], 'little')
        built = json.loads(self.files[stem+'build-report.json'])
        verified = json.loads(self.files[stem+'verification.json'])
        export = built['instance_exports'][0]['stl_export']
        replay = verified['instances'][0]['stl_export']
        for zero in (True, False):
            facet = bytearray(final[84:134])
            if zero:
                facet[24:36] = facet[12:24]
            raw = final[:80] + (count+1).to_bytes(4, 'little') + final[84:] + facet
            self.files[stem+'instances/instance-001.raw.stl'] = raw
            for record in (export, replay):
                record.update(changed=True, raw_file='instance-001.raw.stl', raw_sha256=sha(raw),
                              source_triangles=count+1)
            export['removed_zero_area_facets'] = replay['replayed_zero_area_removals'] = 1
            self.files[stem+'build-report.json'] = json.dumps(built).encode()
            verified['sha256']['build-report.json'] = sha(self.files[stem+'build-report.json'])
            self.files[stem+'verification.json'] = json.dumps(verified).encode()
            if zero:
                self.assertEqual(inspect_handoff(self.edited(update=True))['recorded_status'], 'passed')
            else:
                with self.assertRaisesRegex(ValueError, 'mesh evidence'):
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
