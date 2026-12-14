# One project and CAD handoff

This local compiler takes the studio's existing **project source ZIP** and adds
actual checked STEP/STL artifacts for every non-null CAD branch. It preserves
every original source entry byte for byte, including project JSON, planning
documents, CSV files, diagrams and optional reference image/sketch.

```sh
.cad-runtime/bin/python tools/project-generator/project.py \
  --source-zip /absolute/path/to/project-package.zip \
  --out /absolute/path/to/absent-project-cad.zip
```

The destination must be absent and its parent must exist. Success publishes the
complete ZIP atomically without overwriting a destination created during the
build. Any rejected branch prevents the complete output. Input files and prior
outputs remain unchanged.

## Source and binding checks

The input must contain the existing export's nine required files:
`project.json`, `README.md`, `bill-of-materials.csv`, `connections.csv`,
`mounting.csv`, `build-plan.txt`, `wiring.svg`, `assembly.svg` and `review.txt`.
Optional `tray-spec.json`, `solid-spec.json` and `assembly-spec.json` must match
their respective project CAD fields. Ordered `cad-sources/part-001.json` through
`part-008.json` must match the assembly assets. Missing, mismatched or orphan
sidecars reject. At least one CAD branch is required.

Every assembly asset and instance must reference an actual project part, with
the existing generator's valid bounded placements. At least one instance is
required. Unplaced assets are preserved and checked as local solids, explicitly
marked `placed: false` in the manifest, and excluded from placement/pair checks.
Tray and shared feature solid are project-level source with no per-part binding;
the compiler does not invent one. Optional JPEG and editable sketch entries
must match the project's retained reference bytes/data.

Archive limits are 12 MiB compressed, 16 MiB uncompressed and 32 source entries.
Only the known export names are accepted. Duplicate paths, traversal, absolute
paths, symlinks, special files, directories, encryption, unsupported compression,
bad CRCs, duplicate JSON keys and nonfinite numbers reject. No archive path is
extracted. Generated artifacts use fixed trusted destinations. No external URL,
model, supplied Python or other supplied code is fetched or executed.

## Output and evidence

Original source entries retain their names and exact bytes. Added folders are:

- `generated-cad/tray/`, including optional cover and a separate strict mesh
  verification receipt.
- `generated-cad/shared-solid/` for the shared feature solid.
- `generated-cad/assembly/`, including local asset sources, placed instances,
  assembly STEP and pairwise interference report.

`captured-source.zip` also retains the exact original uploaded archive bytes,
including ZIP metadata. This allows the delivered bundle alone to replay the
captured source archive hash; rebuilding a ZIP from its entries would change
that hash. The original root source entries remain directly accessible too.

Every actual file produced by the trusted generators is retained, including raw
STL when numerical zero-area export facets were removed, normalization records,
build reports and fresh-process verification reports. Tray and cover receive the
same bounded strict mesh checks as feature solids: closed oriented topology,
signed volume, triangle-center agreement with trimmed STEP faces and reverse
face witnesses. Only trusted exports receive zero-area normalization. Original
raw exports are preserved if changed; the existing tray verifier is rerun after
the final STL bytes are established.

`cad-package-manifest.json` records schema `hardware-studio-project-cad-v1`,
machine status `passed` or `interference`, `source_archive_sha256`,
`source_archive_entry: "captured-source.zip"`, `project_json_sha256`, exact raw source entry hashes/lengths, branch source
hashes/report paths, asset/instance part bindings and hashes/lengths for every
other ZIP entry. The manifest excludes its own digest to avoid a circular hash.
`interference` is a completed readback with recorded nominal overlap, not a
claim that the interference is acceptable. Maximum final ZIP and uncompressed
handoff size are each 64 MiB.

STEP readback and source reconstruction use the same OpenCascade kernel. Mesh
checks sample boundaries and do not prove exhaustive surface distance or absence
of all self-intersections. Physical fit, manufacturing, materials, loads,
electrical behavior and the supplied planning claims remain unverified.

## Supervision and tests

The default CLI supervises a dedicated worker process group for at most 480
seconds and kills remaining descendants on every terminal outcome. It never
signals the caller's process group. Individual branches have a 240-second
generation limit; strict tray/cover checks have a 160-second limit. For the
local server only, `--worker` inherits its external supervisor's group. The
server must terminate that group on timeout, cancellation **and normal worker
exit**, so a failed native subprocess cannot leave its verifier behind. Branch
logs use temporary files rather than inherited output pipes.

```sh
.cad-runtime/bin/python -m unittest discover -s tools/project-generator/tests -v
```

The suite builds an actual three-branch archive with optional cover, preserves
source hashes and original bytes, checks placed and unplaced asset bindings,
rejects malformed archives and mismatched sources, preserves an existing output,
and verifies descendant termination after both exit and timeout.


## Inspect a delivered package

```sh
python3 tools/project-generator/project.py --check handoff.zip
python3 tools/project-generator/project.py --check handoff.zip --source-zip original.zip --html review.html
```

The recipient needs Python 3.10+ with the standard library. No CAD kernel, third-party ZIP implementation, browser workspace, AI or network access is required. Run the checker against the actual combined ZIP, leaving the container intact. `--source-zip` compares its exact captured bytes. Alternatively use `--expect-source` with an externally supplied SHA-256. Two freshly exported sources can differ in ZIP timestamps even when their individual records agree.

The default result is JSON with schema `hardware-studio-handoff-check-v1`. Exit 0 means the files and checked claims agree. Inspect `recorded_status` separately. A completed `interference` report also returns 0 and lists the affected pairs. Exit 1 means an archive, consistency or file error. Choose an absent output path for `--html`. The optional receipt carries filenames, instance IDs, pair measurements and hashes. Review that metadata before sharing. It omits project notes, plans, source images and geometry. Its browser file picker checks only the full ZIP fingerprint on this device.

The checker compares all root entries with the nested source, checks payload sizes and SHA-256 values, reconciles part bindings, normalized sources, expected branch records, STEP and STL fingerprints, and recomputes the label for every recorded pair. It derives the allowed geometry files from requested branches, assets, placements, lid and preserved raw exports. A listed extra placement also fails. Original STL exports and replay records must agree with the archive bytes, including any recorded removal of zero-area facets. The reader checks topology flags, center counts, sampled face coverage, volume allowances, source probes and requested lid or curved-source results against the recorded limits.

Only overlap **greater than 0.01 mm³** is labeled interference. A small positive overlap can remain under the limit. This check does not repeat the geometry kernel calculations. For independent confirmation, rebuild the trusted original in a new location and measure the relevant outputs separately.

The v1 reader uses [Python ZIP handling](https://docs.python.org/3/library/zipfile.html) for stored and deflated entries, caps outer input and expanded content at 64 MiB each, and accepts up to 256 regular files. The nested source keeps its own 12 MiB compressed, 16 MiB expanded and 32-entry bounds. Each file must occur once in the payload inventory, following the [BagIt completeness principle](https://www.rfc-editor.org/rfc/rfc8493.html#section-2.1). The existing Studio format stays unchanged.

Current generation runs this reader on the completed ZIP before publishing it. The local server advertises `handoff-content-digest-v1` and sends a SHA-256 [Content-Digest](https://www.rfc-editor.org/rfc/rfc9530.html#section-2) for the full response. The browser checks it with [Web Crypto](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto/digest) before replacing a previous download. An older service without the digest capability remains usable with an explicit warning. Transfer integrity is separate from the source archive hash, signature verification and physical validation.
