"""Simulated classroom-monitor CSVs, one file per weekday, in the server's format.

Follows the CR_Monitor code (2 s readings, the server's range rules and alert logic)
and the real 2026-12-01..04 files (value scales, relative-dB sound, BH1750 lux steps,
reboots, server-clock rows after a boot). The monitor records all day and night, so
each file is a full local day; seq keeps counting across midnight and weekends.

Daily schedule (client brief):
  17:00-06:45  room empty, lights and AC off: 0 lx (curtains closed), quiet, humid
  06:45        lights and AC on: lux steps to ~100, temperature and humidity fall
  06:55-08:00  students arrive, values rise gradually
  08:00-10:30  class (25 students + teacher talking)
  10:30-10:45  break, room empties
  10:45-13:00  class
  13:00-13:30  lunch, room empty
  13:30-16:00  class
  16:00-17:00  room empty, lights and AC still on
Node id is "sim001" so it can't pass as real data.

    python ClassroomCSV/gen_sim_csv.py          # writes ClassroomCSV/simulated/*.csv
"""
import math, random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SEED, ROOM, NODE = 2026, "room-101", "sim001"
FIRST, LAST = date(2026, 12, 7), date(2026, 12, 31)
OUT = Path(__file__).parent / "simulated"
HEADER = "time_utc,time_local,room,node,temp_c,hum_pct,lux,sound_avg_db,sound_peak_db,sound_clipped,alerts,rssi,seq,ts_source,rejected"
RANGE = {"temp_c": (-10, 60), "hum_pct": (0, 100), "lux": (0, 70000),          # same as flows.json
         "sound_avg_db": (20, 130), "sound_peak_db": (20, 130), "rssi": (-120, 0)}
LOCAL = timezone(timedelta(hours=8))
LUX_ON = 100   # lights on, curtains closed; readings stay within +-10 of this

# (start, end, occupancy) in local hours; anything not listed is an empty room
SCHEDULE = [(8.0, 10.5, 1.0), (10.5, 10.75, 0.02), (10.75, 13.0, 1.0), (13.0, 13.5, 0.0), (13.5, 16.0, 1.0)]
ARRIVE = (6.9, 8.0)   # students trickle in over this window
# class activity: (relative dB, weight) for teacher talking, discussion, seatwork, loud moment.
# Same relative scale as the real files (MIC_CAL_DB = -77), not a calibrated SPL.
CLASS_SOUND = ((27, 0.45), (33, 0.25), (21, 0.22), (39, 0.08))


def occupancy_target(h):
    if ARRIVE[0] <= h < ARRIVE[1]:
        return (h - ARRIVE[0]) / (ARRIVE[1] - ARRIVE[0])
    return next((occ for a, b, occ in SCHEDULE if a <= h < b), 0.0)


def ou(x, dt, tau, sigma, r):
    """Exact Ornstein-Uhlenbeck step: valid for any dt, so reboot gaps need no special case."""
    a = math.exp(-dt / tau)
    return x * a + sigma * math.sqrt(1 - a * a) * r.gauss(0, 1)


def lag(x, target, dt, tau):
    return x + (target - x) * (1 - math.exp(-dt / tau))


def num(x, d):
    s = f"{x:.{d}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def day_start(day):
    return datetime(day.year, day.month, day.day, tzinfo=LOCAL).timestamp()


