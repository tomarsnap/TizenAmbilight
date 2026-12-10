# TizenAmbilight on a Samsung S90C: findings

Notes from getting [TizenAmbilight](https://github.com/RitwickVerma/TizenAmbilight) running on a 2023
Samsung S90C (Tizen 8.0), on 2026-10-25. Upstream supports only a 2025 S84F (Tizen 9). This file records
what works, what is blocked and why, the measurements behind the colour calibration, and the open leads
for better capture.

**Status (2026-11-15):** **full-frame video-plane capture works** (960×540 NV12, ≈33 ms per capture, ≈17 fps
end to end) once the app loads a stub `libtzcapturec.so` before the capture library; see section 2.6.
The TV's colour measurement ("Hue Sync" API, `ve_*`, section 2.3) remains the fallback for DRM-protected video.

---

## 1. The hardware

| | |
|---|---|
| TV | QE77S90CATXXH (S90C, 77", OLED, 2023), firmware below |
| Firmware | Tizen **8.0.0** (`/etc/tizen-release`: `T-PTMCDEUC-0080-REL-202506210102`), kernel 5.4.77, **32-bit ARM** |
| Video backend | `FRC-[PONTUS][120Hz][HW:04] DIMMING-[GLOBAL][00]` (from `ve_get_backend_info`) |
| App identity | uid 5001, SMACK label `User::Pkg::dev.ritwickverma.TizenAmbilight` |
| Signing | Apps2Samsung partner certificate (`VD DEVELOPER Partner CA Class`), made with the Apps2Samsung desktop app |
| WLED | `<wled-ip>`, WLED 0.14.3, ESP, 224 × SK6812 **RGBW** (bus type 30, GRB order), 6 A limiter |
| PC | `<pc-ip>`, KDE Wayland. The TV is also the PC's second screen (`HDMI-A-1`, 1920×1080, HDR + WCG on) |
| Jellyfin | server on the LAN (linuxserver container) |

### LED layout (from the old Hyperion config on the Windows drive)

Source: `Users/<user>/.hyperion/db/hyperion.db`, table `settings`, rows `leds`, `ledConfig` and `device`.

- 224 LEDs, **clockwise** seen from the front. A gap of 88 LEDs at the bottom centre for the stand.
- LED 0 is just left of the gap. Order: bottom-left 7 → left 55 (up) → top 100 → right 55 (down) → bottom-right 7.
- TizenAmbilight assumes a full ring with no gaps. Trick: compute **311 zones** for an imaginary full ring
  (its 16:9 split: top 100, right 56, bottom 99, left 56), send only 224 LEDs, and rotate with
  **`mapOffset` 249**. The 87 zones that no LED uses fall exactly in the stand gap. Found by brute-force
  fit (zone counts 290–330 × all offsets) against the Hyperion LED rectangles. Worst error is about 3 zones,
  at the corners where Hyperion left space empty. Confirmed visually as accurate.

---

## 2. Capture paths investigated

### 2.1 Full-frame video plane (`secvideo_api_capture_video_main`): blocked

- `libvideo-capture.so.0` loads and the symbol resolves (`captureApi=ok`), but every call returns
  **`rc=-95`** (EOPNOTSUPP) with or without video playing (home screen, Jellyfin). Same for every
  `color_format` 0–5.
- Cause: `libvideo-capture.so` is only a thin wrapper. At runtime it `dlopen`s
  **`/prd/usr/lib/libvideo-capture-impl-sec.so`** (string in the binary). If that load fails, every API
  returns `"%s Non implemented Function, Returning Error"`, which is the `-95`.
- `libvideo-capture-impl-sec.so` needs **`libtzcapturec.so`** ("TZ" = TrustZone), and the app may not
  open that file:
  - `dlopen /usr/lib/libtzcapturec.so: Operation not permitted` (EPERM)
  - `File.OpenRead: Access to the path is denied`
  - Its SMACK label is `_` (floor, readable by everyone under SMACK), so **SMACK is not the blocker**.
    EPERM rather than EACCES points to another kernel protection (Samsung LSM or path-based library
    protection), not Unix permissions.
  - `/dev/tzdev`, `/dev/tzdev_invoke`, `/dev/tzrsrc` and `/dev/tzlog` are also denied; `/dev/tzmem` opens.
- **Privileges tried, no effect:** `http://tizen.org/privilege/tee.client` (partner level; it did add the
  app to group **10013**) and `http://developer.samsung.com/privilege/contentanalysis` (public). The
  library still fails with EPERM.
- Same symptom as upstream issue #2 (2021 QN90A). Upstream issue #1 (2025 Q7F) suggests the same lock
  exists on newer models unless the app is signed partner, yet partner signing alone did not unlock it here.
- **Conclusion:** short of root, no sideloaded app gets full-frame capture on this firmware.

### 2.2 Screenshot API (`dc_request_capture_to_file_sync`, `libdisplay-capture-api`): blocked

Returns `rc=1` ("no frame, ret_path empty") permanently. It links `libvideo-capture.so.0`, so it has the
same dependency on the blocked implementation.

### 2.3 Colour measurement / "Hue Sync" API (`libvideoenhance`): **working, in use**

- Tizen 9 firmware exports `ppi_ve_*`, which is all upstream looks for. **Tizen 8 exports `ve_*`**, and
  Tizen 6 and older are said to use `cs_ve_*`. The signatures are identical (confirmed from the C++ names:
  `IVideoEnhancer::get_rgb_measure_condition(VEPPIRgbMeasureInfo_t*)`,
  `set_rgb_measure_position(int,int,int)`, `get_rgb_measure_pixel(int, VEPPIRgbMeasure_t*)`).
  Patched `PpiCapture.cs` to try all three name sets.
- Condition reported by the TV: **2 slots**, 16×16 px block, 20 ms settle, measure space **3840×2160**.
- Throughput: **about 77–97 samples/s** in total. Per-spot refresh = throughput / spots:
  24 spots ≈ 3.3 Hz, **12 spots ≈ 6.4 Hz** (chosen), 8 spots ≈ 10 Hz.
- Each spot measures a 16×16 block of a 4K frame, i.e. a point sample, not an area average.
- Freshness test (`pfresh=2`) **not completed**: "insufficient contrast A=66 B=116 (need >=150)". Needs a
  high-contrast picture to run. On the S84F, 17 ms settle still read fresh (≈ +15% rate).

### 2.4 Other capture-related libraries on the TV (unexplored)

| Library | Notes |
|---|---|
| `libcapi-rm-video-capture.so.0.0.1` | **Most promising lead.** Opens `/dev/video30` and `/dev/dri/card0` directly; does **not** link `libvideo-capture`. Exports `rm_video_capture_open_sdp_hen`, `subscribe_stream`, `set_stream_on/off`, `set_encode_size`, `set_framerate`, `set_bitrate`, `deqevent`, `drm_set_drm_to_encode`. Looks like the hardware-encoder (screen mirroring) path. **`/dev/video10–63` all open for the app** (SMACK `*`). |
| `libscaler-client.so.0` / `libds-tizen-scaler.so.0` | Wayland "tizen scaler" protocol client/server. May give a downscaled composited frame; the video plane may be excluded (it's a hardware overlay). |
| `libep-common-screencapture.so` | Links `libvideo-capture`; `dlopen` fails (undefined symbol `ep_fileutil::CreateDirectory`). |
| `libkeystone-ppi.so.0.1`, `libppi_wrapper.so`, `libppi-acm-core-acmd.so.0.1` | Other picture-processor ("PPI") interfaces, not examined. |
| `/prd/usr/lib/libvideo-capture-impl-sec.so.0.1.0` | **Readable by the app** (not yet pulled). Disassembling it would show exactly how it uses `libtzcapturec`, and whether any part works without it. |
| `Tizen.TV.System.ContentAnalysis.dll` | Samsung's .NET wrapper (`HwCaptureControl`, `IsSupportHWCapture`). Checks `contentanalysis` / `internal/default/platform` in managed code only, then uses `libcapi-video-capture`, so it hits the same block. |

Copies of these binaries (except the impl-sec library) are in `calibration/tv-libs/` (gitignored).

### 2.5 Detecting HDR/SDR and the signal range: AVOC (solved 2026-11-16)

The plane's encoding depends on the source (measured 2026-11-16):

| Source | Transfer, matrix | Range | Plane black / white |
|---|---|---|---|
| PC HDMI, KDE HDR on | PQ, BT.2020 | full | 0 / 148 (203 nits) |
| Jellyfin app, SDR file | gamma, BT.709 | limited | 16 / 235 |
| Jellyfin app, HDR10 file | PQ, BT.2020 | limited | 16 / 143 (203 nits) |

**The TV says which, through AVOC** (AV output control, daemon `avocd`, client `/usr/lib/libavoc.so`).
The app may call it (no privilege error, rc 0, under 1 ms after the first call, about 250 ms):

- `int avoc_get_hdr_type(int *type)`: 0 SDR, 1 HDR10, 2 HLG, 3 HDR10+, 5 CUVA, 6 FreeSync, 7 HDR10+ gaming.
  Signature and enum from Samsung's wrapper `Interop.Avocd` in `/usr/share/dotnet.tizen/framework/Tizen.TV.System.dll`.
  It changed from 1 to 0 within one poll when Jellyfin switched from the HDR10 to the SDR file, and read 1
  on the PC's HDR input.
- `int avoc_get_hdmi_black_level(int, int *out, int)` (signature from disassembly, called with 0, &v, 0):
  1 in the Jellyfin app (limited), 2 on the PC input (full). Samsung's menu names these "Low" and "Normal".
- `avoc_get_pc_mode(int, int *out)`: 0 in Jellyfin, 1 on the PC input (logged, unused).
  `avoc_get_picture_information` returns two ints (0xC0000 in Jellyfin, 0x80001 on the PC), meaning unknown.

`AvocHdr.cs` polls these every 0.5 s on its own thread; `SignalDetect.cs` uses them and falls back to the
picture (black at 0 or 16; bright pixels above 0.80 of the range mean SDR) when AVOC is missing.

Dead ends, for the record: the `ve_*` getters (`ve_get_color_space_info_status`, `ve_get_pc_mode`, ...)
always return 0; the capture call carries no colour metadata; the `sdp` DRM driver's plane and CRTC
properties (`plane_hw_csc` = 0x10202 and all others) are identical for SDR and HDR10; no HDR-related
`/sys` files; the settings key `db/vp/hdr_format` (found in `libep-system-api-common.so`) stays 0.
The firmware string scan that found AVOC is `calibration/Probe3.cs.keep` (27,433 files, 1.3 GiB, 200 s).

### 2.6 Full-frame capture unblocked: stub `libtzcapturec.so` (2026-11-15)

Found with `calibration/Probe.cs.keep` (read-only device probe, two rounds on the TV).

- Disassembling `libvideo-capture-impl-sec.so.0.1.0` (pulled by the probe) shows the normal capture is
  plain DRM ioctls on **`/dev/dri/card1`** (which the app may open): `DRM_IOCTL_SDP_GEM_CREATE_CAPTURE`
  (`0xc0306444`, Y and C buffers) → `MAP_DUMB` → `mmap` → `DRM_IOCTL_SDP_HW_CAPTURE` (`0xc0886452`) /
  `GET_LAST_CAPTURED_DATA` (`0xc0886464`). `TZCAPTURE_*` is called **only** from `scaler_capture_secure`,
  the protected-content branch.
- So `libtzcapturec.so` is needed only to satisfy `DT_NEEDED`. The dynamic linker accepts an already-loaded
  object with the same soname, so the app `dlopen`s `res/libtzcapturec.so` (a 1.6 KB stub whose functions
  return -1, built from `TizenAmbilight/native/`) with `RTLD_GLOBAL`, then `/prd/usr/lib/libvideo-capture-impl-sec.so`.
  Its constructor injects the implementation into `libvideo-capture`, and `secvideo_api_capture_video_main`
  returns `rc=0`. Every other dependency of impl-sec (including `libteec.so`) loads from the system.
- The stub must be **ARM EABI5 soft-float** like the TV's libraries (`readelf -h`).
- Checked on YouTube over the PC's HDMI input (HDR): real frames, 40/40 captures `rc=0`, 4–100 ms each.
  Protected content is expected to fail in the secure branch and fall back to the sampler (`rc=-4` path):
  not yet observed.
- Round-1 inventory, for reference: `/dev/video30–33` are `sdp-hen` H.264 encoders (no raw output,
  `rm_video_capture_is_supported()` = false); `/dev/dri/card0` is the display (`sdp` DRM, plane 70 = video
  plane at 3840×2160, `GetFB` hands out GEM handles for the graphics planes); no writeback connector, atomic
  refused. Not needed any more.

---

## 3. What the measurement API reports (important for calibration)

The `ve_*` values (10-bit, 0–1023) are the **TV's internal signal, not display colour**. Their scale and
colour balance **depend on the source**:

| Source | White (R,G,B) | Grey 50% | Red | Notes |
|---|---|---|---|---|
| PC over HDMI, **HDR** on | 445, 462, 461 | 212, 220, 220 | 406, 128, 54 | ≈ linear in sRGB code value; primaries pale, BT.2020-in-PQ-like |
| PC over HDMI, **SDR** | 890, 928, 922 | 534, 555, 553 | 832, 203, 0 | 2× scale, non-linear midtones |
| **Jellyfin app, SDR** (H.264 BT.709) | 986, 994, 838 | 469, 473, 399 | 827, 255, 112 | warm white (blue low) |
| **Jellyfin app, HDR10** (HEVC PQ, 203-nit white) | 690, 695, 586 | 462, 465, 392 | 571, 171, 63 | ≈ 0.6–0.7 × Jellyfin SDR, same colour balance |

Full patch tables: `calibration/data/` and in `calibration/fitj.py` / `fitm2.py`.

Consequences:

- **Within the Jellyfin app, SDR and HDR differ mainly by a brightness factor**, so one calibration that
  ignores overall brightness (see below) covers both. HDR comes out about 30% dimmer, which is acceptable.
- **The PC's HDMI input is a different domain.** The Jellyfin calibration over-brightens it (greys, salmon
  and brown turn white or yellow). Supporting both needs per-source calibrations plus source detection.
- A textbook HDR decode (PQ → BT.2020 → 709) fixed the primaries on HDMI-HDR but crushed midtones and
  tinted whites cyan. **An empirical fit beat the standard maths.**

### 3.1 Strip colour stage (2026-11-16, tuned by eye)

Decoding gives the screen's RGB; the strip still needs its own correction, which never existed before.
It runs last (`WledOutput.BuildDrgbMapped`), in linear light, and applies to both capture paths:

| Problem seen on the strip | Cause | Setting |
|---|---|---|
| Mixed colours pale, toward yellow/white | gamma-coded channel ratios sent to linear PWM | `chromaGamma 2.2` |
| Green too green (emerald) | strip green ~520 nm vs sRGB ~550 nm | `greenToRed 0.25` |
| Yellow too green, cyan too blue, orange too saturated | strip primaries' relative strength | `chromaGain 1/0.9/0.75` |
| Dark brown reads orange | no surround on a lone LED | `darkDesat 0.4@160` (gamma-coded since v6-s90c.9: in linear light it added blue and turned brown pink) |
| Dark navy (and dark red/green) a visible dim colour, not near black | same: no surround | `darkToe 40` (2026-12-07) |
| White and pastels orange | warm white LED (WLED auto-white "Brighter", then "Accurate") | `wledRgbw 1`, WLED auto-white **None**, `whiteTint 0.2/-0.1/0.8` |
| Dark scenes: strip ~5x brighter than the OLED near black | `gamma 0.6` is an exponent of ~1.7, the TV uses 2.4 | `gamma 0.5`, `darkToe 20` (2026-12-10) |
| Near-black patches green, red or pink specks | 8-bit LEDs: at 1-3 steps rounding sets the hue; dark compression blotches survive 10 px zones | `darkCut 3`, `spatialPasses 8`, rounding keeps the leading channel ahead |
| Dark brown pink, dark grey-teal blue | the W LED's tint correction is far too coarse at 1-2 steps; the strip's RGB grey is cool | `whiteFull 40` (W share and tint fade in), `whiteLow 0.3` (some plain warm W at black) |

Tools added 2026-12-10: `calibration/viewer.py` (captured frame shown with the TV's gamma 2.4, all 311 zone colours,
and WLED's live LED output x1 and x8, on one page) and override tokens `ovs/ove/ovr/ovg/ovb/ovw` in `knobs.py`
to add fixed steps to a range of LEDs. Lessons: at 3-7 of 255 a one-step change in blue was invisible, while one step
of plain warm W turned a cold dark grey neutral; W with full tint went pink, W carrying the whole grey went yellow.
The frame preview must use gamma 2.4: shown as sRGB, near-black looked ~10x too bright and dark brown read olive.

Method: `calibration/mkcard.py` test cards on the PC input (HDR off for SDR), the stale fade off
(`stale=0`, or still cards dim and look wrong), and `calibration/knobs.py` sliders for live tokens.
HDR has its own white-LED tint set (`hdrWhiteTint*`, defaults = the SDR values); the HDR whites card on
the PC input looked right with them, so it is untuned headroom for now.
WLED's own auto-white was 1 (Brighter) before 2026-11-16 and is now 0 (None); set it back to 1 if
`wledRgbw` is turned off, or whites lose the white LED.

### Calibration model in use

Root-polynomial colour correction (Finlayson et al.). Features on white-normalised input:
`r, g, b, √(rg), √(gb), √(rb)`, giving 18 coefficients plus the white reference. It scales with
brightness, which is why one fit works for SDR and HDR. Fitted with `calibration/fitj.py` on the Jellyfin
SDR and HDR10 runs together: **RMS error ≈ 11/255** (white 249,255,255; SDR salmon 255,115,102 for
250,128,114; HDR peach 182,132,98 for 178,134,112).

Stored in `TizenAmbilight/config.json` as `ppiCal` (21 numbers: white R,G,B, then 3 rows of 6):

```
986,994,838,-0.28505,-2.76982,0.05827,4.1143,-0.2405,0.09987,-0.88135,0.29173,-0.32897,1.62928,0.41442,-0.11464,-0.06871,-0.80847,0.68459,-0.08461,1.14391,0.14295
```

Applied in `PpiCapture.Snapshot` before interpolation. `ppiCalOn: 0` or the live token `pcal=0` turns it off.

### Other tuning that mattered

- Upstream's tone settings are tuned for the video plane and **shift Hue Sync colours toward blue**:
  `black=12` cuts the weaker channel proportionally harder, and adaptive gamma ≈1.5 grows the dominant
  channel. Final values: `black 0`, `adaptiveGamma 0`, `gamma 1.0`, `saturation 1.0`.
- `alpha 0.5` (lighter smoothing) and `ppiZones 12` for action scenes.
- **Dark scenes (2026-11-12): `gamma 0.6`.** The measured values are gamma-encoded signal, and WLED
  has realtime gamma correction off (`if.live.no-gc: true`), so `gamma 1.0` drove the LEDs linearly
  from code values: 50% grey gave 50% LED light where the screen shows about 20%, and dark scenes were
  far too bright. Gamma < 1 is now allowed (0.25–4; `out = in^(1/gamma)`): 0.6 puts 50% grey at about
  31%, 0.45 would match the screen. The tone map scales R, G and B by one factor taken from the
  **brightest channel** (was luma, which crushed saturated blues and reds once the curve darkens).
  WLED's own realtime gamma is per channel (2.8) and would pull pale colours toward saturated ones,
  undoing the calibration, so it stays off.
- **Scene cuts (2026-11-12): per-zone snap.** Upstream picks the fast alpha (`alphaFast 0.75`) only
  when the mean delta over all zones exceeds `alphaCut 18`. The rolling sampler re-measures two spots
  per frame, so that mean never crosses the cut and cuts were always smoothed. The sampler path now
  decides per zone (`ZoneColors.SmoothTowardsPerZone`): each zone snaps as soon as its spot is
  re-measured after a jump. Remaining delay is mostly the spot refresh (12 spots ≈ 6.4 Hz each).
- WLED **auto-white "Brighter"** (adds W on top of RGB) gives near-neutral whites on this strip.
  "Accurate" (W only) is too yellow (warm-white LED about 3000K); "None" (W unused) is bluish.
  WLED's "white balance correction" (`cr`) is untested and may not apply to realtime data.

---

## 4. Ideas for better capture, most promising first

### Next steps (as of 2026-11-16)

Full-frame capture (section 2.6) and the HDR colour decode (`52a7b6a`) work. Open items, most useful first:

1. **Strip colour: tuned by eye 2026-11-16** (v6-s90c.5, section 3.1). Left: re-check HDR content with
   the new strip stage, and tune `gamma`/`whiteGain` for overall brightness on real video.
2. **SDR sources: done** (v6-s90c.4, section 2.5). The app follows the TV's AVOC HDR type and black level;
   Jellyfin SDR orange (#ff8000) now decodes to #fe7e01. Still unchecked: HLG content (decoded on the SDR
   path, a guess). An SDR HDMI source (PC with HDR off) checked 2026-11-16: AVOC type 0, black level 2
   (full), #804000 decoded as #864200.
3. **DRM-protected content** (Netflix etc.): confirm the stubbed secure path fails cleanly and the app
   falls back to the sampler (`rc=-4` streak), and hands back to the plane afterwards.
4. **Render-loop stop** (two unexplained stops on 2026-11-15, sampler era): watch whether it recurs on the plane.
5. **Docs:** README and `docs/` still describe the S90C as sampler-only.
6. Performance: ~17-18 fps, capture 4-100 ms (mean ~33 ms). Try a smaller request size (`cw`/`ch` tokens)
   if latency matters more than detail.

*(Ideas 1 and 2 below are superseded by section 2.6.)*

1. **Hardware-encoder path (`libcapi-rm-video-capture`, `/dev/video30`).** The only full-frame candidate
   that doesn't go through `libvideo-capture`, and its device nodes open for the app. Steps: V4L2
   `VIDIOC_QUERYCAP` / `ENUM_FMT` on `/dev/video10–63` to see whether any node offers raw NV12/YUV output
   of the screen; disassemble `libcapi-rm-video-capture` for the `open_sdp_hen` → `subscribe_stream` call
   order. If it only produces an encoded stream (H.264/HEVC), a tiny resolution (e.g. 64×36) at low
   bitrate could still be decoded in-app. The TV may also block DRM content here
   (`drm_set_drm_to_encode`). Risk: this may be the screen-mirroring path and need a Samsung privilege.
2. **Pull `/prd/usr/lib/libvideo-capture-impl-sec.so.0.1.0`** (readable) and check what it does with
   `libtzcapturec`. If the plane is copied by a normal driver ioctl and TrustZone is only used for
   DRM/protection checks, the ioctl could be called directly.
3. **Faster Hue Sync rate:** finish the freshness test (`pfresh=2` during a high-contrast scene) and lower
   `ppiSettleMs` if 17 ms or less stays fresh (S84F: ≈ +15%). Check whether `libkeystone-ppi` /
   `libppi_wrapper` expose more than 2 slots, or a bigger block for real area averages.
4. **Smarter spot placement:** spend more spots where the picture changes (motion-weighted), or alternate
   coarse full-ring passes with dense passes. Interpolation already fills the zones in between.
5. **Source-aware calibration:** detect the input (HDMI or app) and HDR state through a Tizen API
   (TV window/source info, `libvconf` keys, the local `127.0.0.1:8001` API), then switch calibrations.
   Fallback heuristic: the brightness ceiling of recent readings (HDMI-HDR white ≈ 450, SDR ≈ 900+).
6. **Calibrate with the TV's own picture mode in mind:** the Jellyfin white reads warm (B ≈ 0.85 R) while
   PC HDMI reads neutral, so picture mode or colour temperature probably enters the measurement. Recalibrate
   after changing picture modes.

Root is the only known route past `libtzcapturec` and is out of scope.

---

## 5. How to work on this again

### Build, sign, install

```bash
cd TizenAmbilight   # this repository
dotnet msbuild TizenAmbilight/TizenAmbilight.csproj -restore -t:Rebuild -p:Configuration=Release
# Apps2Samsung CLI v3.0.0-beta (linux-x64 tarball from its GitHub releases), kept in ~/.local/opt/a2scli.
# It reuses the desktop app's partner certificate:
apps2samsung-cli install TizenAmbilight/bin/Release/tizen90/dev.ritwickverma.TizenAmbilight-1.0.0.tpk \
  --tv <tv-ip> --partner --no-launch
apps2samsung-cli launch dev.ritwickverma.TizenAmbilight --tv <tv-ip>   # or cold-boot the TV
```

`config.json` is gitignored. It is bundled into the package at build time, so edit it and rebuild.

### Diagnostics workflow

- Add `"probeEndpoint": "http://<pc-ip>:8791"` and `"controlUrl": "http://<pc-ip>:8792/control"`
  to `config.json`, and open ufw for 8791–8792 from the LAN.
- `calibration/diag-receiver.py <outdir>`: accepts telemetry (`latest.json`, `history.log`) and any file
  upload. Upstream's `tools/stats-receiver.py` only accepts two file names.
- `tools/control-server.py --file <f>`: write comma-separated tokens to `<f>` (e.g. `run,backend=2,pz=12`).
  Useful tokens: `backend=0|2`, `pz`, `psleep`, `pfresh`, `ppigrid=1`, `alpha`, `sat`, `gamma`, `black`,
  `ag`, `pcal`, `pause` / `run`.
- `calibration/Diag.cs.keep`: the device-diagnostics module (library scan with `dlerror`, SMACK xattrs,
  `/dev` access, `/proc/self/status` groups, privilege/policy file upload, `ve_*` state monitor). To use it,
  copy it to `TizenAmbilight/src/Diag.cs` and call `Diag.Start(cfg.Endpoint);` in `Program.cs` before
  "resolve the capture library".
- `calibration/rec.py` + `timeline.py`: log and print the raw `raw10_sample` per telemetry report.

### Recalibrating colours

1. `calibration/mkvid.sh` (SDR) and `calibration/mkhdr.py` (HDR10, exact PQ values) build 18-patch test
   videos, 8 s per patch. Copy them to the Jellyfin library and play them on the TV.
2. Read the per-patch averages from the telemetry history (`timeline.py`), update the dicts in
   `fitj.py`, refit, and paste the 21 numbers into `ppiCal`.
3. For the PC desktop, show patches with
   `mpv --fs --fs-screen-name=HDMI-A-1 "av://lavfi:color=c=<colour>:s=1920x1080"`.

### Gotchas

- A CLI `launch` shows an "Error, please wait and try again" popup and prints `launch failed[404]`
  (a headless service was "launched" like an app). Both are harmless: the service starts anyway (WLED goes
  live after about 10 s), and pressing OK on the popup or ignoring it makes no difference (checked 2026-11-15).
- The TV is **32-bit ARM**: P/Invoke `ssize_t`/`size_t` as `IntPtr`, not `long` (a `getxattr` binding
  with `long` crashed).
- Send `pause` over the control channel before installing over a running copy (upstream's scaler-wedge
  warning). In my setup the control file is `config/www/ambilight-control.txt` in Home Assistant, served
  by a plain `python -m http.server` container (write it with `docker exec homeassistant sh -c "printf pause > /config/www/..."`).
  Live tuning tokens go in the same file (`run,gamma=0.6`), but HA's TV Ambilight switch reads as off
  unless the file is exactly `run`, so put it back afterwards and check WLED `lor` is 0.
- WLED 16 has no `/json/live` over HTTP (501); use the WebSocket or look at the strip.
- Test patches shown from the PC can have black bars at the sides, so some spots read 0. Average only
  non-zero spots, or use the Jellyfin videos.
- The PC's shell is zsh: `for c in $LIST` does not word-split; run such scripts with bash.
