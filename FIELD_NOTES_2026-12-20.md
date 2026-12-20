# Field and bench notes, 2026-12-20

Branch `feat/2026-12-plan-implementation` (PR #65) at `71c7169`. Written from
the Windows PC session that ran the bench test over SSH and pulled these logs.
Where something is an interpretation rather than a measurement it says so.

**Status after today:**
- The RoboClaw part of Buffer=1 has been **bench-tested** (Part A, 4 of 7 steps).
- The yaw-feedback layer has **one completed field run** on route 66.
- Nothing is field-validated.

## What was deployed

- **On the Pi:** `feat/2026-12-plan-implementation` @ `71c7169`, checked out
  about 11:00 and rebooted. It has one local edit, the user's choice:
  `hold_stop_shaped = False`.
- **Defaults otherwise.** Kept on purpose by the user: `test_day_limits =
  False`, so there is no off-track abort and any start pose is accepted.
- **No stored pull estimate at the start.** `config.json` had none until
  run 1 saved one.
- **Pi software:** Python **3.11.2**, not 3.9; pyubx2 1.2.51, pynmeagps
  1.0.49. All three suites pass there from a `git archive` copy: Repeat 1333
  (1 skipped), scripts 69 (1 skipped), bench 84.
- **Boots today:** power-on 10:58, then clean reboots at 11:04 and 11:19. The
  Pi has no clock battery, so each boot starts at 2024-12-01 until NTP sets it.

## 1. Static base (10:45), files in `base/`

Read-only poll of the static base F9P over USB on the PC, using
`base/base_health_check.py` (polls and CFG-VALGET only, no writes).

| Check | Result |
|---|---|
| Firmware and uptime | HPG 1.51; up 20.9 days with no reset |
| Mode and position | `CFG-TMODE-MODE = 2` (FIXED) at 37.900955965, -97.664199836, h 409.3115 m (ellipsoid); declared `FIXED_POS_ACC` 1.0 m |
| RTCM output | Only on UART2 (57600) and USB: 1005 and 1074/1084/1094/1124 at 1 Hz, 1230 every 5 s. UART1/I2C/SPI have RTCM enabled but no messages. |
| UART2 load | About 500 B/s, 9% of baud |
| TX buffers | 0 `alloc`, 0 `mem` in 352 MON-COMMS/MON-TXBUF replies over 180 s; peak usage since power-up 10% |
| Signals | 36 satellites, median 41 dB-Hz; jamming indicator 4-6/255 |
| Antenna status | DONTKNOW (supervision not configured) |

**Conclusion:** the static base is ruled out as a source of overflow or a
moving frame. Delivery over the SiK link to the moving base was **not**
checked. Open question: is the SiK radio wired to the base's UART2 TX? It
must be, because UART1 sends nothing.

## 2. RoboClaw Buffer bench test (Part A), files in `bench/2026-12-20/`

**Controller identity** (`roboclaw_identity_*.txt`, first time recorded):

| Item | Value |
|---|---|
| Firmware | `USB Roboclaw 2x15a v4.4.3` |
| Position PID, both channels | Kp 5.5, Ki 0, Kd 0, KiMax 0, deadzone 0, limits 420-1450 |
| Velocity | QPPS 480 |
| Encoder mode | 0x41 / 0x41 |
| Status word | 0x20000000 (not decoded) |
| Serial timeout (cmd 15) | 0 |
| Battery | 12.1 V, falling to 11.8 V under load |
| Encoders at rest | 1088-1096 |
| Hold current with the handles on | M1 1.7 A, M2 0.6 A |

On the encoder mode: the tool's label says "bit 7 = absolute/analog". My
reading of the Basicmicro manual is that **bit 0** is absolute and bit 7 is
RC/analog support, so 0x41 = absolute plus one direction bit. Please verify
before relying on that label. The same label is in
`readRecordedRun._ROBOCLAW_IDENTITY_READS`.

**Results.** The test was run twice: first with the handles disconnected
(unloaded, by mistake), then with them connected. Engine off both times.
Loaded and unloaded agree within about 10 counts. The table is the loaded
session.

| Step | Buffer 0 | Buffer 1 | Verdict |
|---|---|---|---|
| `pulse` | peak 715-730, depth 1 | peak 666-680 (pass ≤640), depth 0 | INCONCLUSIVE |
| `alternate` | settled 5.2 s after the last command, depth 9 | settled 0.27-0.37 s | **PASS** |
| `stop` | travelled to 776-803, neutral after 1.4 s | travelled to 896-919 (pass ≥950), neutral after 0.77-0.82 s | INCONCLUSIVE |
| `resend` | n/a | single 1.89 s, re-sent 1.89 s (×1.00), ramp 1.91 s (×1.01) | QUEUE (see below) |

**My interpretation** (not the tool's):

- **Buffer=1 pre-empts on this controller,** and re-sending every 200 ms costs
  nothing. There is no restart-from-rest.
- **The `pulse`/`stop` overshoot is the motion profile, not a queue.** At accel
  8000 the setpoint reaches about 940 counts within 0.2 s, while the actuator
  moves only about 73 counts/epoch under load. In `resend` the RoboClaw
  reports the 680-count move as done after about 0.58 s (buffer back to 128);
  the actuator needs 1.89 s. A stop issued while the setpoint is running away
  is therefore chased for about 0.4 s. The thresholds (pass ≤640 / ≥950)
  assumed less setpoint lead than this controller has.
- **The `resend` QUEUE verdict rests on isolated samples.** Under Buffer=1, M2
  read `129` or `1` in 9 single 10 ms samples out of about 3800 across all
  sub-tests. M1 never did. Timing shows no delay.
- **The actuators are slower than the docs expect:** about 73 counts per
  200 ms under load, against the 92 the docs use.

By the procedure's letter this is not a PASS. The user chose to proceed to the
field anyway, attended, with the kill switch manned.

**Not run:** `accel`, `replay` (A5), Part B drive map, and the wheels-off
sign check.

## 3. Field runs, route 66

`66_20260830-114454_GPSData.csv`. It is **not** nearly straight: it is a
37.2 m clockwise loop. About 12 m north, a smooth right bend, about 6 m east,
a right bend, about 9 m south, a right bend, about 5 m west. It ends 4.2 m
from its start.

| | Run 1 | Run 2 |
|---|---|---|
| Logs | `readRecordedRun-2026-12-20_11-23-28.log`, `2026-12-20_11-23-29_navigation_log.csv` | `readRecordedRun-2026-12-20_11-25-50.log`, `2026-12-20_11-25-51_navigation_log.csv` |
| RTK ready after | 53.1 s (just out of the shop) | 4.8 s |
| Start pose (skip-acquire) | 4.3 m from route start, heading 63° (-60° off route) | 4.2 m from route start, heading 31° (-29° off route) |
| Outcome | Operator killed the engine at about t = 8.5 s ("went too far left"); software then exit 4, no progress for 25 epochs; neutral verified | **Exit 0, path complete**, 37.2 m in 43 s |
| GPS speed | n/a | median 0.99 m/s (commanded 1.17) |
| Travel direction minus GPS heading (from positions) | **-13.0° median** (IQR -15.1..-10.7), 30/30 negative | -0.7° (IQR -5.5..+3.6) |
| Antenna baseline min/med/max | **0.591/0.655/0.758 m** | 0.575/0.599/0.639 m |
| Pull estimate | 0 → -0.101 rad/s (32 adapting epochs) | -0.101 → **-0.161 rad/s** (171 adapting, 41 of 212 frozen, 0 fallbacks) |
| GNSS holds | start dwell only | 1 (start dwell, 0.9 s); 218 epochs paired by time tag, 0 mismatched |

**Run 2 tracking** (signed cross-track, driven rows):

| Rows | Median | p95 | Max |
|---|---|---|---|
| All | 0.45 m | 1.59 m | 1.86 m |
| After first within 0.5 m (reached at progress 1.4 m) | 0.34 m | 1.31 m | 1.86 m |

`scripts/analyze_run.py` reports p50 0.29 / p95 3.00 / max 4.24 m because it
counts the start offset. Its other figures:
- Radius fidelity (achieved/commanded) median **0.93×**. November right turns
  were about 2.6×.
- No rail saturation. 47 rows had a side at or above 950.
- Maximum |heading - COG| 24-26°.

**Speed constant.** On 47 straight epochs (|w_target| < 0.05) the GPS speed
was 1.06 m/s against 1.08 m/s from ks × (1100 - read-back), a ratio of 1.00.
So ks looks right. Commanded speed sits higher (1.26) because the read-back
lags the command, mostly because of the right-side pull trim of about 60-75
counts.

**Run 1, interpretation.**
- The moving-baseline heading solution was wrong by about 10-13° right after
  leaving the shop.
- The 25-epoch readiness gate passed: every flag was valid and the baseline
  read 0.737 m on the ready line.
- With the GPS heading lined up on the route, the mower travelled about 13°
  left of it, and the near-parallel arrow law barely corrects that.
- `gnss_expected_baseline_m = 0.60` with tolerance 0.05 would have refused this
  run and accepted all of run 2. It is off by default, and the spacing should
  be tape-measured first.

**The usual start spot.** It is 2-3 m west and 3.5-3.9 m south of route 66's
start, heading north-east. The 2026-11-15 14:04:12 start was the same: 4.9 m
away, heading 53°. So the start offset is where the operator parks, not a new
frame shift since November.

## 4. After run 2: heading solution down

From about 11:27 the rover's NAV-RELPOSNED read:

| Field | Value |
|---|---|
| `carrSoln` | 0 or 1 |
| `relPosValid` | 0 |
| `relPosHeadingValid` | 0 |
| **`isMoving`** | **0** |
| `refPosMiss` / `refObsMiss` | 0 / 0 |
| `diffSoln` | 1 |
| GNRMC | status A, posMode **D** |

The menu's heading capture saved nothing newer than 11:26:58, still the case
at 11:34:52. Both runs had logged `Initial Moving Baseline state: active`.

The cause is unknown. Suggested next step: plug the rear (moving base) F9P into
a PC and run `base/base_health_check.py` on it to read TX-buffer errors and its
fix state.

The `ERROR Unknown protocol header` in `selectMode_20261220-111950.log` at
11:33:10 was caused by my read-only probe sharing the GPS port with the menu.
It is not a fault.

## 5. Housekeeping

- **The Pi's `~/Documents/ReMow-Rover-Logs` clone is git-corrupt again,** with
  an empty loose object `c72f57f…`, so the auto-upload failed silently today.
  These files were committed from the PC at the uploader's paths, so a
  repaired uploader will skip identical files. `selectMode_20261220-111950.log`
  was still growing, so the Pi's copy will be newer.
- **`config.json` here is the Pi's snapshot** after run 2 (yaw bias
  -0.16122).
- **Today's bench and field results also exist under `bench/results/2026-12-20/`
  in the code repo** on the PC. That folder is git-ignored.

## 6. Afternoon: one run with the four changes (14:31:29)

Written after the morning sections. Where this section and section 3 disagree
on cross-track figures, this one is right (see "Correction" below).

### What was deployed

Branch tip `3f5b700`, four commits after `6ba9ec1`, pulled on the Pi at about
14:24 while parked. Local edit kept: `hold_stop_shaped = False`.
`test_day_limits = False`. On the Pi the Repeat suite passes from an
unmodified `git archive` copy of `3f5b700` (1405 tests, 1 skipped; Python
3.11.2). In the deployed folder 8 shaped-hold-stop tests fail because of the
local edit, and nothing else.

| Commit | Change | Constant |
|---|---|---|
| `21a3275` | Antenna-spacing check on | `gnss_expected_baseline_m = 0.597`, `gnss_baseline_tolerance_m = 0.05` |
| `b2a17dc` | Desired speed smoothed | `desired_speed_slew_mps2 = 0.25` |
| `9da2aba` | Inside-wheel limit off, reverse allowed; adaptation hold-off | `yaw_inner_wheel_limit_counts = 1450`, `yaw_adapt_holdoff_epochs = 6` |
| `3f5b700` | Gary's lead | `gary_arrow_lead_m = 2.0` |

Decisions: the spacing check by the user (tape: 23.5 in = 0.597 m); the
inside-wheel limit, the lead and the speed smoothing by Gary; reverse, and
the 1450 limit, by the user. `docs/CHANGES-2026-12.md` section 10 describes
them. At the time of the run that section, and the soak comparison in it,
were not yet committed.

### Run 3: `readRecordedRun-2026-12-20_14-31-29.log`, `2026-12-20_14-31-29_navigation_log.csv`

Route 66. **Exit 0, path complete**, 37.2 m, 214 driven epochs, 13 held.
Pull estimate warm-started at -0.1612 rad/s (from run 2).

- **Start:** ready after 4.9 s, 25 of 25 epochs accepted by the spacing
  check. Start pose 3.54 m from the route start, heading 44.8 deg, 42 deg off
  the route direction.
- **One spacing hold, 3 s after the start:** `baseline 0.647 m is not 0.597
  +/- 0.050 m`, two invalid epochs in one stretch, 8 held epochs (1.6 s) with
  the resume dwell. While driving the reported spacing was 0.568 to 0.645 m
  (median 0.598). So good readings reach the top edge of the band. This is a
  false stop; the heading was not wrong (heading against travel bearing:
  median 5.9 deg).
- **Inside wheel:** commanded past 950 on 40 epochs, past neutral on 1 epoch
  (count 1180 at 36.3 m, radius 0.41 m RIGHT). Read-back past neutral on the
  2 epochs after it: 1102 and 1143. Whether the wheel turned backwards at
  1143 is not known (the reverse side of the dead band is unmeasured); it was
  0.4 s in the last metre of the route.
- **Desired speed:** largest epoch-to-epoch change 0.053 m/s (0.297 on
  run 2). Command-slew-limited epochs: 22, the same as run 2.
- **Pull estimate:** -0.161 at the start, as far as -0.256 in the bends,
  -0.203 at the end, adapted on 154 epochs, frozen on 60 of 214, no fallback.
  Saved to `config.json`.

### Run 3 against run 2

`cross_track_error`, driven rows, from the first row within 0.5 m of the
route:

| | Run 2 (11:25:50, `71c7169`) | Run 3 (14:31:29, `3f5b700`) |
|---|---|---|
| Median | 0.25 m | 0.23 m |
| 95th percentile | 0.72 m | 0.97 m |
| Maximum | 0.84 m | 1.36 m |
| Where the maximum was | 21.7 m along (second bend) | 33.5 m along (last leg) |
| Maximum by 6 m of route, from 0 | 0.51, 0.40, 0.43, 0.84, 0.35, 0.43, 0.29 | 0.43, 0.26, 0.37, 0.38, 0.54, 1.36, 0.38 |
| GPS speed, median | 0.99 m/s | 0.92 m/s |
| Radius fidelity (`analyze_run.py`, median) | 0.93x | 0.88x |

One run each. The tight second bend tracked better with the changes (0.38
against 0.84 m) and the last leg worse (1.36 against 0.43 m). Which change
did which cannot be told from one run: all four went on together.

### Correction to section 3

Section 3 gives run 2's tracking as "median 0.34 m, p95 1.31 m, max 1.86 m".
Those figures used the `signed_cross_track` column. That column is not the
distance to the route; on run 3 it read +2.30 m at a point where
`cross_track_error` was under 1.4 m. On `cross_track_error` run 2 was
median 0.25, p95 0.72, max 0.84 m, as in the table above. The Pi-side
watcher script used the same wrong column, so the figures relayed live
during run 3 (up to 2.85 m) were also too high.

### Open after this run

- **Spacing tolerance.** 0.05 m gave a false stop on a good fix. Good
  readings so far: 0.575 to 0.639 (run 2), 0.568 to 0.647 (run 3). The wrong
  fix of run 1 read 0.735 to 0.750 at the start and 0.591 to 0.758 while
  driving. 0.07 was suggested to the user; not changed.
- **The pull estimate moved by about 0.09 rad/s through the bends** and came
  most of the way back. Whether that is the hold-off not covering enough, a
  real change of pull in turns, or the 2 m lead, is not known.
- **Soak comparison (plant model, not the mower).** Fault-free runs on shared
  seeds: the four changes together complete less often and track wider than
  the branch at `6ba9ec1`; run one at a time, the 2 m lead widens the typical
  error and the inside-wheel change adds aborts. Figures will be in
  `docs/CHANGES-2026-12.md` section 10.5 once the runs finish. The model's
  reverse side is a guess.
