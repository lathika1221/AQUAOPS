# P3.4: second independent measurement source, acquisition research

Status: **research complete, no dataset acquired. P3.4 is not complete.**
Research date and access date for every source below: **2026-12-10** (UTC), unless a row says otherwise.
Branch base: `main` at `b21bb7a` (merge of PR #23, all eight CI checks green on the PR head and on `main`).

This document records where a second, independent, real-world cooling-tower dataset could come
from, how each candidate was checked, which one to pursue, and how it would be used once it is in
hand. Nothing was downloaded into the repository, nobody was contacted, and no model parameter,
P0 file or P3.3 candidate status was changed.

## 1. Executive summary

* **No candidate qualifies today.** None of the three named candidates, nor the two extra sources
  found, has raw measurements that are both downloadable and licensed for this use.
* **Primary target: the NREL/GSA Lloyd D. George U.S. Courthouse chiller plant, Las Vegas, NV
  (ACCESS REQUEST REQUIRED).** It is the only candidate with *metered* makeup and blowdown,
  conductivity and ambient dry bulb and humidity on an operating building cooling plant, logged
  every minute (NREL/TP-7A40-76756). The raw logger files were never published. The report shows
  that its "heat rejected" was derived from evaporation, so unless the condenser-water temperatures
  and flow (or chiller load) can also be obtained from the building automation system, it can test
  the P0 *solids and mass balance* but not the P0 *evaporation per unit heat* relation.
* **Backup: the TUM open cooling tower (ACCESS REQUEST REQUIRED).** An unnamed ~2.2 MW industrial
  tower with two two-week campaigns (summer 2022, spring 2023) at 5 to 6 minute intervals,
  including recorded recharge (makeup) and desalination (blowdown) volumes, conductivity, loop
  temperatures and flows. Only the simulation code is public; the data are the operator's, and the
  paper lists no ambient air or wet-bulb measurement.
* **Head Baloki (Pakistan): REJECTED as published.** Only a min/max/mean table is published, the
  table is internally inconsistent (several averages exceed their maxima), and its mean evaporation
  implies about twice the heat that the water-side duty in the same table can supply.
* **Additional sources:** an IEEE DataPort data-centre chiller-plant dataset is **PARTIAL**
  (thermal only, no makeup or blowdown, unnamed facility, subscription download); the PSA combined
  cooling dataset is **REJECTED for P3.4** because it comes from the same facility and team as P3.1.
* **Owner decisions needed** (section 8): approve sending the two drafted emails, decide whether a
  thermal-only partial dataset is acceptable as a fallback, and decide the storage policy if
  redistribution is refused.

## 2. What the existing model can actually be tested on

Read for this audit: `docs/p3/EXTERNAL_DATASETS.md`, `docs/PROJECT_COMPLETION_REPORT.md`,
`docs/PROJECT_LEDGER.md`, `reports/p3/*.md`, `scripts/*wct_psa*.py`, `src/external/`,
`experiments/p0.yaml` and `src/physics/water.py`, `src/physics/energy.py`.

The P0 tower and water relations, with the measurements each one needs to be tested:

| P0 relation (source) | Equation | Measurements needed for an independent test |
|---|---|---|
| Evaporation (`water.evaporation_kg_h`) | `E = f_evap(T_db) * Q_rej / h_fg(T_water)` | Evaporation or (makeup - blowdown), an **independent** heat-rejection measure (condenser flow and inlet/outlet water temperature, or chiller load plus compressor power), ambient dry bulb, water temperature |
| Evaporative fraction (`water.evaporative_fraction`) | `f = 0.80 + 0.006 (T_db - 25)`, clipped to [0.55, 0.95] | As above, over a range of dry-bulb temperatures |
| Circulation (`water.circulation_kg_h`) | `m = Q / (cp * 5.5 K)` | Condenser water flow, inlet and outlet temperatures |
| Drift (`water.drift_kg_h`) | `D = 0.00002 * m` | Circulation flow (drift itself is almost never measured) |
| Steady-state solids balance (`water.ideal_blowdown`) | `B + D + L = E / (CoC - 1)`, `CoC = M / (B + D + L)` | Makeup and blowdown flow, makeup and basin conductivity |
| Ledgers (`water.ledger`) | withdrawal `M`, discharge `B`, consumption `M - B` | Makeup and blowdown totals |
| Tower outlet (`energy.chiller_cop`) | `T_cw = max(T_wb + 4.0, 18.0)` | Tower outlet water temperature, wet bulb (or dry bulb and humidity) |
| Range | fixed `5.5 K` | Tower inlet and outlet water temperature |

The dynamic basin model (PI conductivity controller, basin volume 300 m3) and the leak, stuck-valve
and meter-drift detectors need labelled fault events and a known controller; no candidate offers
either, so they are out of scope for P3.4 (section 7.6).

The minimum for a **full** water-balance holdout is therefore: makeup flow, blowdown flow, an
independent heat-rejection measure, ambient dry bulb (and humidity or wet bulb), and ideally makeup
and basin conductivity. A **partial** (thermal) holdout needs tower inlet and outlet water
temperature, circulation flow and wet bulb.

## 3. Candidate source audit

Classification rules (from the task): **QUALIFIED** = real independent measurements, enough
variables, traceable provenance and a usable licence. **ACCESS REQUEST REQUIRED** = credible
measurements exist but access or permission is pending. **PARTIAL** = useful thermal data, not
enough for water balance. **REJECTED** = synthetic, summary-only, missing essentials, unclear
provenance or unacceptable licence.

### 3.1 Technical University of Munich: digital twin of an open cooling tower

| Item | Finding |
|---|---|
| Publication | Zacherl, L.; Baumann, T. "Digital Twin of an Open Cooling Tower: Experimental Studies and Numerical Validation". *ACS Engineering Au* 2025, 5 (4), 347-358. [10.1021/acsengineeringau.4c00052](https://doi.org/10.1021/acsengineeringau.4c00052). Received 2024-12-06, revised 2025-06-05, accepted 2025-06-06, published 2025-06-18. Article licence CC BY 4.0 (Crossref metadata and the PDF). Read from the TUM repository copy, [mediaTUM 1796564](https://mediatum.ub.tum.de/1796564); pubs.acs.org refused automated access (HTTP 403). |
| Authors | Chair of Hydrogeology, Technical University of Munich, Arcisstr. 21, 80333 Munich, Germany. Corresponding author Thomas Baumann (address printed in the article: `tbaumann@tum.de`); Lilly Zacherl, ORCID 0000-0001-8598-2960. |
| Facility | An operating industrial evaporative open cooling tower. **The site and operator are not named.** Cooling capacity 2,200 kW; operated at 4-fold thickening with conductivity control (hysteresis +-50 uS/cm); makeup pretreated by reverse osmosis. Water analyses by CBA GmbH and Z&H Wassertechnik GmbH (both German companies), so the site is very probably in Germany, but the article does not say so. |
| Physical measurements | Yes. "The operation of the cooling tower provided two data sets (summer 2022 and spring 2023) for a time period of 2 weeks each, with data points recorded every 5-6 min." Recorded: temperatures along the cooling cycle, water levels, status of desalination and recharge valves, electrical conductivity, pressure, volumetric flow rates in the loop; recharge and desalination volumes recorded on site by the authors; grab samples analysed for pH, EC and ions. |
| Observations | Not stated. Two weeks at 5 to 6 minutes is about 3,400 to 4,000 records per campaign (derived, not reported). |
| Evaporation | "provided by the operator" and tied to cooling performance (1.5 m3/MWh). That ratio equals full latent rejection at h_fg = 2,400 kJ/kg, i.e. an engineering rule, **not a measurement**. Recharge minus desalination volume would give a measured evaporation-plus-drift. |
| Ambient conditions, wet bulb | **None listed** in the measured variables or in the schematic (Figure 1 shows T, p, EC, pH and volume flux only). |
| Raw data access | **Not public.** Data Availability Statement: "Code is available at https://gitlab.lrz.de/coolsim/cooling_tower". The repository (checked through the GitLab API) holds `README.md`, `coolingtower.conf`, seven PhreeqC/Python files, no data and no licence file. Supporting Information covers UV-Vis inhibitor measurements and sensitivity box plots, not the plant series. The paper notes that SCADA integration "was not possible at the test site due to timing and operational reasons of the company", which indicates the data belong to the operator. |
| Licence | Article CC BY 4.0. Plant data: none stated. Code: none stated. |
| Classification | **ACCESS REQUEST REQUIRED.** Credible, recent measurements with metered makeup and blowdown and conductivity on a real industrial tower. Even with access it is a **partial** thermal source (no ambient or wet bulb unless the operator or a nearby weather station supplies it and the location is disclosed) and the evaporation field is not a measurement. |

### 3.2 Head Baloki power plant, Pakistan

| Item | Finding |
|---|---|
| Publication | Jamil, S.R.; Shehzad, A.; Usman, M.; Abbas, M.M.; Qaisrani, O.Z.; Saleem, M.W.; Musharaf, H.M.; Petrů, J.; Bashir, M.N.; Fouad, Y. "Data-driven prediction and thermodynamic performance assessment of industrial cooling towers using advanced machine learning algorithms". *PLOS ONE* 21(7): e0351944 (2026). [10.1371/journal.pone.0351944](https://doi.org/10.1371/journal.pone.0351944), [PMC13327206](https://pmc.ncbi.nlm.nih.gov/articles/PMC13327206/). Received 2026-03-27, accepted 2026-06-03, published 2026-07-02. Article licence CC BY 4.0. |
| Contacts | Corresponding addresses printed in the article: `muhammadusman@uet.edu.pk`, `m.mujtaba@uet.edu.pk`, `jana.petru@vsb.cz`. |
| Facility | "Head Baloki Power Plant's induced draft wet cooling tower at Pattoki, Pakistan". The operator, unit and tower design are not described. |
| Physical measurements | Stated to be "real-time data" from the plant, "collected for the whole year of 2023, from January to September". After removing start-up, shutdown, trips and sensor faults, "243 operating samples were selected". Sampling interval and timestamps not given. |
| Variables (Table 1, min / max / mean only) | Ambient temperature 14 to 32 C, RH 35 to 92 %, pressure, inlet water 32 to 41 C, outlet water 24.28 to 37.85 C, wet bulb 7.1 to 30.8 C, water flow 4,472 to 4,722 kg/s, air flow, blowdown loss, evaporation loss, makeup water, effectiveness, second-law efficiency. Whether evaporation, blowdown and makeup were metered or calculated is **not stated**; the paper describes predicting them "from the input parameters". |
| Internal consistency (checked from Table 1) | Means exceed maxima for blowdown (18.61 > 18.41 kg/s), evaporation (74.44 > 73.66), makeup (102.50 > 101.53) and second-law efficiency (0.96 > 0.93). Mean water-side duty `4,597 kg/s * 4.186 * (36 - 31.28) K` is about 91 MW, while mean evaporation `74.44 kg/s * ~2,420 kJ/kg` needs about 180 MW of latent heat, an implied evaporative fraction near 2, which is physically impossible. Mean makeup minus evaporation minus blowdown is 9.45 kg/s, 0.21 % of circulation, which is a textbook drift allowance; together with an effectiveness that equals `(Tin - Tout)/(Tin - Twb)` exactly, this suggests the water terms were computed from correlations rather than metered (inference, not confirmed). |
| Raw data access | **None.** Data Availability: "All relevant data are within the manuscript." The manuscript contains only Table 1 and figures; there are no supporting data files. Model evaluation used a random 80/20 split. |
| Licence | Article CC BY 4.0; no dataset exists to license. |
| Classification | **REJECTED (summary-only, provenance of water terms unclear, internally inconsistent).** It could move to ACCESS REQUEST REQUIRED only if the authors release the 243 timestamped raw records with a statement of which water terms were metered. Values must not be reconstructed from the paper's figures. |

### 3.3 NREL / U.S. General Services Administration: cooling tower water monitoring

| Item | Finding |
|---|---|
| Publication | Tomberlin, G.; Dean, J.; Deru, M. *Continuous Monitoring and Partial Water Softening for Cooling Tower Water Treatment*. NREL/TP-7A40-76756, October 2020, prepared for GSA (GSA Proving Ground / Center for Emerging Building Technologies), funded by GSA and DOE FEMP under IAG-11-01815. [OSTI 1710165](https://www.osti.gov/biblio/1710165), DOI [10.2172/1710165](https://doi.org/10.2172/1710165). The OSTI full-text link now redirects to `docs.nlr.gov/docs/fy21osti/76756.pdf` (NREL's documents host; `nrel.gov` did not resolve from this machine). GSA summaries: [findings sheet](https://www.gsa.gov/system/files/045-AWT-Monitoring%20and%20Softening-Findings-508.pdf) (October 2020) and [webinar outbrief](https://origin-www.gsa.gov/system/files/22-AWT%20Continuous%20Monitoring%20and%20Partial%20Water%20Softening.pdf) (2020-12-10). |
| Facility | Lloyd D. George U.S. Courthouse, Las Vegas, Nevada, USA: about 450,000 ft2 federal building, three chillers fed by three rooftop cooling-tower cells, about 1,150 tons in total (GSA findings). The report contradicts itself on chiller sizes (two 450 t + one 350 t on p. iii; two 350 t + one 450 t on p. 21) and the outbrief says "one 450-ton cooling tower and two 300-ton cooling towers"; to be confirmed with the data owner. Historic CoC about 2.8. |
| Physical measurements | Yes, an operating building plant. Baseline September 2018 and evaluation July to September 2019 (report); the GSA findings sheet gives baseline September to October 2018 and evaluation 2019-07-05 to 2019-10-12. "Data was logged every minute during the testing periods" on Campbell Scientific CR1000 loggers, collected remotely by NREL; water consumption also "recorded daily". |
| Variables (report Table 6) | Makeup flow (new totalising meter at the towers), cooling-tower blowdown flow (new totalising meter), AWT skid inflow, AWT blowdown and regeneration flow, blowdown conductivity, pH and ORP, AWT skid energy, ambient dry-bulb temperature, ambient relative humidity, basin corrosivity, basin overflow switches, and "Condenser water total flow rate" from the existing building automation system. Makeup and recirculating conductivity were recorded in the baseline. **Condenser water supply and return temperatures are listed only in GSA's generic M&V framework**, not in the site table; to be confirmed. |
| Water-balance evidence | The report writes `Water evaporated = Makeup - blowdown - drift losses` and computes heat rejected from evaporation times evaporation enthalpy. Results: 178 gal/MMBtu (baseline) and 150 gal/MMBtu (with AWT), 15 % makeup saving, 52 % blowdown reduction, annual load 19,356 MMBtu (about 1.6 million ton-hours). Because heat was derived from evaporation, these published ratios **cannot** test P0's `f_evap`. |
| Raw data access | **Not published.** No appendix tables, data files or repository link in the report, OSTI record or GSA pages. Data were held by NREL (logger downloads) and partly by the vendor and the building automation system. |
| Licence | The report is a US-government-sponsored contractor report; terms for the underlying data are not stated. Public-domain status cannot be assumed for laboratory-operated data, so written permission is needed. |
| Contacts | Report: Jay Fine, GSA (`jay.fine@gsa.gov`, as printed in 2020; may be outdated). GSA CEBT programme: `cebt@gsa.gov` (on the 2020 findings sheet). NREL authors: no address printed. |
| Classification | **ACCESS REQUEST REQUIRED.** Best measurement coverage for water balance of any candidate, on a real operating plant, independent of PSA. Six years old and possibly not retained; a request costs nothing to try. |

### 3.4 Additional sources found

| Source | Finding | Classification |
|---|---|---|
| IEEE DataPort "Interval Control Dataset", Tiexiao Xu, created 2026-05-22, DOI [10.21227/3dtf-rt63](https://doi.org/10.21227/3dtf-rt63), [page](https://ieee-dataport.org/documents/interval-control-dataset) | A data-centre water-side cooling plant, about 20-minute intervals during 2025, 26,243 cleaned samples in `CH3_interval_control_dataset.csv` (11.35 MB): chiller part-load ratio, evaporator and condenser flow ratios, chilled and condenser water temperatures and flows, pump and tower VFD frequencies, measured chiller power, COP, wet bulb, cooling load. Pump and tower power are reconstructed, not metered. **No makeup, blowdown, evaporation or conductivity.** Facility, location and operator not named. Licence CC BY; download needs an IEEE DataPort subscription. | **PARTIAL** (thermal only; provenance of the site unverified) |
| PSA combined cooling pilot, Zenodo [10.5281/zenodo.17312546](https://doi.org/10.5281/zenodo.17312546), v1.0.0, 2026-01-15, CC BY 4.0 | 24 measured steady-state points of a dry cooler plus wet cooling tower, with water consumption. Same creators and site as P3.1, and the record lists the P3.1 dataset as `isPartOf`. | **REJECTED for P3.4** (not an independent facility) |
| Mendeley [10.17632/ytwjtc2sr7.1](https://doi.org/10.17632/ytwjtc2sr7.1), AquaSPICE, Vanderbilt ESB | Already screened on 2026-11-29; see `EXTERNAL_DATASETS.md`. Not repeated. | Unchanged |

No open dataset was found that reports measured makeup and blowdown time series for a data-centre
or commercial cooling tower (web searches on general and repository-specific terms, 2026-12-10).

## 4. Measurement coverage matrix

`M` measured (per the primary source), `C` calculated or operator-provided, `S` summary statistics
only, `?` not stated, `-` absent.

| Variable | TUM tower | Head Baloki | NREL/GSA Las Vegas | IEEE DataPort CH3 | PSA (P3.1, for reference) |
|---|---|---|---|---|---|
| Makeup flow | M (recharge volumes) | S, ? | M (1 min) | - | M (steady state) |
| Blowdown flow | M (desalination volumes) | S, ? | M (1 min) | - | - |
| Evaporation | C (1.5 m3/MWh) | S, C? | C (M - B - drift) | - | proxy (makeup at steady state) |
| Basin / makeup conductivity | M | - | M | - | - |
| Tower inlet water temperature | M | S | ? (BAS, to confirm) | M (condenser return) | M |
| Tower outlet water temperature | M | S | ? (BAS, to confirm) | M (condenser supply) | M |
| Circulation flow | M | S | M (BAS) | M | M |
| Ambient dry bulb | - | S | M | ? | M |
| Humidity / wet bulb | - | S | M (RH) | M (wet bulb) | M (RH) |
| Heat load, independent | derivable (flow, dT) | S | ? (only if BAS temps) | M (cooling load) | derivable |
| Timestamps / interval | 5-6 min, 2 x 2 weeks | none | 1 min, about 1 + 3 months | about 20 min, 2025 | none (steady-state points) |
| Raw data public | no | no | no | subscription | yes |
| Licence for data | none stated | n/a | none stated | CC BY | CC BY 4.0 |

## 5. Licensing and provenance assessment

| Candidate | Provenance | Licence and redistribution | Risk |
|---|---|---|---|
| TUM | Peer-reviewed, named authors with ORCID, measurements described; site anonymous | Data presumably owned by the unnamed operator; permission must come from the operator through the authors; anonymisation likely a condition | Medium: data may be confidential; no ambient data |
| Head Baloki | Peer-reviewed but table inconsistent; measured versus computed water terms unclear; no raw records | No data to license | High: not usable as measurements |
| NREL/GSA | Federal M&V study, named site, instruments and periods documented | Not stated; needs written permission from NREL (now publishing as NLR) and/or GSA; building data may need GSA approval | Medium: retention after six years unknown; heat load may be missing |
| IEEE DataPort CH3 | Single submitter, unnamed facility, cleaned samples, partly reconstructed power | CC BY, but access needs a paid subscription; redistribution of the file under CC BY allowed with attribution | Medium: provenance of site and cleaning cannot be checked |
| PSA combined | Strong | CC BY 4.0 | Not independent |

Any acquired data will follow the P3.1 pattern: originals never edited, SHA-256 manifest and
provenance committed, and raw files committed only if the licence permits redistribution;
otherwise fetched at run time into a git-ignored path.

## 6. Recommendation

| Criterion | NREL/GSA | TUM | IEEE CH3 | Head Baloki |
|---|---|---|---|---|
| Scientific relevance to P0 water balance | High (metered M, B, conductivity) | Medium-high (metered M, B, EC; no ambient) | Low (thermal only) | Low |
| Data availability now | Request | Request | Subscription | None |
| Measurement coverage | Best for water; thermal uncertain | Good for loop and chemistry | Good thermal | Summary only |
| Licensing clarity | Pending | Pending (operator) | Clear | n/a |
| Feasibility | Uncertain (old project) | Plausible (active group, recent) | High (pay and download) | Low |

* **Primary: NREL/GSA Lloyd D. George Courthouse.** Ask for the minute-level logger files for the
  baseline and evaluation periods, plus any BAS trend of condenser water supply and return
  temperature and chiller load, and written terms of use.
* **Backup: TUM open cooling tower.** Ask for the two campaign series (or the recharge,
  desalination, EC, temperature and flow channels only), the site's approximate location for
  matching weather data, and the operator's terms.
* **Fallback for a partial thermal holdout only:** IEEE DataPort CH3, if the owner accepts a
  subscription cost and a thermal-only result. It cannot test any water relation.
* **Not pursued:** Head Baloki (optional low-priority email in section 7.3 if the owner wants it),
  PSA combined cooling (not independent).

If both requests fail or go unanswered after about four weeks, the honest outcome is that P3.4
remains blocked, and the next route is a direct approach to an operator who meters makeup and
blowdown (for example a university central plant or a data-centre operator with published WUE),
which is an owner-level decision.

## 7. Access-request drafts and validation protocol

### 7.1 Draft A: NREL/GSA (not sent)

**To:** `cebt@gsa.gov`; cc `jay.fine@gsa.gov` (from the 2020 report; confirm before sending). Consider
also the NREL/NLR technical-report contact once the owner finds a current address for the authors.
**Subject:** Request for M&V data from the Lloyd D. George Courthouse cooling tower study (NREL/TP-7A40-76756)

> Dear GSA Center for Emerging Building Technologies team,
>
> I am a researcher working on AQUAOPS, an open research project that models cooling-tower water
> use (evaporation, blowdown and cycles of concentration) from first principles. I would like to
> test the model against independent field measurements, and the 2020 NREL report *Continuous
> Monitoring and Partial Water Softening for Cooling Tower Water Treatment* (NREL/TP-7A40-76756)
> describes exactly the measurements needed: minute-level makeup and blowdown flow, conductivity,
> condenser water flow and ambient conditions at the Lloyd D. George U.S. Courthouse.
>
> Would GSA and NREL be willing to share the logged data from the baseline (September 2018) and
> evaluation (July to October 2019) periods? Specifically:
>
> 1. makeup and blowdown flow (including the AWT skid flows), with meter identifiers and units;
> 2. makeup and recirculating/blowdown conductivity;
> 3. ambient dry-bulb temperature and relative humidity;
> 4. condenser water flow and, if trended in the building automation system, condenser water
>    supply and return temperatures and chiller load or status;
> 5. any notes on meter calibration, data gaps and overflow events.
>
> The data would be used only for model validation, never to fit model parameters, and the results
> would credit GSA, NREL and the report. Please let me know what terms apply: whether the data may
> be redistributed with the project, or only used with aggregate results published, and how you
> would like it cited. If the building should not be named, I will follow your guidance.
>
> Thank you for considering this request.
>
> Kind regards,
> [Owner name, affiliation, contact]

### 7.2 Draft B: TUM (not sent)

**To:** `tbaumann@tum.de` (corresponding author, as printed in the article); optionally cc Lilly Zacherl
once a current address is confirmed.
**Subject:** Data request: open cooling tower campaigns in Zacherl and Baumann, ACS Eng. Au 2025

> Dear Professor Baumann,
>
> I read your article "Digital Twin of an Open Cooling Tower: Experimental Studies and Numerical
> Validation" (ACS Engineering Au 2025, 5, 347-358) with interest. I work on AQUAOPS, an open
> research project that models cooling-tower water use from a water and dissolved-solids balance,
> and I am looking for an independent field dataset to test it on.
>
> Would you and the plant operator be willing to share the two campaign records (summer 2022 and
> spring 2023, 5 to 6 minute resolution)? The channels most useful to me are recharge and
> desalination volumes, loop electrical conductivity, the temperatures before and after the tower,
> the loop volumetric flow, and the operator's evaporation or heat-load figures with a note on how
> they were obtained. If ambient air temperature and humidity were logged, or if you could indicate
> the nearest weather station, that would allow a wet-bulb comparison.
>
> The data would be used only to evaluate an unchanged model, not to calibrate it, and any result
> would cite your article. I would follow whatever conditions you and the operator set, including
> anonymisation, no redistribution, or sharing only aggregate results.
>
> With thanks and kind regards,
> [Owner name, affiliation, contact]

### 7.3 Optional draft C: Head Baloki authors (not sent; low priority)

**To:** `muhammadusman@uet.edu.pk`, `m.mujtaba@uet.edu.pk`
**Subject:** Raw data request: Head Baloki cooling tower, PLOS ONE e0351944 (2026)

> Dear Dr Usman and Dr Abbas,
>
> Thank you for your PLOS ONE article on cooling-tower performance at the Head Baloki power plant.
> The Data Availability statement says all relevant data are within the manuscript, but only
> summary statistics appear in Table 1. Could you share the 243 operating samples with their dates,
> and say which of blowdown, evaporation and makeup were metered and which were calculated? I also
> noticed that several means in Table 1 exceed the corresponding maxima; a corrected table would
> help. The data would be used only to evaluate an unchanged model, with citation of your article.
>
> Kind regards,
> [Owner name, affiliation, contact]

### 7.4 Proposed P3.4 validation protocol (fixed before any data are opened)

**Holdout rules**

1. P0 parameters are taken unchanged from `experiments/p0.yaml` (sha256
   `cc632b3e2ef0d2c2c367e88de63b8b33cbebf365b4b4de5f8787114bfd10eb49`, checked before each run).
   Nothing is fitted, tuned or selected on the new data. The P3.3 candidate stays
   `candidate_not_adopted`; it may appear only as a separately labelled secondary row and no
   adoption decision is taken from it.
2. This protocol and the evaluation script are committed and run on a synthetic fixture **before**
   the real files are opened. Any later change is recorded as a protocol deviation in the report.
3. Data are fetched by a checksum-verified script; originals are never edited; every exclusion is
   rule-based and counted; no row is removed because of its error.

**Units and transformations** (one conversion function each, tested)

* gal to kg: `3.785411784 L/gal * rho(T)`, with rho at the reported water temperature, or 0.997 kg/L if none.
* MMBtu to kWh: `293.07107`; tons of refrigeration to kW: `3.516853`; deg F to deg C: `(F - 32)/1.8`.
* Wet bulb from dry bulb, RH and pressure with the same psychrometric routine used in P3.2; site
  pressure from elevation if not measured (Las Vegas about 610 m).
* Minute data aggregated to the P0 hourly step (means for temperatures and flows, sums for
  totalisers) and to days for the water ledgers. Totaliser rollovers and resets are detected and
  reported, not smoothed.

**Exclusions** (applied in this order, each counted)

1. Plant off: no chiller running or condenser pump off, or load below 10 % of plant capacity.
2. Basin overflow alarm, AWT regeneration in progress, or a logged maintenance event.
3. An hour with less than 90 % of its minutes, or a day with less than 90 % of its hours.
4. Negative or physically impossible readings (flagged per channel; the row is excluded only from
   metrics that use that channel).

Missing data are **not imputed**. Each metric reports its own `n`.

**Comparisons** (only those the data support are run; each is labelled measured, derived or predicted)

| Tier | Test | Observed (derived from measurements) | P0 prediction | Needs |
|---|---|---|---|---|
| W1 full | Daily evaporation | `E_obs = M - B - D_P0` | `evaporation_kg_h(Q_obs, f_evap(T_db), T_water)` with unchanged parameters | M, B, independent `Q_obs`, T_db |
| W2 full | Evaporation per unit heat | `E_obs / Q_obs` | `f_evap(T_db) / h_fg` | as W1 |
| S1 solids | Cycles of concentration consistency | `CoC_flow = M / (B + D_P0)` | P0 identity `CoC = C_basin / C_makeup` | M, B, both conductivities |
| S2 solids | Non-evaporative loss | `B + D_P0` | `E_obs / (CoC_cond - 1)` (`ideal_blowdown`) | as S1 |
| L1 ledger | Consumption | `M - B` | `E + D` | M, B, Q_obs |
| T1 thermal | Tower outlet | `T_out` | `max(T_wb + 4.0, 18.0)` | T_out, T_wb |
| T2 thermal | Range | `T_in - T_out` | `5.5 K` | T_in, T_out |

`Q_obs` is the water-side duty `m_cw * cp * (T_in - T_out)` or the chiller load plus compressor
power; it must not be derived from evaporation. If no independent `Q_obs` exists (as in the
published NREL analysis), W1, W2 and L1 are **not run** and the result is labelled
"solids-balance only".

**Metrics and acceptance criteria (pre-specified)**

For every test: n, bias (mean of predicted minus observed), MAE, RMSE, and for flows WAPE; the
fraction of points within the combined k = 2 measurement uncertainty, using the meter
specifications supplied by the data owner (if none are supplied, +-2 % of reading for flow meters
and +-3 % for conductivity, reported as an assumption).

| Test | "Consistent with P0" if all hold |
|---|---|
| W1 | abs(bias) <= 10 % of mean `E_obs`, WAPE <= 20 %, and >= 80 % of days within k = 2 |
| W2 | median implied `f_evap` inside P0's clip range [0.55, 0.95] and abs(median - P0 value) <= 0.05 |
| S1, S2 | median abs(log(`CoC_flow / CoC_cond`)) <= 0.10 and >= 80 % of days within k = 2 |
| T1, T2 | reported only: P0 prescribes these as constants, so a mismatch tests the assumption, not model skill (as in P3.2) |

The thresholds are chosen against P3.2 (PSA WAPE 14.1 % for evaporation) and are fixed now. A
failure is reported as a failure; it does not trigger refitting within P3.4.

**Full versus partial validation**

* **Full water-balance validation** = W1 and S1 both run. Only then may the report say P3.4 tested
  P0's water-consumption relations on a second facility.
* **Solids-balance validation** = S1/S2 only. It tests the CoC identity and ledger arithmetic, not
  evaporation per unit heat.
* **Partial thermal validation** = T1/T2 only (TUM without ambient data, or IEEE CH3). It tests the
  fixed approach and range assumptions only.

### 7.5 What P3.4 will not claim

No tier validates leak detection, stuck-valve or meter-drift detection, anomaly detection,
forecasting, P1 streaming or P2 cloud processing: none of the candidates has labelled fault events,
and none is the simulated 10 MW data-centre facility. A thermal-only dataset will not be described
as validating water consumption.

## 8. Remaining blockers and owner decisions

**Blockers**

1. No candidate has public raw data with a usable licence. P3.4 cannot be completed until a data
   owner responds.
2. For the primary target, it is unknown whether the 2018-2019 files were retained and whether
   condenser water temperatures were trended (needed for any evaporation-per-heat test).
3. For the backup, the operator is unnamed, and no ambient data were reported.

**Owner decisions**

1. **Send Draft A (NREL/GSA)?** From which name and address, and with what affiliation.
2. **Send Draft B (TUM)?** Same question. Sending both at once is recommended, since either may
   not answer.
3. **Send optional Draft C (Head Baloki)?** Recommended: no, unless the owner wants it on record.
4. **Accept a partial thermal holdout** (IEEE DataPort CH3, subscription cost) if both requests
   fail? It would not test water use.
5. **Storage policy if redistribution is refused:** run-time fetch into a git-ignored path with
   only checksums, provenance and aggregates committed (the approach already described for
   Vanderbilt in `EXTERNAL_DATASETS.md`).
6. **Timebox:** how long to wait for replies before recording P3.4 as blocked again (recommended:
   four weeks from sending).

## 9. References (all accessed 2026-12-10)

1. Zacherl L., Baumann T. Digital Twin of an Open Cooling Tower: Experimental Studies and Numerical
   Validation. *ACS Eng. Au* 2025, 5, 347-358. https://doi.org/10.1021/acsengineeringau.4c00052 ;
   repository copy https://mediatum.ub.tum.de/1796564 ; code https://gitlab.lrz.de/coolsim/cooling_tower
2. Jamil S.R. et al. Data-driven prediction and thermodynamic performance assessment of industrial
   cooling towers using advanced machine learning algorithms. *PLOS ONE* 2026, 21(7): e0351944.
   https://doi.org/10.1371/journal.pone.0351944 ; https://pmc.ncbi.nlm.nih.gov/articles/PMC13327206/
3. Tomberlin G., Dean J., Deru M. Continuous Monitoring and Partial Water Softening for Cooling
   Tower Water Treatment. NREL/TP-7A40-76756, 2020. https://doi.org/10.2172/1710165 ;
   https://www.osti.gov/biblio/1710165
4. GSA Proving Ground. AWT: Continuous Monitoring and Partial Water Softening, findings (GPG-045),
   October 2020. https://www.gsa.gov/system/files/045-AWT-Monitoring%20and%20Softening-Findings-508.pdf
5. GSA. GPG Outbrief 22, Alternative Water Treatment: Continuous Monitoring & Partial Water
   Softening, 2020-12-10. https://origin-www.gsa.gov/system/files/22-AWT%20Continuous%20Monitoring%20and%20Partial%20Water%20Softening.pdf
6. Xu T. Interval Control Dataset. IEEE DataPort, 2026. https://doi.org/10.21227/3dtf-rt63
7. Palenzuela P., Roca L., Serrano Rodríguez J.M. Steady-state operation dataset of an experimental
   Combined Cooling System pilot plant located at Plataforma Solar de Almería, v1.0.0, 2026.
   https://doi.org/10.5281/zenodo.17312546
8. P3.1 to P3.3 records: [`EXTERNAL_DATASETS.md`](EXTERNAL_DATASETS.md),
   [`../../reports/p3/wct_psa_benchmark.md`](../../reports/p3/wct_psa_benchmark.md),
   [`../../reports/p3/wct_psa_fevap_calibration.md`](../../reports/p3/wct_psa_fevap_calibration.md).
