# Daily TROPoe time series

`TIMESERIES_TROPoe.py` runs **one channel/band** at regularly spaced UTC times
on the day of a specified case. The case selects the day; its radiosonde is not
added as an observation constraint. It uses the same VIP generator and prior as
the ordinary runner, but bypasses quarter-hour rounding and the case to-do queue.

```bash
# Ch2 band 33, entire day, every 10 minutes (144 requests: 00:00 through 23:50)
python TIMESERIES_TROPoe.py 202405141859 --channel 2 --band 33

# Ch1, 12:00–18:00 inclusive, every 5 minutes
python TIMESERIES_TROPoe.py 20240514 --channel 1 --start 1200 --end 1800 --interval-minutes 5

# Inspect the schedule without downloading data or running TROPoe
python TIMESERIES_TROPoe.py 20240514 --channel 2 --band 33 --dry-run
```

Defaults are `--start 0000`, `--end 2359`, and `--interval-minutes 10`.
Start/end may also be `HH:MM`. Ranges must stay within the case day. The endpoint
is included only if the spacing lands on it. Band numbers are read dynamically
from `spectralBands.py`; omit `--band` for Ch1. Group band skip settings do not
apply to this explicit single-band runner.

`--average-minutes` controls the VIP `tres` averaging window (default 10 minutes),
independently of spacing. For example, 5-minute spacing with 10-minute averaging
can produce overlapping observation windows. Exact requested hours are passed to
the solver with ten decimal places. Actual solver timestamps are retained, not
relabeled to look like exact requests. A record must be within 60 seconds of its
request (or less than half the spacing for intervals shorter than 3 minutes).
No output, ambiguous output, or output farther away is recorded as a failure;
this detects solver versions whose internal time selection does not support the
requested cadence. Missing observations can therefore leave gaps in the series.

## Output and resume

`config.py` defines a separate `TIMESERIES_RETRIEVAL_DIR`, defaulting to:

```text
/data/tropoe_timeseries/sgp/Ch2_B33/tropoeSeries_Ch2_B33.20240514.nc
```

Use `--output-dir PATH` to override its root. This root must be outside
`UNIVERSAL_RETRIEVAL_DIR`; daily series are not added to the sounding-case catalog,
classification manifests, or retrieval to-do list. All selected intervals for
the same UTC day/band accumulate in this one NetCDF, including intervals added
by later runs with a different start/end or spacing.

Each successful interval appends a record along the unlimited `time` dimension.
The implementation writes a complete replacement to a temporary NetCDF then
atomically replaces the daily file. This avoids partial records after interruption;
it rewrites existing records rather than doing an unsafe in-place append.
A per-day/band lock prevents simultaneous writers. Different days or bands may
run in separate processes. Use a filesystem supporting POSIX locks/atomic rename.

- `time`: actual solver timestamp, CF seconds since Unix epoch.
- `requested_time`: unrounded requested timestamp in the same units.
- `base_time`: midnight UTC of the selected day; `time_offset` is seconds from it.
- `hour`: actual UTC decimal hour.
- All retrieval/QC fields are preserved. Finite T/q profiles with QC 2 or 3 are
  retained, so a completed interval does **not** imply a good/converged solution.
- Prior arrays such as `Xa` and `Sa` gain a time dimension so recentering changes
  are preserved. Fixed grids and observation definitions must agree across runs;
  a mismatch fails that interval instead of silently aligning incompatible arrays.
- `source_metadata(time)` preserves each source file's global attributes as JSON;
  `source_file(time)` records its original filename. Daily global attributes retain
  the first source's attributes plus series bookkeeping; consult `source_metadata`
  for per-interval solver settings and runtime details.

Rerun the same command to resume. Already saved **requested times** are skipped
without input downloads or solver execution. A fingerprint checks VIP scientific
settings and prior-file contents before extending the file. If these change, use
another `--output-dir` rather than mixing configurations in one series. Changes
to solver source/version itself are not fingerprinted; use a different directory
when comparing solver versions. No automatic replacement of existing intervals
is performed.

Failures normally log an error and advance to the next time. The process exits
with status 1 if any intervals failed (0 otherwise). `--fail-fast` stops at the
first failure. A sibling `.failures.jsonl` contains failure history; failed worker
directories printed in the console retain the VIP, command, scratch files and any
output for inspection. This historical log is not a current missing-times list.
Successful worker directories are removed. Ctrl-C preserves previous appends;
rerunning retries the unfinished interval.

## Inputs and runtime

Run inside the same environment/container that runs `SINGLE_TROPoe.py`, with
`xarray` and `netCDF4` installed. The solver defaults to `RUN_DIR/TROPoe.py` and
the prior to `DATA_DIR/prior.MIDLAT.nc`; override with `--tropoe-script` and
`--prior`. Each invocation has a separate working directory and LBL scratch area.
External LBL executables/data must remain configured as for the existing runner.

Before running an unfinished interval, the shared ARM input preparer checks and
downloads the relevant channel, summary, engineering and surface streams, including
neighboring days near midnight. Successful stream/day checks are reused through
the process. AOD remains optional. Padding is at least the averaging window or
`RETRIEVAL_INPUT_PADDING_MINUTES`, whichever is larger. `--offline` bypasses
catalog checks/downloads and relies on local data. `--verbose 0|1|2|3` is passed
through to TROPoe. Solver console output is streamed normally.
