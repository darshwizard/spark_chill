# Testing tools

[← back to README](../README.md)

These scripts produced the numbers in [results](results.md). They're for measuring and
experimenting, not normal use, and they need root. **Stop the installed services first**
(`sudo systemctl stop spark-chill-fan spark-chill-throttle spark-chill-module`). Two
controllers must never run at once.

## Build a test copy of the driver

```sh
make -C /lib/modules/$(uname -r)/build M=$PWD/kernel modules
# With Secure Boot on, sign it with your enrolled key (see secure-boot.md):
/usr/src/linux-headers-$(uname -r)/scripts/sign-file sha256 MOK.priv MOK.der kernel/dgx_spark_fan.ko
sudo python3 controller/load_driver.py kernel/dgx_spark_fan.ko    # loads it, inactive
```

## Supervised load test: `tools/run-ctl.sh`

Runs the fan controller, the throttle and a synthetic load together:

```sh
nvcc -O2 -o tools/burn tools/burn.cu          # GPU load program
sudo tools/run-ctl.sh full full 600 150       # NAME LOAD(full|gpu|cpuhalf|none) LOAD_SECONDS COOLDOWN_SECONDS
```

An independent guard stops the load at 87 °C. On exit the script clears the fan input,
restores clocks and unloads the driver. Output goes to `runs-local/NAME/`.

## Fan step sweep: `tools/pm-sweep.sh`

At idle, feeds the EC 78 to 99 °C for 25 s each and logs fan duty and RPM. This is how
the step table in [how it works](how-it-works.md) was measured.

## Real inference soak: `tools/inkling-soak.sh`

```sh
sudo KO=kernel/dgx_spark_fan.ko MODELS=/path/to/hf-cache tools/inkling-soak.sh OUTDIR 1200 600
```

- **What it does:** starts Inkling-2-Mini in the pinned vLLM container and pins the fans at
  100%. Phase A (inference only) runs for the first number of seconds. Phase B adds an
  all-core CPU load for the second number.
- **Load:** four clients ([`inkling_client.py`](../tools/inkling_client.py)) keep re-sending
  fresh ~131K-token prompts.
- **Logging and guard:** [`soak_sampler.py`](../tools/soak_sampler.py) logs every 2 s and
  stops everything at 88 °C.
- **Prompts:** expects four synthetic `prompt-long-131072-user{0..3}.txt.gz` archives in
  `OUTDIR/../prompts`.

## Failure-mode tests: `tools/failure-tests.sh`

Runs against the **installed** services under full CPU+GPU load. With the fans at 100% it:

1. freezes the controller
2. stops the fan service
3. restarts the fan service
4. unloads the driver

Each time it checks that the firmware takes the fans back within about 20 s, and that the
services recover.

```sh
sudo BURN=tools/burn tools/failure-tests.sh OUTDIR
```

## Throttle and long soaks: `tools/throttle-soak.sh`

Adds load while the **installed** services stay in charge. Phase 1 runs Inkling inference
plus an all-core CPU load. Phase 2 runs inference only. Set the phase 1 length to 0 for an
inference-only soak.

```sh
sudo MODELS=/path/to/hf-cache tools/throttle-soak.sh OUTDIR 2400 600   # throttle test
sudo MODELS=/path/to/hf-cache tools/throttle-soak.sh OUTDIR 0 10800    # 3-hour soak
```

## Quick CPU heat test: `tools/cpu-load-test.py`

Loads every CPU core and samples temperatures, the ACPI fan readings and the throttle state
every 0.5 s. It stops at a temperature cutoff. It needs no GPU, model or root, so it works
on any firmware; the [EC 3.5.8](ec-3.5.8.md) numbers come from it.

```sh
python3 tools/cpu-load-test.py OUTDIR LABEL 300 92   # 300 s of load, stop at 92 °C
```

## Unit tests

```sh
(cd controller && python3 -m unittest)
(cd throttle && python3 -m unittest)
```

They use fake sensors and a simulated clock. They make no hardware calls.