def simulate_day(day, r, carry):
    """One local day of readings. `carry` holds what survives midnight: clock, seq, room temp/humidity."""
    t0 = day_start(day)
    t_end = t0 + 86400
    on = t0 + 3600 * (6.75 + r.uniform(-0.05, 0.05))     # lights + AC on
    off = t0 + 3600 * (17.0 + r.uniform(-0.02, 0.08))    # lights + AC off

    # day character
    t_ac, t_people = r.uniform(21.8, 22.8), r.uniform(2.5, 4.0)
    t_night = t_ac + r.uniform(1.5, 2.5)                  # AC off, empty: above AC level, below class time
    h_night, h_ac, h_people = r.uniform(64, 70), r.uniform(50, 55), r.uniform(3, 6)
    rssi_med, noisy, jitter = r.uniform(-63, -56), r.uniform(-3, 3), r.uniform(0, 0.05)

    # reboots: (time, gap_s, first_k_lost)
    events = []
    for _ in range(r.choice([0, 1, 1, 2, 2, 3, 5])):
        kind = r.random()
        gap = r.uniform(5, 40) if kind < 0.6 else r.uniform(900, 1500) if kind < 0.93 else r.uniform(3600, 6600)
        events.append((r.uniform(t0 + 600, t_end - 600), gap, r.randint(5, 15) if r.random() < 0.25 else 0))
    events.sort()

    def unsynced():
        return r.randint(5, 40) if r.random() < 0.5 else 0

    t, seq, temp, hum = carry["t"], carry["seq"], carry["temp"], carry["hum"]
    occ, t_noise, h_noise, l_noise, s_noise = 0.0, 0.0, 0.0, 0.0, 0.0
    state, state_until, server_rows, last = 0, t, 0, t
    rows = []
    while t < t_end:
        if events and t >= events[0][0]:
            _, gap, lost = events.pop(0)
            t += gap
            events = [e for e in events if e[0] > t]   # a reboot can't start while the board is already down
            seq, server_rows = 1 + lost, unsynced()
            if t >= t_end:
                break
        dt, last = t - last, t
        h = (t - t0) / 3600
        ac = on <= t < off
        occ = lag(occ, occupancy_target(h), dt, 180)     # people come and go over a few minutes

        # temperature: AC pulls it to t_ac, people add heat; AC off drifts to t_night
        temp = lag(temp, t_ac + t_people * occ if ac else t_night, dt, 2400 if ac else 7200)
        t_noise = ou(t_noise, dt, 600, 0.2, r)
        temp_c = temp + t_noise + r.gauss(0, 0.015)

        # humidity: AC dries the air, people add moisture, AC off lets it climb
        hum = lag(hum, h_ac + h_people * occ if ac else h_night, dt, 2400)
        h_noise = ou(h_noise, dt, 1800, 1.2, r)
        hum_pct = min(85, max(40, hum + h_noise + r.gauss(0, 0.05)))

        # light: curtains stay closed, so only the room lights count: a step to ~100 lx, dark when off
        l_noise = ou(l_noise, dt, 180, 4, r)
        lux = min(LUX_ON + 10, max(LUX_ON - 10, LUX_ON + l_noise)) if ac else 0.0
        lux = round(lux * 1.2) / 1.2   # BH1750 counts

        # sound: empty-room floor (AC hum or silence) power-summed with class activity
        if t >= state_until:
            state = r.choices(range(len(CLASS_SOUND)), [w for _, w in CLASS_SOUND])[0]
            state_until = t + r.expovariate(1 / 240)
        s_noise = ou(s_noise, dt, 30, 3, r)
        floor_db = 10.0 if ac else 6.0
        people_db = CLASS_SOUND[state][0] + noisy
        avg = 10 * math.log10(10 ** (floor_db / 10) + occ * 10 ** (people_db / 10))
        avg = max(1.5, avg + s_noise + r.gauss(0, 1.2))
        peak = avg + 6 + r.expovariate(1 / 2.5)

        rssi = round(min(-45, max(-90, rssi_med + r.gauss(0, 2.5) - (15 if r.random() < 0.01 else 0))))
        alerts = ("T" if not 18 <= temp_c <= 30 else "-") + ("L" if not 300 <= lux <= 800 else "-") + ("S" if avg > 70 else "-")

        vals = {"temp_c": num(temp_c, 2), "hum_pct": num(hum_pct, 2), "lux": num(lux, 1),
                "sound_avg_db": num(avg, 1), "sound_peak_db": num(peak, 1), "rssi": str(rssi)}
        rejected = []
        for k, (lo, hi) in RANGE.items():
            if not lo <= float(vals[k]) <= hi:
                rejected.append(f"{k}={vals[k]}")
                vals[k] = ""

        if server_rows > 0:   # NTP not synced yet: server stamps arrival time with ms
            ts, src = t + r.uniform(0.05, 0.6), "server"
            server_rows -= 1
        else:
            ts, src = math.floor(t + r.gauss(0, jitter)), "esp"
        if not t0 <= ts < t_end:   # keep a row stamped just past midnight in the day it was read
            ts = math.floor(t) if src == "esp" else t
        utc = datetime.fromtimestamp(ts, timezone.utc)
        loc = datetime.fromtimestamp(math.floor(ts), LOCAL)
        rows.append(",".join([utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z",
                              loc.strftime("%Y-%m-%d %H:%M:%S"), ROOM, NODE,
                              vals["temp_c"], vals["hum_pct"], vals["lux"], vals["sound_avg_db"],
                              vals["sound_peak_db"], "0", alerts, vals["rssi"], str(seq), src, " ".join(rejected)]))
        seq += 2 if r.random() < 0.0002 else 1   # rare lost packet
        t += 2.0
    carry.update(t=t, seq=seq, temp=temp, hum=hum)
    return rows


def check(path, day):
    lines = path.read_text().splitlines()
    assert lines[0] == HEADER
    prev_seq = 0
    for line in lines[1:]:
        c = line.split(",")
        assert len(c) == 15, line
        assert c[1].startswith(day.isoformat()), line                   # every row in its own day's file
        for i, k in ((7, "sound_avg_db"), (8, "sound_peak_db")):
            assert (c[i] == "") == (f"{k}=" in c[14]), line          # rejected <=> blank
            assert c[i] == "" or float(c[i]) >= 20, line
        assert c[10][1] == ("L" if not 300 <= float(c[6]) <= 800 else "-"), line
        assert float(c[6]) == 0 or LUX_ON - 10 <= float(c[6]) <= LUX_ON + 10, line
        assert int(c[12]) != prev_seq, line
        prev_seq = int(c[12])
    return len(lines) - 1


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    r0 = random.Random(SEED)
    carry = {"t": day_start(FIRST) + r0.uniform(0, 2), "seq": r0.randint(20000, 200000),   # board already running
             "temp": r0.uniform(23.5, 24.5), "hum": r0.uniform(64, 70)}
    d = FIRST
    while d <= LAST:
        if d.weekday() < 5:
            p = OUT / f"{d.isoformat()}.csv"
            rows = simulate_day(d, random.Random(SEED * 10000 + d.toordinal()), carry)
            p.write_text(HEADER + "\n" + "\n".join(rows) + "\n", newline="\n")
            print(p.name, d.strftime("%a"), check(p, d), "rows")
        else:   # weekend: the monitor still records, but only weekdays are exported here
            carry["t"] += 86400
            carry["seq"] += 43200
        d += timedelta(days=1)
