# External datasets (P3)

AQUAOPS P0 runs on real weather but a simulated facility. P3 looks for independent,
real measurements that can test parts of the P0 physics. This file records each external
dataset: where it came from, its license, how to cite it, how it is stored and what it
may and may not be used for.

## PSA wet cooling tower pilot plant (P3.1)

| | |
|---|---|
| Title | Steady-state operation dataset of an experimental Wet Cooling Tower pilot plant located at Plataforma Solar de Almería |
| Record | https://zenodo.org/records/10806201 |
| DOI | [10.5281/zenodo.10806201](https://doi.org/10.5281/zenodo.10806201) |
| Version | 1.0.0, published 2024-06-21 |
| Creators | Patricia Palenzuela (ORCID 0000-0001-8044-969X), Lidia Roca (0000-0002-8724-5136), Juan Miguel Serrano Rodríguez (0000-0001-8908-0323); Centro de Investigaciones Energéticas, Medioambientales y Tecnológicas (CIEMAT) |
| License | CC BY 4.0 (record metadata, NetCDF global attributes and the archive's `LICENSE.md`) |
| Accompanying article | Serrano J.M., Navarro P., Ruiz J., Palenzuela P., Lucas M., Roca L. "Wet Cooling Tower Performance Prediction in CSP Plants: A Comparison Between Artificial Neural Networks and Poppe's Model", *Energy* 303 (2024) 131844, [10.1016/j.energy.2024.131844](https://doi.org/10.1016/j.energy.2024.131844) |
| Collection period | 2019-10-15 to 2023-10-18 (archive README); rows carry no dates |
| Archive | `wct_pilot_plant_dataset.zip`, 8,030,550 bytes, MD5 `ac94e0076a9217b58e032a2545bf9fc4` (equals the record's checksum and the P3.1 order) |
| Retrieved | 2026-11-29T08:57:44Z |
| Synthetic | No. These are measured values; AQUAOPS adds no values to them. |

### How to cite

> Palenzuela, P., Roca, L., Serrano Rodríguez, J. M. (2024). *Steady-state operation dataset of an
> experimental Wet Cooling Tower pilot plant located at Plataforma Solar de Almería* (1.0.0) [Data set].
> Zenodo. https://doi.org/10.5281/zenodo.10806201

and the article above. The NetCDF `comment` attribute asks users to cite both.

### Acquisition

`python scripts/fetch_wct_psa.py` (standard library + `requests`):

1. reads the Zenodo record API and refuses to continue unless the record id, DOI, version
   1.0.0, file name and MD5 are exactly the ordered ones;
2. downloads to a `.part` file with a per-request timeout and exponential-backoff retries,
   hashing while streaming, and renames into place only when the MD5 matches (a mismatch is
   never retried and leaves no file);
3. extracts every member unchanged (path traversal rejected) and writes `manifest.json`
   (size, SHA-256, zip CRC and timestamp per file), `provenance.json` and the full Zenodo
   record as `zenodo_record.json`.

A second run downloads and extracts nothing when the archive and files already match.
If Zenodo is unreachable it stops with an error; **no other dataset is substituted**.

The cloud sandbox used to build P3.1 cannot reach zenodo.org (proxy returns 403), so the fetch
ran in GitHub Actions: the manually triggered workflow `.github/workflows/fetch-wct-psa.yml`
(run 46245026530 on 2026-11-29) executed the script and committed the result. This mirrors
how P0 weather was fetched.

### Storage

```
data/raw/external/wct_psa/
  manifest.json            per-file SHA-256 of the originals (committed)
  provenance.json          DOI, version, creators, license, article, MD5, retrieval time (committed)
  zenodo_record.json       Zenodo record metadata as served (committed)
  original/wct_pilot_plant_dataset/
    README.md, LICENSE.md, export_to_csv.py, requirements.txt   (committed, unchanged)
    data/Exp1.nc Exp2.nc Exp3.nc Complete.nc                     (committed, unchanged, 151 KB total)
    media/*.png, *.jpg                                           (NOT committed, 7.7 MB of photos)
  archive/wct_pilot_plant_dataset.zip                            (NOT committed, 8 MB)
```

External data sit under `data/raw/external/`, apart from P0-generated data in
`data/processed/` and P0 weather in `data/raw/weather/`. The repository already commits
small real raw inputs (the 4 MB of Open-Meteo CSVs with `.meta.json`), so the four small
NetCDF files and the text files are committed the same way, giving offline, reproducible
audits in CI. The zip and the three images are excluded in `.gitignore`: they are not data,
are restored by the fetch script and are pinned by `manifest.json`. (The first workflow
commit, 8c7f6a9, did include the images; the next commit removed them from tracking, so a
squash merge leaves them out of `main`.)

The original files are never edited. Readers (`src/external/wct_psa.py`) treat them as
read-only, and the audit checks their SHA-256 against the manifest before reading.

### Contents in brief

Four NetCDF-4 files, each with one dimension `value` and seven float32 variables:
`Tin`, `Tout` (degC), `Tamb` (degC), `HR` (%), `q` (m3/h), `w_fan` (%), `q_w_lost` (l/h).
`Exp1.nc` 33 rows, `Exp2.nc` 115, `Exp3.nc` 17, `Complete.nc` 165 (= the three concatenated).
The published 132 points match `Exp2` + `Exp3`; `Exp3` rows are repeated inside `Exp1`.
See the audit for details.

| Deliverable | File |
|---|---|
| Data-quality audit | [`reports/p3/wct_psa_dataset_audit.md`](../../reports/p3/wct_psa_dataset_audit.md) |
| Data dictionary | [`reports/p3/wct_psa_data_dictionary.md`](../../reports/p3/wct_psa_data_dictionary.md) (+ `.csv`) |
| Compatibility matrix vs P0 | [`reports/p3/wct_psa_compatibility_matrix.md`](../../reports/p3/wct_psa_compatibility_matrix.md) (+ `.csv`) |
| Originals + campaign + screening flags | `reports/p3/wct_psa_observations_flagged.csv` |
| Derived diagnostics (kept apart) | `reports/p3/wct_psa_derived_diagnostics.csv` |
| Machine-readable summary | `reports/p3/wct_psa_audit_summary.json` |

All of `reports/p3/` is regenerated by `python scripts/audit_wct_psa.py`; a test checks that
regeneration reproduces the committed files byte for byte.

### Intended use

* **May be used for:** checking P0 tower-side relations at steady state against measurements:
  leaving-water temperature vs. wet bulb (the fixed 4 K approach), tower range (P0 fixes 5.5 K),
  circulation flow vs. heat load, and, once the meaning of `q_w_lost` is settled, water
  consumption per unit of rejected heat (the `f_evap` assumption).
* **Must not be used for:** claims about P1 streaming, leak detection, fault classification,
  forecasting, or any data-centre behaviour. The plant is a ~0.2 MWth pilot tower fed by a steam
  surface condenser with demineralised makeup; the rows are independent steady-state points, not
  a time series; there is no IT load, chiller, blowdown or conductivity.
* P3.1 fits nothing. Any calibration is a separate milestone (P3.2) and must keep a
  held-out campaign for testing.
