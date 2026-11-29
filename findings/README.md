# christopherowen/dgx-spark-fan-control PR #5 on EC 3.13.7

PR #5 widens the capability matcher to accept this EC's symmetric 975–4350 RPM profile.
With it the driver binds, reads capabilities and telemetry (matching the ACPI hwmon fan
readings), but every lower-clamp write (op 5) completes with an EC-error status, for
2700 RPM, 4350 RPM and state 12. No floor is ever applied.

The packet relay also keeps a cached EC-error completion that the stock driver's
preflight treats as fatal, so after the first rejection even capability reads fail until
the relay is treated as idle. `pr5-preflight-patch.diff` is the local workaround used to
keep testing (it fixes reads, not the rejected writes). `pr5-idle*.log` are the runs.
