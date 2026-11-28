# Assumptions register

Every numeric parameter lives in `experiments/p0.yaml`. This lists the ones that
drive results and where each comes from. "Design choice" = picked to define a
plausible reference facility; "research assumption" = chosen for sensitivity
analysis, not measured; "instrument spec class" = order of magnitude published for
that class of instrument, **not** checked against a specific datasheet in this repo.

| Parameter | Value | Source type | Note |
|---|---|---|---|
| IT design load | 10 MW, mean 72 % utilisation | design choice | synthetic load profile |
| Liquid capture fraction | 1.0 | design choice | all IT heat reaches the water loop |
| Chiller Carnot efficiency | 0.55, COP clipped 2.5-12 | design choice | simplified chiller model, not a manufacturer curve |
| Tower approach / range | 4 C / 5.5 C | design choice | |
| Warm-water supply | 32 C (ASHRAE W32 class) | design choice | dry cooler approach 8 C, 4 C blend band |
| Pump / fan coefficients | 0.8-1.5 % of heat | design choice | |
| `f_evap` | 0.80 at 25 C dry bulb, slope 0.006/C, clipped 0.55-0.95 | research assumption | common rule-of-thumb range; no tower data |
| `h_fg(T)` | Henderson-Sellers (1984), clipped 2380-2460 kJ/kg | published correlation | |
| Drift | 0.002 % of circulation | research assumption | modern eliminators are often quoted 0.0005-0.005 % |
| CoC setpoint | 4 | design choice | makeup conductivity 400 uS/cm |
| Basin volume | 300 m3 | design choice | sets the solids time constant |
| PI controller gains | kp 20,000 kg/h, ki 0.04 /h | design choice | |
| Flow meter noise | 0.5 % (spec_best), 1 % (typical), 3 % (degraded) | spec class / research assumption | 0.5 % is in the range quoted for electromagnetic meters; the others are assumptions |
| Flow meter static bias | 0.2 / 0.5 / 2 % sigma | spec class / research assumption | |
| Flow meter drift and steps | random walk + steps | research assumption | |
| Model error on `f_evap` | bias 2 / 5 / 10 %, AR(1) 1 / 2 / 4 % | research assumption | the dominant term for leak detection |
| Drift-rate error | lognormal sigma 0.25 / 0.5 / 1.0 | research assumption | |
| Weather forecast error | 0.5 / 0.9 / 1.4 C at 1 / 3 / 6 h | research assumption | no archived forecasts used |
| False-alarm budget | 1 episode per 30 days | design choice | calibrated on the clean validation year |
| Detection-probability target | 0.9 | design choice | |
| Leak duration in Monte Carlo | 72 h | design choice | MDL depends on it |

No universal sensor error figure (such as 10-15 %) is assumed anywhere; uncertainty
is always a named scenario.
