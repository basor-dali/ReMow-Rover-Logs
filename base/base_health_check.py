"""
Static-base ZED-F9P health check. READ-ONLY.

Sends only UBX poll requests and CFG-VALGET (config read). It never sends
CFG-VALSET, never saves, never resets: the receiver's configuration is not
changed by anything here.

    python base_health_check.py                 # auto-detect the u-blox port
    python base_health_check.py --port COM7 --seconds 180

What it reports:
  1. identity (firmware), uptime
  2. time mode (disabled / survey-in / fixed) and the base position
  3. which ports output what, and the RTCM message set per port
  4. TX-buffer health over the watch window: per-port usage, peak, pending,
     the mem / alloc error flags ("txbuf alloc"), and bytes/s against the
     port's baud rate
  5. antenna / RF state and signal strength
  6. any warning text the receiver emits (GNTXT / INF)
"""
import argparse
import statistics
import sys
import time

import serial
from serial.tools import list_ports
from pyubx2 import UBXMessage, UBXReader, POLL
from pyubx2.ubxtypes_configdb import UBX_CONFIG_DATABASE

UBLOX_VID = 0x1546
PORT_NAMES = {0x0000: "I2C", 0x0100: "UART1", 0x0201: "UART2",
              0x0300: "USB", 0x0400: "SPI"}
TXBUF_ORDER = ("I2C", "UART1", "UART2", "USB", "SPI", "reserved")
TMODE = {0: "DISABLED", 1: "SURVEY-IN", 2: "FIXED"}
FIX = {0: "no fix", 1: "dead reckoning", 2: "2D", 3: "3D", 4: "GNSS+DR",
       5: "TIME only (normal for a base in survey-in/fixed mode)"}
ANT_STATUS = {0: "INIT", 1: "DONTKNOW", 2: "OK", 3: "SHORT", 4: "OPEN"}
ANT_POWER = {0: "OFF", 1: "ON", 2: "DONTKNOW"}
JAM = {0: "unknown/off", 1: "ok", 2: "WARNING", 3: "CRITICAL"}
GNSS = {0: "GPS", 1: "SBAS", 2: "GAL", 3: "BDS", 5: "QZSS", 6: "GLO"}
RTCM_TYPES = ("1005", "1074", "1077", "1084", "1087", "1094", "1097",
              "1124", "1127", "1230", "4072_0", "4072_1")
OUT_PORTS = ("UART1", "UART2", "USB", "I2C", "SPI")

lines = []


def say(text=""):
    print(text)
    lines.append(text)


def txt(value):
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("ascii", "replace")
    return str(value).replace("\x00", "").strip()


