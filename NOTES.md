# TapeDeck development notes

Read this before changing the USB code or the job format.

## The PT-D600 on USB

- 04F9:2074, printer class (7/1/2), bulk OUT 0x02 and IN 0x81, 64-byte packets.
  IEEE 1284 ID: `MFG:Brother;CMD:PT-CBP;MDL:PT-D600;CLS:PRINTER;CID:Brother LabelPrinter TypeA2;`
- Standard Brother P-touch raster protocol: 100 x NUL, `ESC @`, `ESC i a 01`,
  `ESC i z` per page, `ESC i M` (bit 6 auto cut), `ESC i K` (bit 3 = no chain
  printing), `ESC i d` margin dots, `M 02` (PackBits), `G nn nn data` / `Z`
  raster lines, `0x0C` between pages, `0x1A` after the last.
- 128 pins, 180 dpi. Printable pins per tape: 3.5 mm 24 (offset 52), 6 mm 32
  (48), 9 mm 50 (39), 12 mm 70 (29), 18 mm 112 (8), 24 mm 128 (0).
- Status block (`ESC i S`, 32 bytes) model byte 0x6A. **The D600 does not detect
  tape colour**: a black-on-white cassette (media 0x03) and a black-on-yellow
  laminated TZe (media 0x01) both reported tape 0x01 / ink 0x08. The media byte
  did change, so width + media is the cassette signature. User-chosen colours
  live in NVS namespace `tapecol`, blob `recent`: up to 8 `TapeChoice`
  {width, media, tape, ink}, most recently confirmed first. The newest entry
  matching the loaded width + media is the assumed colour. (v1 of this kept one
  `cWWMM` key per type; those are adopted into the list on first use.)
  Cover open (err2 bit 4) then closed, or a signature change, marks the colours
  unconfirmed until the user picks (or re-saves) them.
- Orientation: MSB of byte 0 of a raster line is the top of the label as read;
  no mirroring.
- During a job the printer sends a status block per phase change and one
  "printing completed" (type 0x01) per page. A label takes ~7 s.
- It flow-controls with NAKs while it prints, so a 512-byte write can block for
  a whole page time (the code allows 30 s).
- The margin (`ESC i d`, 2 mm minimum) is blank tape the printer adds to
  every label, once per label: a 34 mm printed area came out about 36 mm
  with the 2 mm margin (2026-11-29). So a fixed `length_mm` (editor and JSON
  jobs) is the cut piece: the printed area is the length minus the margin.
  Not yet measured: whether that feed sits at one end or is split.
- ~20 mm leader is cut off at the start of every job (cutter-to-head
  distance). No trailing pad: an early 79-dot label seemed to get ~8 mm of
  extra tape, but later short labels came out cut right at their end.

## The MAX3421E driver bug (fixed in lib/)

M5's TinyUSB fork (`hcd_max3421.c`) saved the bulk data toggle only at the end of
a transfer. When the printer NAKs part-way through a multi-packet transfer, the
driver resumes on a later frame with `xact_generic(switch_ep = true)`, which
reloads HCTL from the stale toggle. The next packet then goes out with the
wrong DATA0/1. The printer ACKs it as a retransmission and silently drops it,
64 bytes vanish, and the raster stream misaligns: garbled labels whose position
moves when the data shifts. Fix: save the toggle from HRSL after every NAKed or
successful packet. The SNDFIFO re-arm on OUT NAK retry (USB Host Shield erratum
workaround) is also in, but it alone did not fix the labels. Both are marked
"TapeDeck patch". Any other project that does bulk OUT through this library
needs the same patch.

## The lost-interrupt hang (fixed in lib/)

Power-cycling the printer left TapeDeck at "no printer". The `app-debug` log
showed enumeration stopping right after the string-descriptor SETUP: the next
MAX3421E interrupt was never serviced. The M5 wrapper's `tuh_max3421_int_api`
masks the INT pin's GPIO interrupt around every register access made outside
the interrupt task (our FRAMEIRQ masking, `device_present()`), and INT is
edge-triggered: an edge in that window is lost, INT stays low with the IRQ
pending, and nothing services it again. Fix (`Adafruit_USBH_Host.cpp`): the
interrupt task waits on the semaphore with a 10 ms timeout and also runs the
handler whenever the INT pin is low. Also patched: `busy_lock` and endpoint
state are reset on every attach/detach (`reset_xfer_state`), which alone did
not fix it. Safety net in `printer.cpp`: a device on the port that hasn't
enumerated for 15 s logs an event and restarts the Core (off in app-debug).
Verified: two printer power cycles in a row re-attached in ~2 s each.

