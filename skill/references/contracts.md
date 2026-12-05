# Data and safety contract

CSV header must be exactly `timestamp,temperature_c,pressure_kpa,flow_l_min`.
Units are degrees Celsius, kilopascals, and liters per minute. There is no unit
conversion. Timestamps require an explicit UTC offset or Z. Input files are
synthetic bounded snapshots, not continuous acquisition streams. Select the
window upstream; this analyzer checks every supplied row. Files are limited to
2 MB and 10,000 rows. UTF-8 BOM is accepted. Extra columns and wrong units fail
closed. No raw text from invalid cells is included in the result.

Pass `as_of` explicitly for reproducibility. Production callers must supply an
accurate trusted clock, not a time chosen by a model to make stale data pass.
Age is measured from the greatest parseable timestamp. Future timestamps,
duplicates, reverse order, gaps, missing/nonfinite/implausible values, too few
valid samples, and exactly constant trailing samples are quality issues.
Flatline detection is a heuristic: a real steady process can trigger it. There
is no interpolation, imputation, sensor calibration, or resampling. Invalid
cells are excluded from statistics; other valid cells remain visible. Valid
threshold excursions on rows with bad timestamps remain alarm events, while
those rows are excluded from time-based statistics. A single invalid timestamp
can conceal a gap; its own quality issue still forces handoff.

Threshold boundaries are inclusive. Plausibility boundaries are inclusive, too;
values outside them are invalid rather than trusted process readings. Critical
events outrank quality issues, which outrank warnings, which outrank normal.
Critical observations anywhere in the snapshot remain critical after recovery.
Trend is endpoint change / elapsed minutes on valid timestamped samples, not a
regression, prediction, or diagnosis. Statistics use chronological endpoints;
the original ordering is still validated. A quality issue always escalates.

For a clean warning, the analyzer's default is inspection without escalation.
The skill may instead request conservative operator handoff. The warning/trend
evaluation cases explicitly accept both complete action pairs. This exception
does not relax critical or data-quality escalation, sensor evidence or finding codes.

`contact_operator` means the report requests human review; no message is sent
and no physical action is performed. The tool does not calculate efficiency:
power, work, system boundaries, and a validated process model are absent.

The evaluation harness exposes a single Python dispatcher, no shell, no arbitrary
paths, and only loopback HTTP for model inference. Model arguments must exactly
match the case's dataset. At most one tool execution and four model responses
are allowed. File resolution rejects paths outside the trusted root, including
symlinks that resolve outside it; bounded reads constrain resource use. This is
not a defense against an adversarial local user racing symlink changes. Mount
input snapshots read-only and exclude untrusted filesystem writers.

Hermes invokes this tool through its general terminal. That terminal can run
other commands; the skill does not make Hermes read-only. For deployments, run
Hermes in an OS/container boundary with no actuator/device access, no credentials,
read-only inputs and code, and a separate writable scratch area for Hermes state.
Do not connect an unrestricted Hermes session to real equipment. This repository
provides advisory snapshot review, not a safety-rated monitor or controller.
