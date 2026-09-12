# Showcase regression check — 2026-09-12

All requested showcase checks passed against the `enomt-para-sdk` working tree
during its upstream merge. At verification, `HEAD` was
`2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940` and `MERGE_HEAD` was
`b07bc46ed883db53dccf87bca8313608dcde170c`; the merge had not yet been committed.
`git status --short -- showcase` was empty before and after these checks.

The existing showcase README and verifier/test scripts were inspected first.
Commands below are expressed relative to the SDK checkout; execution used the
equivalent absolute paths under WSL Ubuntu with Python 3.10.6 and Node v20.20.2.

| Command | Result |
| --- | --- |
| `python3 -B showcase/verify-evidence.py` | Exit 0; all 15 bundled evidence files verified. |
| `python3 -B showcase/verify-evidence.py --source-root ..` | Exit 0; all 15 bundled files and all 15 original archived source files verified. |
| `python3 -B showcase/test_verify_evidence.py -v` | Exit 0; 9 tests passed, no skips, in 1.225 seconds. |
| `node --check showcase/app.js` | Exit 0; browser application syntax valid. |
| `node --check showcase/capture.cjs` | Exit 0; capture script syntax valid. |

The nine tests cover the valid bundle, changed file hashes and nonzero CLI exit,
escaping evidence paths, duplicate JSON keys, inflated headline counts, private
material, a rehashed PVF timeout incorrectly labeled as rejection, a rehashed
restart without new finality, and symlink redirection. Tampering was performed
only on disposable copies.

The verifier reconfirmed the recorded bundle's internal claims: 27 focused tests,
8 PVF rejections, 2 strict restart modes, and 2 secure validators. These counts
describe historical qualification evidence; those Rust, PVF, and network tests
were not executed again by this showcase check.

## Export integrity

`showcase/exports/qa.json` records historical browser observations and assertions
but provides no image/video file checksum manifest. The adjacent
`showcase/exports/video.json` supplies an MP4 checksum and size. PowerShell
`Get-FileHash -Algorithm SHA256` and `(Get-Item ...).Length` confirmed both:

| Export | Bytes | SHA-256 |
| --- | ---: | --- |
| `showcase/exports/enomt-showcase.mp4` | 2,161,038 | `f5a139fb4b3547635fac63cc4b2799dc677febc5ae167eef56da5d10e36c61ed` |

No PNG checksum comparison is claimed because the existing QA metadata contains
no PNG hashes. Historical evidence, exports, and SDK source were left unchanged.
No Cargo command, chain launch, live RPC check, browser capture, video re-encode,
or SDK commit was performed. Fresh browser rendering and current chain behavior
remain separate from these evidence-integrity and syntax checks.
