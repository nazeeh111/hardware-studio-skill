"""Verify a Studio transfer without unpacking it or importing any CAD runtime."""
from itertools import combinations
import re

from project import (MAX_OUTPUT, MAX_SOURCE_ZIP, archive_entries, equal_json,
                     parse_json, read_bytes, sha, validate_sources)

MANIFEST = 'cad-package-manifest.json'
CAPTURE = 'captured-source.zip'
READBACK = 'fresh-process same-kernel readback passed; physical fit untested'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(files):
    return {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in files.items()}


def verify_mesh(digests, stem, row):
    receipt = row.get('stl_export_readback', row.get('stl_export'))
    require(row['stl_check']['passed'] is True and receipt['passed'] is True
            and receipt['exact_byte_replay'] is True, 'Missing successful mesh check for ' + stem)
    raw = stem + '.raw.stl'
    final = stem + '.stl'
    require(receipt['changed'] is (raw in digests)
            and receipt['final_sha256'] == digests[final]
            and receipt['raw_sha256'] == digests.get(raw, digests[final]),
            'Mesh receipt differs from the recorded files for ' + stem)


def check_pairs(instances, report):
    ids = [item['id'] for item in instances]
    require(all(isinstance(item, str) and 0 < len(item) <= 80 for item in ids)
            and len(ids) == len(set(ids)), 'Missing or repeated placement ID.')
    pending = {frozenset(pair) for pair in combinations(ids, 2)}
    require(report['overlap_limit_mm3'] == 0.01 and isinstance(report['pairs'], list)
            and len(report['pairs']) == len(pending), 'Missing pairs or changed interference rule.')
    pairs = []
    for pair in report['pairs']:
        first, second = pair['firstId'], pair['secondId']
        key = frozenset((first, second))
        require(key in pending, 'Unexpected or duplicate placement pair.')
        pending.remove(key)
        gap, overlap = pair['minimum_distance_mm'], pair['overlap_mm3']
        require(all(type(x) in (int, float) and x >= 0 for x in (gap, overlap))
                and pair['interference'] is (overlap > 0.01), 'Pair measurements disagree with the label.')
        pairs.append({'first': first, 'second': second, 'gap_mm': gap,
                      'overlap_mm3': overlap, 'interference': overlap > 0.01})
    expected = 'interference' if any(pair['interference'] for pair in pairs) else 'passed'
    require(report['status'] == expected, 'Assembly status differs from the recorded pairs.')
    return pairs


def check_assembly(spec, report, digests, files):
    assets, instances = spec['assets'], spec['instances']
    require(len(report['assets']) == len(assets) and len(report['instances']) == len(instances)
            and equal_json(report['assembly']['solid_count'], len(instances))
            and report['assembly']['sha256'] == digests['assembly.step'],
            'Assembly inventory or combined STEP differs from its readback.')
    for index, (asset, row) in enumerate(zip(assets, report['assets']), 1):
        name = f'assets/part-{index:03d}'
        require(row['partId'] == asset['partId'] and row['directory'] == name
                and equal_json(asset['source'], parse_json(files[name + '/spec.json'], 'asset'))
                and all(row['sha256'][key] == digests[name + '/' + key]
                        for key in ('spec.json', 'solid.step', 'solid.stl')),
                'Asset identity or file differs from its readback.')
        verify_mesh(digests, name + '/solid', row)
    for index, (inst, row) in enumerate(zip(instances, report['instances']), 1):
        name = f'instance-{index:03d}'
        require(row['id'] == inst['id'] and row['partId'] == inst['partId']
                and row['name'] == name + '.stl'
                and all(row['sha256'][ext] == digests[f'instances/{name}.{ext}'] for ext in ('step', 'stl')),
                'Placement identity or file differs from its readback.')
        verify_mesh(digests, 'instances/' + name, row)
    return check_pairs(instances, report)


def normalized_source(raw, branch):
    """Account for the v1 writers' defaults before comparing captured geometry.

    This is a byte/record check. It deliberately performs no geometric validation.
    """
    if branch == 'tray':
        raw['title'] = str(raw.get('title') or 'Tray study')[:100]
        raw.setdefault('cutouts', [])
        for mount in raw.setdefault('mounts', []):
            for key in ('locatorRadius', 'locatorHeight', 'holeRadius'):
                mount.setdefault(key, None)
        if raw.setdefault('lid', None) is not None:
            raw['lid'].setdefault('window', None)
    else:
        raw['title'] = raw['title'].strip()
        if branch == 'assembly':
            for asset in raw['assets']:
                normalized_source(asset['source'], 'shared-solid')
        else:
            for feature in raw['features'] + raw.setdefault('probes', []):
                if feature.get('operation') == 'fillet':
                    feature.setdefault('tolerance', .01)
                if feature.get('shape') == 'profile':
                    points = feature['points']
                    area = sum(x * v - u * y for (x, y), (u, v) in zip(points, points[1:] + points[:1]))
                    if area < 0:
                        points[1:] = reversed(points[1:])
    return raw


