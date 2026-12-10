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

### Interpretation of `q_w_lost` and of thermal load (added in P3.2)

| | Source evidence | P3 assumption |
|---|---|---|
| `q_w_lost` | Palenzuela, Roca, Asfand, Patchigolla, "Experimental assessment of a pilot scale hybrid cooling system for water consumption reduction in CSP plants", *Energy* 242 (2022) 122948, [10.1016/j.energy.2021.122948](https://doi.org/10.1016/j.energy.2021.122948). Sec. 2.3: "The make-up water consumed by the WCT is measured by a flow meter located at the inlet of this cooling tower (FT-004)." Sec. 3.1.2: "As it is evaluated when steady-state conditions are reached, the make-up flow can be considered to correspond to the water evaporated in the WCT." (quoted from the author accepted manuscript) | P3.2 uses `q_w_lost` as an evaporation proxy at each steady-state point, assuming drift, basin-level change and blowdown during a test are negligible. It is not a measure of all cooling-system water losses under arbitrary operation. |
| Thermal load | The same study defines the surface-condenser thermal power on the steam/condensate side (steam mass flow times latent heat at the condenser pressure, plus condensate subcooling enthalpy). | P3 uses a separately labelled water-side duty `Q_water = q * rho(Tin) * cp * (Tin - Tout)`. The two boundaries are not equated or scaled; the P3.1 mismatch with the published 27 kW minimum stays unresolved. |
| FT-004 uncertainty | The 2022 study (Table 4) gives +-0.5 % of full scale + 2.5 % of reading, full scale "10" (unit not given); the dataset README gives the same form with range 0.05-2 m3/h; the NetCDF attribute gives +-0.5 % of full scale only. | P3.2 carries both dataset statements as separate uncertainty scenarios and does not use the unexplained full scale of 10. |

The 2022 study states the temperature-sensor limit as 0.3 + 0.005*T, while the dataset states
0.03 + 0.005*T; P3.2 uses the dataset's value and records the difference.

### Intended use

* **May be used for:** checking P0 tower-side relations at steady state against measurements:
  leaving-water temperature vs. wet bulb (the fixed 4 K approach), tower range (P0 fixes 5.5 K),
  circulation flow vs. heat load, and, with `q_w_lost` as a steady-state evaporation proxy (see above), water
  consumption per unit of rejected heat (the `f_evap` assumption).
* **Must not be used for:** claims about P1 streaming, leak detection, fault classification,
  forecasting, or any data-centre behaviour. The plant is a ~0.2 MWth pilot tower fed by a steam
  surface condenser with demineralised makeup; the rows are independent steady-state points, not
  a time series; there is no IT load, chiller, blowdown or conductivity.
* P3.1 fits nothing. Any calibration is a separate milestone and must keep a
  held-out campaign for testing. P3.2 is evaluation only. P3.3 fits only `f_evap_ref` and
  `f_evap_slope_per_c` on Exp2 rated-flow rows and tests on Exp3; the result is a candidate
  (`reports/p3/wct_psa_fevap_candidate_params.yaml`), not a change to P0.

## Second independent measurement source (P3.4): blocked

No second dataset has been acquired, so nothing from P3.4 is in `data/raw/external/` and no
P3.4 result exists. Broad dataset searching is frozen by the project owner. Three candidates
were screened on 2026-11-29 (screening reports are kept outside the repository):

| Candidate | Outcome | Reason |
|---|---|---|
| Vanderbilt Engineering Science Building chiller and tower plant (GitHub mirror `hazrmard/EngineeringScienceBuilding`; data on vanderbilt.box.com) | **Blocked: permission pending** | No licence or redistribution terms on any public source (no LICENSE file, `CITATION.cff` has no licence field, the upstream GitLab needs sign-in). Nothing was downloaded. From its schematics: `TempCondIn`/`TempCondOut` are tower outlet/inlet measured at the chiller, `FlowEvap` is chilled-water flow (not tower flow), the condenser setpoint is wet bulb + 4 F, and there is no makeup, blowdown or evaporation measurement |
| Mendeley "Cooling Tower Data" ([10.17632/ytwjtc2sr7.1](https://doi.org/10.17632/ytwjtc2sr7.1)) | **Rejected** | CC BY 4.0, but no humidity, wet bulb, evaporation, makeup or blowdown, so it cannot test the tower water relations |
| AquaSPICE pilot water treatment ([10.17632/249yhxbcvj.1](https://doi.org/10.17632/249yhxbcvj.1)) | **Rejected** | Water-treatment process data only; no tower thermal or water-balance measurements |

### What would unblock P3.4

Any one of these, plus a go-ahead from the project owner:

1. **Vanderbilt permission in writing** from the data owner (the `CITATION.cff` author and/or
   Vanderbilt facilities as the BAS operator) stating the permitted use, whether the file may be
   redistributed in this repository, the attribution required, and which preprocessing options
   produced the shared file (zero-power rows kept or dropped, ambient fills applied or not).
   Even then it can test approach and range only, not evaporation, and the approach is
   setpoint-controlled.
2. **Use without redistribution**: if use is permitted but redistribution is not, the file can
   be fetched at run time into a git-ignored path with only checksums, provenance and aggregate
   statistics committed (the P3.1 pattern: a manually dispatched, checksum-verified GitHub
   Actions fetch, because the build sandbox cannot reach vanderbilt.box.com).
3. **A different source named by the owner** that has, at minimum: an open licence, ambient dry
   bulb and humidity (or wet bulb), tower inlet and outlet water temperature, circulation flow,
   and a makeup or evaporation measurement, preferably from a data-centre or large chiller plant.

Until then the external validation of P0 rests on the single PSA pilot tower above.

### P3.4 acquisition research (2026-12-10)

At the owner's request a second screening re-verified the TUM open cooling tower, Head Baloki
(Pakistan) and NREL/GSA Las Vegas courthouse candidates and searched for others. None qualifies;
NREL/GSA (primary) and TUM (backup) need data-access requests, which have been drafted but not sent.
Nothing was acquired. Details, the coverage matrix and the pre-specified validation protocol are in
[`P3_4_DATA_ACQUISITION.md`](P3_4_DATA_ACQUISITION.md).
