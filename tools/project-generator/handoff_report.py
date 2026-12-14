"""A standalone recipient receipt. No source notes, external assets or analytics."""
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
import os


def label(branch):
    return {'tray': 'Tray', 'shared-solid': 'Shared solid', 'assembly': 'Assembly'}[branch]


def value(number):
    return str(number).removesuffix('.0')


def render(report):
    pairs = sorted(report['pairs'], key=lambda p: (-p['overlap_mm3'], p['gap_mm']))
    hits = sum(pair['interference'] for pair in pairs)
    if hits:
        title = 'Interference recorded'
        figure = f'{value(pairs[0]["overlap_mm3"])} mm³'
        metric = 'Largest recorded overlap'
    elif pairs:
        title = 'No pair exceeded the limit'
        figure = f'{value(min(pair["gap_mm"] for pair in pairs))} mm'
        metric = 'Minimum recorded distance'
    else:
        title = 'No placed pair to compare'
        figure = '—'
        metric = 'Pairwise checks unavailable'
    branches = ''.join(
        f'<li><b>{label(entry["branch"])}</b> · {escape(entry["source"])}</li>'
        for entry in report['branches'])
    rows = ''.join(
        f'<li class="{"hit" if p["interference"] else ""}">'
        f'<div><strong>{escape(p["first"])} <span>↔</span> {escape(p["second"])}</strong>'
        f'<small>{"Interference" if p["interference"] else "Within recorded limit"}</small></div>'
        f'<div><small>Distance</small>{value(p["gap_mm"])} mm</div>'
        f'<div><small>Overlap</small>{value(p["overlap_mm3"])} mm³</div></li>'
        for p in pairs)
    binding = ('Matched an external source ZIP or fingerprint.' if report['external_source_matched']
               else 'Checked the nested source only. No external source was supplied.')
    details = f'<ol>{rows}</ol>' if rows else '<p>Only explicitly placed instances participate.</p>'
    body = f"""
<header><div class="mark">H<span>+</span></div> HARDWARE / STUDIO <span class="edition">CAD HANDOFF · V1</span></header>
<main>
<section class="lead {'warning' if hits else ''}">
 <div><p class="kicker">Recorded assembly result</p><h1>{title}</h1></div>
 <div class="reading"><small>{metric}</small><b>{figure}</b></div>
</section>
<p class="context">The file inventory and checked readback fields agree. The checker replayed the mesh export bytes.
Geometry measurements come from saved reports. Physical fit remains untested. Contact and small overlaps can fall within the limit.</p>
<section class="transfer">
 <div><h2>Compare a received ZIP</h2><p>Choose the combined package. Its SHA-256 is computed on this device.
 Neither the project nor its files leave your browser.</p></div>
 <div><label for="archive">Project + CAD ZIP</label>
 <input id="archive" type="file" accept=".zip,application/zip" data-size="{report['archive_bytes']}">
 <p role="status" id="match" aria-live="polite">Waiting for your file.</p></div>
</section>
<section>
 <p class="kicker">01 / Evidence</p>
 <h2>{len(pairs)} placement {'pair' if len(pairs) == 1 else 'pairs'} · {hits} above the limit</h2>
 <p>Only overlaps strictly greater than 0.01 mm³ count as interference. Distances and volumes
 come from the saved readback. Unplaced assets are excluded.</p>
 {details}
</section>
<section>
 <p class="kicker">02 / Contents</p>
 <h2>{report['payloads']} payloads · {report['source_entries']} original source files</h2>
 <p>{binding}</p><ul>{branches}</ul>
 <dl><dt>Combined ZIP · {report['archive_bytes']:,} bytes · SHA-256</dt>
 <dd id="archive-sha">{report['archive_sha256']}</dd>
 <dt>Captured source ZIP · SHA-256</dt><dd>{report['source_archive_sha256']}</dd>
 <dt>Project JSON · SHA-256</dt><dd>{report['project_json_sha256']}</dd></dl>
</section>
<footer><h2>Repeat the check</h2>
<p>From the Hardware Studio repository, run this command with your own ZIP filename.</p>
<code>python3 tools/project-generator/project.py --check handoff.zip</code>
<p>Compare fingerprints through an independent channel. Hashes cannot authenticate who made the
files. Same-kernel readback cannot establish manufacturing tolerances, strength or electrical behavior.</p></footer>
</main>
"""
    return Path(__file__).with_name('receipt.html').read_text(encoding='utf-8').replace('<!--RESULT-->', body)


def write_report(path, report):
    """Publish complete bytes only if the requested path is still available."""
    if path.exists() or path.is_symlink():
        raise ValueError('Choose a new --html path. The existing receipt was kept.')
    data = render(report).encode('utf-8')
    with NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(data)
        staged.flush()
        os.link(staged.name, path)
