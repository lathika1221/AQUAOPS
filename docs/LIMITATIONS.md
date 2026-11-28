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
* **Not in P0:** streaming (Redpanda), database storage, dashboard, cloud deployment.
