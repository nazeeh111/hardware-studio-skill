"""Verify a Studio transfer without unpacking it or importing any CAD runtime."""
from itertools import combinations
import math
import re
import sys

from project import (TOOLS, MAX_OUTPUT, MAX_SOURCE_ZIP, archive_entries, equal_json,
                     parse_json, read_bytes, sha, validate_sources)

sys.path.insert(0, str(TOOLS / 'solid-generator'))
from mesh_check import CENTER_TOLERANCE_MM, WELD_MM, verify_export_bytes  # noqa: E402

MANIFEST = 'cad-package-manifest.json'
CAPTURE = 'captured-source.zip'
READBACK = 'fresh-process same-kernel readback passed; physical fit untested'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(files):
    return {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in files.items()}


def numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def close_to(x, y, *, rel=1e-5, absolute=.01):
    return numeric(x) and numeric(y) and math.isclose(x, y, rel_tol=rel, abs_tol=absolute)


def close_vector(a, b, tolerance):
    return len(a) == len(b) == 3 and all(close_to(x, y, rel=0, absolute=tolerance) for x, y in zip(a, b))


def verify_surface(check, count, volume):
    """Reconcile the recorded measurements. No geometric assertions from pass flags alone."""
    require(check['passed'] is True and check['closed_oriented_topology'] is True
            and type(check['boundary_components']) is int
            and 0 < check['boundary_components'] == check['step_boundary_shells']
            and type(check['step_boundary_shells']) is int
            and check['vertex_weld_tolerance_mm'] == WELD_MM,
            'Incomplete or failed mesh topology check.')
    require(all(type(check[key]) is int and check[key] == count
                for key in ('stl_triangles', 'checked_triangle_centers'))
            and type(check['maximum_center_triangle']) is int
            and 0 <= check['maximum_center_triangle'] < count
            and check['center_tolerance_mm'] == CENTER_TOLERANCE_MM
            and numeric(check['maximum_center_distance_mm'])
            and 0 <= check['maximum_center_distance_mm'] <= CENTER_TOLERANCE_MM,
            'Incomplete or failed mesh center checks.')
    signed, step = check['signed_volume_mm3'], check['step_volume_mm3']
    area = check['step_boundary_area_mm2']
    require(all(numeric(x) and x > 0 for x in (signed, step, volume, area))
            and close_to(step, volume, rel=1e-9, absolute=1e-9)
            and equal_json(check['volume_difference_mm3'], abs(signed-step))
            and equal_json(check['volume_tolerance_mm3'], max(.01, area * CENTER_TOLERANCE_MM))
            and check['volume_difference_mm3'] <= check['volume_tolerance_mm3'],
            'Mesh and STEP volume checks disagree.')
    samples = check['step_surface_witnesses']
    faces = check['step_faces_checked']
    require(isinstance(samples, list) and type(faces) is int and 0 < faces <= len(samples)
            and all(type(p['face']) is int and numeric(p['distance_mm'])
                    and 0 <= p['distance_mm'] <= CENTER_TOLERANCE_MM
                    and p['kind'] in ('trimmed-face interior parameter sample',
                                      'trimmed-face boundary vertex fallback')
                    and len(p['point_mm']) == 3 and all(map(numeric, p['point_mm']))
                    for p in samples)
            and {p['face'] for p in samples} == set(range(faces))
            and equal_json(check['maximum_face_witness_distance_mm'], max(p['distance_mm'] for p in samples)),
            'Missing or inconsistent STEP surface samples.')


def verify_mesh(files, stem, readback, export, strict=None):
    """Bind original export, recorded replay and surface check to the same STL."""
    final, raw = stem + '.stl', stem + '.raw.stl'
    try:
        replay = verify_export_bytes(files[final], files.get(raw), raw.rsplit('/', 1)[-1], export)
        record = readback if strict is None else strict
        saved = record['stl_export' if strict is None else 'stl_export_readback']
        count = replay['final_triangles']
        require(equal_json(replay, saved) and type(readback['stl_triangles']) is int
                and readback['stl_triangles'] == count, 'Export and recorded replay disagree.')
        verify_surface(record['stl_check'], count, readback['volume_mm3'])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError('Missing or inconsistent mesh evidence for ' + stem + '.') from error
    paths = {stem + '.step', final}
    if replay['changed']:
        paths.add(raw)
    return paths