def check_branch(files, entry, source, field, name, branch):
    prefix = f'generated-cad/{branch}/'
    local = {k[len(prefix):]: v for k, v in files.items() if k.startswith(prefix)}
    report = parse_json(local['verification.json'], 'verification')
    build = parse_json(local['build-report.json'], 'build report')
    spec = parse_json(local['spec.json'], 'generated source')
    require(equal_json(normalized_source(parse_json(source, name), branch), spec),
            'Generated source differs from the captured ' + name)
    require(entry['branch'] == branch and entry['project_field'] == field
            and entry['source_entry'] == name and entry['source_sha256'] == sha(source)
            and entry['build_report'] == prefix + 'build-report.json'
            and entry['verification'] == prefix + 'verification.json'
            and entry['strict_mesh_verification'] == (prefix + 'strict-mesh-verification.json' if branch == 'tray' else None)
            and entry['status'] == 'generated and fresh-process readback passed'
            and entry['geometry_status'] == report['status'], 'Incomplete or inconsistent branch: ' + branch)
    digests = {k: sha(v) for k, v in local.items()}
    required = {'spec.json', 'build-report.json'}
    if branch == 'tray':
        require(build['source_spec_sha256'] == sha(source), 'Tray build used a different source.')
        strict = parse_json(local['strict-mesh-verification.json'], 'strict tray mesh')
        stems = {'tray', 'lid'} if spec.get('lid') else {'tray'}
        require(strict['status'] == 'passed' and strict['parts'].keys() == stems,
                'Incomplete strict tray mesh checks.')
        required = {'spec.json', 'layout.svg'}
        for stem in stems:
            required.update((stem + '.step', stem + '.stl'))
            verify_mesh(digests, stem, strict['parts'][stem])
    elif branch == 'shared-solid':
        required.update(('solid.step', 'solid.stl'))
        verify_mesh(digests, 'solid', report)
    checks = report['sha256']
    require(required <= checks.keys() and all(digests[k] == v for k, v in checks.items()),
            'Readback fingerprint mismatch for ' + branch)
    if branch == 'assembly':
        return check_assembly(spec, report, digests, local)
    require(report['status'] == READBACK and equal_json(report['solid_count'], 1),
            'Missing completed solid readback for ' + branch)
    return []


def inspect_handoff(path, original=None, expected=None):
    raw = read_bytes(path, MAX_OUTPUT, 'Handoff')
    files = archive_entries(raw, source=False)
    require(MANIFEST in files and CAPTURE in files, 'Choose a combined Studio project + CAD ZIP.')
    manifest = parse_json(files.pop(MANIFEST), 'manifest')
    capture = files[CAPTURE]
    require(22 <= len(capture) <= MAX_SOURCE_ZIP, 'Captured source exceeds the source limit.')
    source_hash = sha(capture)
    if expected is not None:
        require(re.fullmatch('[0-9a-fA-F]{64}', expected) and source_hash == expected.lower(),
                'Captured source differs from the expected SHA-256.')
    if original is not None:
        require(capture == read_bytes(original, MAX_SOURCE_ZIP, 'Original source'),
                'The supplied source ZIP differs from the exact captured bytes.')
    sources = archive_entries(capture, source=True)
    branches, bindings = validate_sources(sources)
    try:
        require(manifest['schema'] == 'hardware-studio-project-cad-v1'
                and manifest['source_archive_entry'] == CAPTURE
                and manifest['source_archive_sha256'] == source_hash
                and manifest['project_json_sha256'] == sha(sources['project.json']),
                'Source or project identity mismatch.')
        require(equal_json(inventory(files), manifest['files']), 'Handoff inventory, size or hash mismatch.')
        require(equal_json(inventory(sources), manifest['source_entries'])
                and all(files[k] == v for k, v in sources.items()), 'Root and nested source entries differ.')
        roots = tuple(f'generated-cad/{b}/' for _, _, b, _ in branches)
        require(all(k == CAPTURE or k in sources or k.startswith(roots) for k in files),
                'Unexpected source or branch in the handoff.')
        require(equal_json(bindings, manifest['part_bindings'])
                and len(manifest['branches']) == len(branches), 'Part bindings or CAD branch count changed.')
        rows, pairs = [], []
        for (field, name, branch, _), entry in zip(branches, manifest['branches']):
            pairs.extend(check_branch(files, entry, sources[name], field, name, branch))
            rows.append({'branch': branch, 'status': entry['geometry_status'], 'source': name})
        status = 'interference' if any(pair['interference'] for pair in pairs) else 'passed'
        require(manifest['status'] == status, 'Handoff status contradicts its interference report.')
    except (KeyError, IndexError, AttributeError, TypeError) as error:
        raise ValueError('Required source, placement, CAD file or verification field is missing or malformed.') from error
    return {'schema': 'hardware-studio-handoff-check-v1', 'archive_sha256': sha(raw),
            'archive_bytes': len(raw), 'payloads': len(files), 'source_entries': len(sources),
            'source_archive_sha256': source_hash, 'external_source_matched': original is not None or expected is not None,
            'project_json_sha256': manifest['project_json_sha256'], 'branches': rows,
            'recorded_status': status, 'pairs': pairs,
            'limits': 'Checks archive and recorded evidence only. No CAD recomputation, authentication or physical validation.'}