`pio run -e app-debug` builds with TinyUSB logging into a 32 KB RAM ring
buffer readable at `GET /api/usblog` (`DELETE` clears it), so USB problems
can be debugged over Wi-Fi.

## Hardware gotchas

- USB Module DIP switches: this unit is SS = CH1 (G13), INT = CH2 (G34). The
  firmware finds CS by reading the REVISION register and INT by resetting the
  chip (OSCOKIRQ pending), enabling only that IRQ and watching which pin
  follows CPUCTL.IE.
- The LCD on this Core comes up at rotation 0 = 320x240 landscape; forcing
  `setRotation(1)` (as UPS Watcher does) made it 240x320 here. `Display::begin`
  keeps M5Unified's default and only rotates if it reports portrait.
  **Unverified: whether the picture is upside down on the real screen.**
- Frame IRQ masking (from UPS Watcher, against the 1 kHz speaker whine) is
  kept: FRAMEIRQ is enabled only while one of our transfers is in flight.

## Job files (TDJ1)

See `include/jobfile.h`. Column-major so the printer task streams a column at a
time from LittleFS (the Core Basic has no PSRAM; nothing holds a whole label in
RAM). The editor appends `SRC1` + length + its design JSON after the pages so
"Edit" in the history can restore the design; the device ignores trailing data.

## History order, pins and tape fit

`JobStore` keeps pinned jobs first, then newest first, and prunes only
unpinned ones (to `history_max`; up to 20 more can be pinned). The pin is
flag bit 3 in the job file's header, so it survives a reboot; `add()` clears
it on uploads. Unpinning doesn't prune: the job rolls off with the next new
job. The Core's selection follows the job id, not the list index.

`Printer::fit()` compares the job's `tape_mm` (or, when 0, the narrowest tape
its height fits) with the loaded width. `enqueue()` refuses a job made for
wider tape than the one loaded, and `print_job()` checks again because the
tape can change while a job is queued. A job made for narrower tape prints
centred (`encode_job` centres short images); only the reprint paths (web,
API, Core) ask first. `/api/print` uploads don't, because API bitmaps often
leave `tape_mm` at 0 and are meant for the loaded tape.

## The WebServer and raw bodies

Arduino's WebServer never parses the query string of a raw (non-form) POST,
so `/api/print?title=x` loses `title`. Upload options are headers
(`X-Print`, `X-Title`, `X-Copies`, `X-Tape-MM`, `X-Source`) and `/api/save`
stores without printing. ArduinoJson 7 stores `const char*` by pointer:
copy `char[]` fields into `String` when one buffer is reused in a loop
(`/api/jobs` showed one title for every job until that fix).

## Testing without tape or a network

- `x 1` in the probe env, or `tools/devcon.py PORT --boot --job ID out.png`
  in the app, decodes job data to a picture.
- `tools/decode_job.py` decodes a raw raster stream (probe dry run).
- `tools/devcon.py PORT --boot --shot out.png` dumps the Core's screen.
- `httptest` on the console runs a task that calls the device's own web
  server over loopback (all API paths, success and error cases).
- `tools/mock_server.py` serves `web/` with a fake API for working on the
  editor in a browser; it writes uploaded jobs to a directory.

## Status (2026-11-18)

Working on hardware: enumeration, status/tape colours, printing from the
history (device-rendered and browser-made jobs), multi-label batches with
cuts, the Core screen and buttons, captive-portal AP + setup page served, the
HTTP API (via the loopback self-test).

2026-11-18 evening: on the user's Wi-Fi as tapedeck.local; web printing confirmed
by the user, OTA updates work (`curl -F fw=@... http://IP/update`), screen
orientation right, no trailing pad after all.

Not yet verified:
- Chain printing ("Hold last label") on the D600.
- D600 auto power-off while idle (the 4 s status poll may keep it awake).
  If it does power off, it now reconnects when switched back on.