def verify_solid(spec, build, report):
    """Check feature identity and the material and void probes requested by the source."""
    history = build['feature_history']
    require([(f['id'], f['operation']) for f in spec['features']] ==
            [(f['id'], f['operation']) for f in history]
            and close_to(history[-1]['volume_mm3'], report['volume_mm3']),
            'Feature history or final volume differs from the requested solid.')
    for row in (build, report):
        require(len(spec['probes']) == len(row['probes']), 'Incomplete probe results.')
        for probe, result in zip(spec['probes'], row['probes']):
            fraction = result['material_fraction']
            require(result['id'] == probe['id'] and result['expect'] == probe['expect']
                    and result['passed'] is True and numeric(fraction)
                    and (fraction >= .999 if probe['expect'] == 'material' else fraction <= .001),
                    'Missing or failed material probe.')


def verify_dimensions(build, report, span):
    require(type(report['solid_count']) is int and report['solid_count'] == 1
            and close_to(build['volume_mm3'], report['volume_mm3'])
            and all(close_vector(candidate, span, .03) for candidate in
                    (build['outer_span_mm'], report['outer_span_mm'], report['stl_outer_span_mm'])),
            'Solid count, dimensions or volume disagree.')


def verify_tray(spec, build, report):
    require(build['status'] == 'kernel-valid; physical fit untested' and build['solid_valid'] is True
            and build['units'] == 'mm' and build['vendor_models_included'] is False
            and equal_json(build['mount_count'], len(spec['mounts']))
            and equal_json(build['cutout_count'], len(spec['cutouts'])), 'Invalid tray build.')
    span = [spec['outer'][k] for k in ('length', 'width', 'height')]
    verify_dimensions(build, report, span)
    lid = spec.get('lid')
    if lid is None:
        require(report['lid'] is None and build['lid'] is None, 'Unexpected lid evidence.')
        return {'tray': report}
    saved, checked = build['lid'], report['lid']
    margin = lid['clearance'] + lid['skirtWall']
    verify_dimensions(saved, checked, [span[0]+2*margin, span[1]+2*margin, lid['thickness']+lid['skirtDepth']])
    require(all(numeric(row['seated_overlap_mm3']) and 0 <= row['seated_overlap_mm3'] <= .01
                and equal_json(row['nominal_side_clearance_mm'], lid['clearance']) for row in (saved, checked))
            and numeric(checked['shifted_overlap_mm3']) and checked['shifted_overlap_mm3'] > .01,
            'Failed lid fit or shifted control.')
    window = checked['window']
    require(equal_json(saved['window'], lid['window']), 'Lid window differs from the source.')
    if lid['window'] is None:
        require(window is None, 'Unexpected lid window.')
    else:
        require(equal_json(window['opening_mm'], lid['window'])
                and numeric(window['aperture_probe_overlap_mm3'])
                and 0 <= window['aperture_probe_overlap_mm3'] <= .01
                and numeric(window['neighbor_plate_probe_overlap_mm3'])
                and window['neighbor_plate_probe_overlap_mm3'] >= .05, 'Failed lid window evidence.')
    return {'tray': report, 'lid': checked}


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


