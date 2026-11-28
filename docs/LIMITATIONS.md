# Limitations

* **Synthetic facility data.** Every facility measurement is simulated and labelled
  `synthetic=true`. Only the weather is real. No result is a real-world validation,
  and detection or forecast skill on real plants may be very different.
* **Same model family generates and detects.** The detector's nominal model has the
  same structure as the simulator; only its parameters differ. Real towers have
  physics the simulator does not have (wind, fouling, splash-out, basin overflow,
  intermittent bleed valves, controller dead bands), so the residual detector's
  advantage here is likely optimistic.
* **Simplified components.** The chiller COP is a Carnot fraction, the tower latent
  share is a linear function of dry bulb, the warm-water hybrid split is a linear
  blend, and the IT load is a stylised profile. None are fitted to equipment data.
* **Instrument values are not tied to datasheets.** Values tagged
  `instrument_spec_class` are typical-of-class magnitudes, not citations of a
  specific product.
* **Weather forecasts are emulated.** Forecasts use observed weather plus Gaussian
  error, which is less realistic than archived numerical weather prediction.
* **Reanalysis weather.** Open-Meteo archive data are gridded reanalysis, not a
  station at a data-centre site; urban heat and microclimate are not represented.
* **Hourly resolution.** Faults and controller dynamics faster than one hour are not resolved.
* **MDL depends on choices.** Minimum detectable leak depends on the leak duration,
  false-alarm budget, persistence rule and uncertainty scenario. It is reported
  per scenario, not as a single number.
* **Limited Monte Carlo size.** Episode and replicate counts are modest, so detection
  probabilities carry sampling error of a few percentage points.
* **Thresholds do not transfer perfectly between years.** Thresholds are set on the
  2023 clean year for 1 false-alarm episode per 30 days; on the clean 2024 test year
  the achieved rate ranges from about 0.4 to 2.5 per 30 days depending on site, mode,
  detector and scenario (see `minimum_detectable_leak.csv`).
* **False-detection floor in the Monte Carlo.** With about 1 false alarm per 30 days,
  a 96 h scoring window alarms by chance in roughly 5-15 % of no-leak windows
  (`pd_at_zero_leak`). Detection probabilities include this floor.
* **Post-fault recovery alarms.** After a leak or stuck valve the basin
  conductivity takes days to return to setpoint (time constant of order 70 h for
  the reference tower). The physics detector keeps alarming during this period.
  Labels mark these hours as normal, so strict hour-level FPR is pessimistic; we
  report both views rather than relabel.
* **Normal operating changes look like small leaks.** A fan-staging change that
  shifts the latent fraction by 2-5 % moves the water residual by an amount close
  to the minimum detectable leak; the physics detector alarmed during a share of
  these events. Feeding fan-staging state into the model is the obvious fix and is
  not done in P0.
* **Low-side conductivity is not alarmed.** In near-dry warm-water operation
  (Dublin) a dilution after a leak can persist for months because there is almost
  no evaporation to re-concentrate the basin, so the conductivity component only
  alarms on over-concentration.
* **Chennai warm-water residual.** This case had the most false-positive hours
  outside recovery windows; the cause (likely hours where the warm-water supply
  setpoint cannot be held at high wet bulb) has not been investigated further.
* **Wet bulb is not an independent measurement.** Open-Meteo's wet bulb matches
  Stull (2011) from dry bulb and RH within ~0.05 C, so it adds no independent
  information beyond temperature and humidity.
* **Not in P0:** streaming (Redpanda), database storage, dashboard, cloud deployment.