class Link:
    """Poll/response over one serial port; everything unsolicited is kept."""

    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=0.25)
        self.ubr = UBXReader(self.ser, protfilter=7, quitonerror=0)
        self.seen = {}          # identity -> count of unsolicited messages
        self.texts = []         # (seconds since start, text)
        self.handlers = []      # called with every message not claimed by ask()
        self.t0 = time.monotonic()

    def send(self, cls, ident):
        """Send a poll and do not wait: the reply reaches the handlers."""
        self.ser.write(UBXMessage(cls, ident, POLL).serialize())

    def _note(self, parsed):
        ident = getattr(parsed, "identity", "?")
        self.seen[ident] = self.seen.get(ident, 0) + 1
        for handler in self.handlers:
            handler(parsed)
        if ident.endswith("TXT") or ident.startswith("INF-"):
            body = txt(getattr(parsed, "text", None)
                       or getattr(parsed, "message", "") or parsed)
            self.texts.append((time.monotonic() - self.t0, ident, body))

    def read_one(self):
        try:
            _raw, parsed = self.ubr.read()
        except Exception:
            return None
        return parsed

    def ask(self, msg, want, timeout=1.5):
        """Send a poll; return the reply, 'NAK', or None on timeout."""
        self.ser.write(msg.serialize())
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            parsed = self.read_one()
            if parsed is None:
                continue
            ident = getattr(parsed, "identity", "")
            if ident == want:
                return parsed
            if ident == "ACK-NAK":
                return "NAK"
            self._note(parsed)
        return None

    def poll(self, cls, ident, timeout=1.5):
        return self.ask(UBXMessage(cls, ident, POLL), ident, timeout)

    def cfg(self, keys):
        """{key: value} from RAM. Keys the firmware rejects are left out."""
        out = {}
        keys = [k for k in keys if k in UBX_CONFIG_DATABASE]
        for i in range(0, len(keys), 16):
            group = keys[i:i + 16]
            reply = self.ask(UBXMessage.config_poll(0, 0, group), "CFG-VALGET")
            if reply in (None, "NAK"):          # one bad key NAKs the lot
                for key in group:
                    one = self.ask(UBXMessage.config_poll(0, 0, [key]),
                                   "CFG-VALGET")
                    if one not in (None, "NAK") and hasattr(one, key):
                        out[key] = getattr(one, key)
            else:
                for key in group:
                    if hasattr(reply, key):
                        out[key] = getattr(reply, key)
        return out

    def drain(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            parsed = self.read_one()
            if parsed is not None:
                self._note(parsed)


def find_port(requested):
    if requested:
        return requested
    found = [p for p in list_ports.comports() if p.vid == UBLOX_VID]
    if not found:
        say("NO u-blox RECEIVER FOUND on this PC (USB vendor 0x1546).")
        say("Ports present: %s" % ([p.device for p in list_ports.comports()]
                                   or "none"))
        sys.exit(2)
    if len(found) > 1:
        say("More than one u-blox port: %s. Re-run with --port."
            % ", ".join("%s (%s)" % (p.device, p.serial_number) for p in found))
        sys.exit(2)
    return found[0].device


def report_identity(link):
    say("== 1. IDENTITY ==")
    ver = link.poll("MON", "MON-VER")
    if ver in (None, "NAK"):
        say("  MON-VER: no reply. Is this port a u-blox receiver, and is "
            "u-center closed?")
        return False
    say("  software %s, hardware %s" % (txt(ver.swVersion), txt(ver.hwVersion)))
    ext = [txt(getattr(ver, a)) for a in sorted(vars(ver))
           if a.startswith("extension")]
    say("  " + "; ".join(e for e in ext if e))
    status = link.poll("NAV", "NAV-STATUS")
    if status not in (None, "NAK"):
        say("  uptime %.1f min (time to first fix %.1f s)"
            % (status.msss / 60000.0, status.ttff / 1000.0))
    return True


def report_time_mode(link):
    say("\n== 2. TIME MODE AND POSITION ==")
    c = link.cfg([k for k in UBX_CONFIG_DATABASE if k.startswith("CFG_TMODE")]
                 + ["CFG_RATE_MEAS", "CFG_RATE_NAV"])
    mode = c.get("CFG_TMODE_MODE")
    say("  CFG-TMODE-MODE = %s (%s); nav rate %s ms"
        % (mode, TMODE.get(mode, "?"), c.get("CFG_RATE_MEAS")))
    if mode == 2:
        if c.get("CFG_TMODE_POS_TYPE") == 1:
            lat = c["CFG_TMODE_LAT"] * 1e-7 + c.get("CFG_TMODE_LAT_HP", 0) * 1e-9
            lon = c["CFG_TMODE_LON"] * 1e-7 + c.get("CFG_TMODE_LON_HP", 0) * 1e-9
            h = c["CFG_TMODE_HEIGHT"] / 100.0 + c.get("CFG_TMODE_HEIGHT_HP", 0) / 1e4
            say("  fixed LLH: %.9f, %.9f, height %.4f m" % (lat, lon, h))
        else:
            xyz = [c.get("CFG_TMODE_ECEF_" + a, 0) / 100.0
                   + c.get("CFG_TMODE_ECEF_%s_HP" % a, 0) / 1e4 for a in "XYZ"]
            say("  fixed ECEF: %.4f, %.4f, %.4f m" % tuple(xyz))
            try:
                from pyproj import Transformer
                lon, lat, h = Transformer.from_crs(
                    4978, 4979, always_xy=True).transform(*xyz)
                say("    = %.9f, %.9f, ellipsoid height %.3f m" % (lat, lon, h))
            except Exception:
                pass
        say("  fixed position accuracy setting: %.4f m"
            % (c.get("CFG_TMODE_FIXED_POS_ACC", 0) / 1e4))
    elif mode == 1:
        say("  survey-in limits: min %s s, accuracy %.3f m"
            % (c.get("CFG_TMODE_SVIN_MIN_DUR"),
               c.get("CFG_TMODE_SVIN_ACC_LIMIT", 0) / 1e4))
    svin = link.poll("NAV", "NAV-SVIN")
    if svin not in (None, "NAK"):
        say("  NAV-SVIN: active=%s valid=%s duration=%s s, mean accuracy "
            "%.3f m, %s observations"
            % (svin.active, svin.valid, svin.dur, svin.meanAcc / 1e4, svin.obs))
    pvt = link.poll("NAV", "NAV-PVT")
    if pvt not in (None, "NAK"):
        say("  NAV-PVT: fix %s (%s), gnssFixOK=%s, %s satellites, "
            "hAcc %.3f m" % (pvt.fixType, FIX.get(pvt.fixType, "?"),
                             pvt.gnssFixOk, pvt.numSV, pvt.hAcc / 1000.0))
        say("           %.8f, %.8f, hMSL %.2f m"
            % (pvt.lat, pvt.lon, pvt.hMSL / 1000.0))
    return mode


def report_outputs(link):
    say("\n== 3. PORT OUTPUTS ==")
    keys = ["CFG_UART1_BAUDRATE", "CFG_UART2_BAUDRATE",
            "CFG_UART1_ENABLED", "CFG_UART2_ENABLED"]
    for port in OUT_PORTS:
        keys += ["CFG_%sOUTPROT_%s" % (port, p)
                 for p in ("UBX", "NMEA", "RTCM3X")]
    for port in OUT_PORTS:
        keys += ["CFG_MSGOUT_RTCM_3X_TYPE%s_%s" % (t, port) for t in RTCM_TYPES]
    c = link.cfg(keys)
    bauds = {"UART1": c.get("CFG_UART1_BAUDRATE"),
             "UART2": c.get("CFG_UART2_BAUDRATE")}
    rtcm_ports = []
    for port in OUT_PORTS:
        prots = [p for p in ("UBX", "NMEA", "RTCM3X")
                 if c.get("CFG_%sOUTPROT_%s" % (port, p))]
        rtcm = ["%s@%s" % (t, c["CFG_MSGOUT_RTCM_3X_TYPE%s_%s" % (t, port)])
                for t in RTCM_TYPES
                if c.get("CFG_MSGOUT_RTCM_3X_TYPE%s_%s" % (t, port))]
        extra = ""
        if port in bauds:
            extra = ", %s baud, enabled=%s" % (
                bauds[port], c.get("CFG_%s_ENABLED" % port))
        say("  %-5s out: %-18s%s" % (port, "+".join(prots) or "nothing", extra))
        if rtcm:
            say("        RTCM (type@rate): " + "  ".join(rtcm))
            if "RTCM3X" in prots:
                rtcm_ports.append(port)
    return bauds, rtcm_ports


def watch(link, seconds):
    """Poll the TX buffers once a second. Replies are taken whenever they
    arrive (this receiver answers MON polls up to ~1.5 s late), so every
    reply is a sample. -> per-port stats, flag counts, last RF and signals."""
    say("")
    say("== 4. TX BUFFERS, watched for %d s ==" % seconds)
    stats = {}
    flags = {"comms": 0, "txbuf": 0, "mem": 0, "alloc": 0, "limit": 0,
             "t_usage": 0, "t_peak": 0, "alloc_times": []}
    state = {"rf": None, "sig": None}
    start = time.monotonic()

    def port_stats(name):
        return stats.setdefault(name, dict(
            usage=0, peak=0, pending=0, first=None, last=None,
            overrun0=None, overrun=0, skipped0=None, skipped=0))

    def on_message(parsed):
        ident = getattr(parsed, "identity", "")
        now = time.monotonic()
        if ident == "MON-COMMS":
            flags["comms"] += 1
            flags["mem"] += int(bool(parsed.mem))
            if parsed.alloc:
                flags["alloc"] += 1
                flags["alloc_times"].append(round(now - start, 1))
            for i in range(1, parsed.nPorts + 1):
                s = "_%02d" % i
                pid = getattr(parsed, "portId" + s)
                st = port_stats(PORT_NAMES.get(pid, hex(pid)))
                st["usage"] = max(st["usage"], getattr(parsed, "txUsage" + s))
                st["peak"] = max(st["peak"], getattr(parsed, "txPeakUsage" + s))
                st["pending"] = max(st["pending"], getattr(parsed, "txPending" + s))
                sample = (now, getattr(parsed, "txBytes" + s))
                st["first"] = st["first"] or sample
                st["last"] = sample
                overrun = getattr(parsed, "overrunErrs" + s)
                skipped = getattr(parsed, "skipped" + s)
                if st["overrun0"] is None:
                    st["overrun0"], st["skipped0"] = overrun, skipped
                st["overrun"], st["skipped"] = overrun, skipped
        elif ident == "MON-TXBUF":
            flags["txbuf"] += 1
            flags["mem"] += int(bool(getattr(parsed, "lem", 0)))
            if parsed.alloc:
                flags["alloc"] += 1
                flags["alloc_times"].append(round(now - start, 1))
            flags["limit"] |= int(parsed.limit)
            flags["t_usage"] = max(flags["t_usage"], parsed.tUsage)
            flags["t_peak"] = max(flags["t_peak"], parsed.tPeakUsage)
            for i, name in enumerate(TXBUF_ORDER[:5], start=1):
                s = "_%02d" % i
                st = port_stats(name)
                st["usage"] = max(st["usage"], getattr(parsed, "usage" + s))
                st["peak"] = max(st["peak"], getattr(parsed, "peakUsage" + s))
                st["pending"] = max(st["pending"], getattr(parsed, "pending" + s))
        elif ident == "MON-RF":
            state["rf"] = parsed
        elif ident == "NAV-SIG":
            state["sig"] = parsed

    link.handlers.append(on_message)
    tick = 0
    while time.monotonic() - start < seconds:
        link.send("MON", "MON-COMMS")
        link.send("MON", "MON-TXBUF")
        if tick % 10 == 0:
            link.send("MON", "MON-RF")
        if tick % 30 == 2:
            link.send("NAV", "NAV-SIG")
        tick += 1
        link.drain(1.0)
    link.drain(2.0)                      # late replies to the last polls
    link.handlers.remove(on_message)
    flags["sent"] = tick
    return stats, flags, state["rf"], state["sig"]


def report_buffers(stats, flags, bauds, rtcm_ports):
    if not (flags["comms"] or flags["txbuf"]):
        say("  NO REPLY to MON-COMMS or MON-TXBUF: buffer state unknown.")
        return None
    say("  %d polls sent; %d MON-COMMS and %d MON-TXBUF replies"
        % (flags["sent"], flags["comms"], flags["txbuf"]))
    say("  %-6s %9s %9s %9s %10s %9s  %s"
        % ("port", "max use%", "peak%", "max pend", "bytes/s", "of baud", "rx overrun/skipped (new)"))
    worst = 0
    for name in ("UART1", "UART2", "USB", "I2C", "SPI"):
        st = stats.get(name)
        if not st:
            continue
        rate = None
        if st["first"] and st["last"] and st["last"][0] > st["first"][0]:
            rate = ((st["last"][1] - st["first"][1]) % 2 ** 32) / (
                st["last"][0] - st["first"][0])
        share = ""
        if rate is not None and bauds.get(name):
            share = "%.0f%%" % (100.0 * rate / (bauds[name] / 10.0))
        new = ""
        if st["overrun0"] is not None:
            new = "%d / %d" % (st["overrun"] - st["overrun0"],
                               st["skipped"] - st["skipped0"])
        say("  %-6s %9d %9d %9d %10s %9s  %s"
            % (name, st["usage"], st["peak"], st["pending"],
               "-" if rate is None else "%.0f" % rate, share, new))
        if name != "USB":
            worst = max(worst, st["usage"], st["peak"])
    replies = flags["comms"] + flags["txbuf"]
    say("  error flags: alloc set in %d of %d replies, mem in %d; per-port "
        "'limit reached' bits 0x%02X" % (flags["alloc"], replies, flags["mem"],
                                          flags["limit"]))
    if flags["alloc_times"]:
        say("  alloc seen at +s: %s" % flags["alloc_times"][:40])
    say("  all ports together (MON-TXBUF): max use %d%% in this window, peak "
        "%d%% since the receiver started" % (flags["t_usage"], flags["t_peak"]))
    say("  ('peak%' is since the receiver started; 'max use%' is this window."
        " USB carries this script's own polls.)")
    if rtcm_ports:
        say("  RTCM leaves on: %s" % ", ".join(rtcm_ports))
    return dict(alloc=flags["alloc"], mem=flags["mem"], worst=worst,
                t_peak=flags["t_peak"], limit=flags["limit"])


def report_rf(rf, sig):
    say("\n== 5. ANTENNA AND SIGNALS ==")
    if rf is None:
        say("  MON-RF: no reply")
    else:
        for i in range(1, rf.nBlocks + 1):
            s = "_%02d" % i
            say("  RF block %d: antenna %s, power %s, jamming %s (indicator "
                "%d/255), AGC %d/8191, noise %d"
                % (getattr(rf, "blockId" + s),
                   ANT_STATUS.get(getattr(rf, "antStatus" + s), "?"),
                   ANT_POWER.get(getattr(rf, "antPower" + s), "?"),
                   JAM.get(getattr(rf, "jammingState" + s), "?"),
                   getattr(rf, "jamInd" + s), getattr(rf, "agcCnt" + s),
                   getattr(rf, "noisePerMS" + s)))
    if sig is None:
        say("  NAV-SIG: no reply")
        return
    by_gnss, cnos, svs = {}, [], set()
    for i in range(1, sig.numSigs + 1):
        s = "_%02d" % i
        cno = getattr(sig, "cno" + s)
        if cno <= 0:
            continue
        gnss = GNSS.get(getattr(sig, "gnssId" + s), "?")
        by_gnss[gnss] = by_gnss.get(gnss, 0) + 1
        cnos.append(cno)
        svs.add((gnss, getattr(sig, "svId" + s)))
    if cnos:
        say("  %d signals from %d satellites; C/N0 median %d, min %d, max %d "
            "dBHz; %d at 40 or above"
            % (len(cnos), len(svs), statistics.median(cnos), min(cnos),
               max(cnos), sum(1 for c in cnos if c >= 40)))
        say("  by constellation: " + ", ".join(
            "%s %d" % kv for kv in sorted(by_gnss.items())))
    else:
        say("  no signals tracked")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port")
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--out")
    args = ap.parse_args()

    port = find_port(args.port)
    say("Base health check on %s, %s (read-only)"
        % (port, time.strftime("%Y-%m-%d %H:%M:%S")))
    try:
        link = Link(port)
    except serial.SerialException as exc:
        say("CANNOT OPEN %s: %s" % (port, exc))
        say("Close u-center (or anything else using the port) and retry.")
        sys.exit(2)
    try:
        if not report_identity(link):
            sys.exit(2)
        mode = report_time_mode(link)
        bauds, rtcm_ports = report_outputs(link)
        stats, flags, rf, sig = watch(link, args.seconds)
        buf = report_buffers(stats, flags, bauds, rtcm_ports)
        report_rf(rf, sig)
        say("\n== 6. RECEIVER TEXT MESSAGES ==")
        if link.texts:
            for t, ident, body in link.texts:
                say("  +%6.1fs %s: %s" % (t, ident, body))
        else:
            say("  none during the window")
        say("\n== unsolicited messages seen on this port ==")
        polled = ("MON-COMMS", "MON-TXBUF", "MON-RF", "NAV-SIG", "ACK-ACK")
        say("  " + (", ".join("%s x%d" % kv for kv in sorted(link.seen.items())
                              if kv[0] not in polled) or "none"))
        say("  (ACK-ACK x%d: the receiver's acknowledgements of this script's "
            "config READS)" % link.seen.get("ACK-ACK", 0))
        say("\n== SUMMARY ==")
        if buf is None:
            say("  TX buffers: UNKNOWN (no reply)")
        elif buf["alloc"] or buf["mem"]:
            say("  TX buffers: OVERFLOW SEEN (alloc %d, mem %d polls)"
                % (buf["alloc"], buf["mem"]))
        else:
            say("  TX buffers: no alloc/mem flag in the window; worst "
                "non-USB port usage %d%%; all-port peak since start %d%%"
                % (buf["worst"], buf["t_peak"]))
        txbuf_text = [b for _t, _i, b in link.texts if "txbuf" in b.lower()]
        say("  'txbuf' warnings in receiver text: %d" % len(txbuf_text))
        say("  time mode: %s" % TMODE.get(mode, mode))
    finally:
        link.ser.close()
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