def check_assembly(spec, build, report, digests, files, expected):
    assets, instances = spec['assets'], spec['instances']
    require(report['readback'] == 'fresh-process same-kernel source and placement readback passed',
            'Missing completed assembly readback.')
    require(len(build['assets']) == len(report['assets']) == len(assets)
            and len(build['instance_exports']) == len(report['instances']) == len(instances)
            and close_to(build['volume_mm3'], report['assembly']['volume_mm3'], rel=1e-6, absolute=.001)
            and equal_json(report['assembly']['solid_count'], len(instances))
            and report['assembly']['sha256'] == digests['assembly.step'],
            'Assembly inventory or combined STEP differs from its readback.')
    for index, (asset, row) in enumerate(zip(assets, report['assets']), 1):
        name = f'assets/part-{index:03d}'
        built = build['assets'][index-1]
        require(built['partId'] == row['partId'] == asset['partId'] and row['directory'] == name
                and equal_json(asset['source'], parse_json(files[name + '/spec.json'], 'asset'))
                and all(row['sha256'][key] == digests[name + '/' + key]
                        for key in ('spec.json', 'solid.step', 'solid.stl')),
                'Asset identity or file differs from its readback.')
        verify_solid(asset['source'], built, row)
        expected.add(name + '/spec.json')
        expected.update(verify_mesh(files, name + '/solid', row, built['stl_export']))
    for index, (inst, row) in enumerate(zip(instances, report['instances']), 1):
        name = f'instance-{index:03d}'
        built = build['instance_exports'][index-1]
        require(built['id'] == row['id'] == inst['id'] and row['partId'] == inst['partId']
                and row['name'] == name + '.stl'
                and all(row['sha256'][ext] == digests[f'instances/{name}.{ext}'] for ext in ('step', 'stl')),
                'Placement identity or file differs from its readback.')
        expected.update(verify_mesh(files, 'instances/' + name, row, built['stl_export']))
    for row in report['assets'] + report['instances']:
        require(all(close_vector(row[key], row['stl_' + key], .05) for key in ('min_mm', 'max_mm')),
                'Placement or asset mesh bounds disagree.')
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
    expected = {'spec.json', 'build-report.json', 'verification.json'}
    required = {'spec.json', 'build-report.json'}
    pairs = []
    if branch == 'assembly':
        expected.add('assembly.step')
        pairs = check_assembly(spec, build, report, digests, local, expected)
    else:
        require(report['status'] == READBACK, 'Missing completed solid readback.')
    if branch == 'tray':
        require(build['source_spec_sha256'] == sha(source), 'Tray build used a different source.')
        parts = verify_tray(spec, build, report)
        strict = parse_json(local['strict-mesh-verification.json'], 'strict tray mesh')
        require(strict['status'] == 'passed' and strict['parts'].keys() == parts.keys(),
                'Incomplete strict tray mesh checks.')
        required = {'spec.json', 'layout.svg'}
        expected.update(('strict-mesh-verification.json', 'layout.svg'))
        for stem, part in parts.items():
            record = strict['parts'][stem]
            expected.update(verify_mesh(local, stem, part, record['stl_export'], record))
            required.update((stem + '.step', stem + '.stl'))
    elif branch == 'shared-solid':
        verify_dimensions(build, report, build['outer_span_mm'])
        verify_solid(spec, build, report)
        curved = any(f.get('operation') == 'fillet' or f.get('shape') == 'curve'
                     for f in spec['features'] + spec['probes'])
        if curved or 'rebuilt_source' in report:
            rebuilt = report['rebuilt_source']
            require(rebuilt['matched'] is True and numeric(rebuilt['symmetric_difference_mm3'])
                    and close_to(rebuilt['tolerance_mm3'], max(.01, build['volume_mm3']*1e-6),
                                 rel=1e-6, absolute=1e-9)
                    and 0 <= rebuilt['symmetric_difference_mm3'] <= rebuilt['tolerance_mm3'],
                    'Failed source reconstruction.')
        meshes = verify_mesh(local, 'solid', report, build['stl_export'])
        required.update(meshes)
        expected.update(meshes)
    require(local.keys() == expected, 'Unexpected or missing generated file.')
    require(report['sha256'] == {k: digests[k] for k in required}, 'Readback fingerprint mismatch.')
    return pairs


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
        require(manifest.get('readback') == 'All requested CAD branches generated and fresh-process readback passed.',
                'Missing or failed handoff readback.')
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
            try:
                pairs.extend(check_branch(files, entry, sources[name], field, name, branch))
            except ValueError as error:
                raise ValueError(f'{branch} verification failed. {error}') from error
            except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as error:
                raise ValueError(f'Missing or malformed {branch} verification evidence.') from error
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
