#!/usr/bin/env python3
"""Temperature-controlled USB fans on node01 (utilities/node01-fans.yml).

Runs every 30 seconds as root (Prometheus scrapes temperatures every 30s). The two Noctua fans are plugged into node01's USB ports, and nothing
else is: a Pi 5 can only switch all four USB ports together (uhubctl), so this is safe only while
the ports hold nothing but fans. Reads every Pi's CPU temperature from Prometheus (node01's own
from sysfs), turns the fans on if any Pi passes its "on" limit and off once every Pi is back under
its "off" limit.

Fail-safe: fans on if Prometheus can't be reached or a Pi has no reading. A reboot also powers
the ports (fans on) until the first run.
Discord: once when a Pi stays hot for 15 min with the fans on, once when Prometheus is unreachable
for 10 min, and once when each clears.

Wear (node exporter textfile metrics, alerts in prometheus.yml):
- homelab_fans_on_seconds_total: total fan run time (FansReplace). After swapping the fans:
  sudo homelab-fans --set-hours 0
- homelab_fans_not_cooling: 1 after two fan runs in a row where the Pis' average temperature
  dropped under 2°C in the first 5 minutes (FansNotCooling: a dead fan or a loose plug). Working
  fans cool the Pis 10+°C in that time, and a run usually ends within 7 minutes.
"""
import fcntl
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request

# nodename -> (on at, off at) in °C. Every Pi (the backup Pi 4 and the Pi 5s) throttles at the
# firmware default of 85.
LIMITS = {
    "dockerpibackup": (72.0, 64.0),
    "node01": (72.0, 64.0),
    "node02": (72.0, 64.0),
    "node03": (72.0, 64.0),
    "node04": (72.0, 64.0),
}
SELF = "node01"
# uhubctl hub locations of a Pi 5's onboard ports (USB2 + USB3 halves). Power goes off only when
# both are off; turning either on powers all four ports.
HUBS = ["2", "4"]
PROM_SVC = ("default", "cluster-monitoring-kube-pr-prometheus")
QUERY = "max by (nodename) (node_thermal_zone_temp{type='cpu-thermal'} * on(instance) group_left(nodename) node_uname_info)"
STATE_FILE = "/var/lib/homelab-fans/state.json"
WEBHOOK_FILE = "/etc/homelab/discord-webhook"
HOT_ALERT_MIN = 15
PROM_ALERT_MIN = 10
# Read by node01's node exporter (--collector.textfile.directory, prometheus.yml)
TEXTFILE = "/var/lib/node-exporter-textfile/homelab_fans.prom"
COOL_CHECK_MIN = 5
COOL_MIN_DROP = 2.0
COOL_BAD_RUNS = 2


def log(msg):
    print(msg, flush=True)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def discord(title, text):
    try:
        with open(WEBHOOK_FILE) as f:
            url = f.read().strip()
        body = json.dumps({"content": f"**{title}**\n{text}"[:2000]}).encode()
        req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "homelab-fans"})
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:  # never let an alert failure stop the fan control
        log(f"Discord post failed ({title}): {e}")


def prom_ip(state):
    """Prometheus's ClusterIP (node01 reaches services directly); cached for when the API is down."""
    try:
        ip = subprocess.run(
            ["kubectl", "-n", PROM_SVC[0], "get", "svc", PROM_SVC[1], "-o", "jsonpath={.spec.clusterIP}"],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "KUBECONFIG": "/etc/rancher/k3s/k3s.yaml"},
        ).stdout.strip()
        if ip:
            state["prom_ip"] = ip
    except (OSError, subprocess.SubprocessError):
        pass
    return state.get("prom_ip")


def remote_temps(state):
    ip = prom_ip(state)
    if not ip:
        raise RuntimeError("no Prometheus service IP")
    url = f"http://{ip}:9090/api/v1/query?" + urllib.parse.urlencode({"query": QUERY})
    with urllib.request.urlopen(url, timeout=15) as r:
        data = json.load(r)
    out = {}
    for row in data["data"]["result"]:
        # Ignore samples older than 3 min (a Pi that stopped reporting counts as missing)
        ts, val = row["value"]
        if time.time() - float(ts) < 180:
            out[row["metric"]["nodename"]] = float(val)
    return out


def write_metrics(state):
    lines = [
        "# HELP homelab_fans_on_seconds_total Total run time of node01's USB fans.",
        "# TYPE homelab_fans_on_seconds_total counter",
        f"homelab_fans_on_seconds_total {state.get('on_seconds', 0):.0f}",
        "# HELP homelab_fans_on 1 while node01's USB fans are powered.",
        "# TYPE homelab_fans_on gauge",
        f"homelab_fans_on {int(state.get('on', True))}",
        "# HELP homelab_fans_not_cooling 1 after fan runs in a row that didn't cool the Pis.",
        "# TYPE homelab_fans_not_cooling gauge",
        f"homelab_fans_not_cooling {int(state.get('bad_runs', 0) >= COOL_BAD_RUNS)}",
        "# HELP homelab_fans_last_cool_drop_celsius Average Pi temperature drop in the last checked fan run.",
        "# TYPE homelab_fans_last_cool_drop_celsius gauge",
        f"homelab_fans_last_cool_drop_celsius {state.get('last_drop', 0):.1f}",
        "# HELP homelab_fans_last_run_timestamp_seconds Last time the fan control ran.",
        "# TYPE homelab_fans_last_run_timestamp_seconds gauge",
        f"homelab_fans_last_run_timestamp_seconds {state.get('last_run', 0):.0f}",
    ]
    try:
        tmp = TEXTFILE + ".tmp"
        with open(tmp, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, TEXTFILE)
    except OSError as e:  # never let metrics stop the fan control
        log(f"metrics write failed: {e}")


def check_cooling(state, on, fans_were_on, temps, problems, now):
    """Did the fans cool the Pis in the first COOL_CHECK_MIN minutes of this run?"""
    if on and not fans_were_on:
        state["run"] = {"start": now, "temps": dict(temps)}
        return
    run = state.get("run")
    if not on:
        if run and "drop" not in run:
            state["bad_runs"] = 0  # every Pi got under its off limit before the check: fans work
        state.pop("run", None)
        return
    if not run or "drop" in run or problems or now - run["start"] < COOL_CHECK_MIN * 60:
        return
    common = [n for n in run["temps"] if n in temps]
    if not common:
        run["drop"] = None
        return
    drop = statistics.mean(run["temps"][n] - temps[n] for n in common)
    run["drop"] = state["last_drop"] = drop
    if drop < COOL_MIN_DROP:
        state["bad_runs"] = state.get("bad_runs", 0) + 1
        log(f"fans on {COOL_CHECK_MIN} min but the Pis only cooled {drop:.1f}°C on average "
            f"({state['bad_runs']} run(s) in a row)")
    else:
        if state.get("bad_runs", 0) >= COOL_BAD_RUNS:
            log(f"fans cooling again ({drop:.1f}°C)")
        state["bad_runs"] = 0


def local_temp():
    with open("/sys/class/thermal/thermal_zone0/temp") as f:
        return int(f.read()) / 1000


def set_fans(on):
    for hub in HUBS:
        subprocess.run(["uhubctl", "-l", hub, "-a", "1" if on else "0"],
                       capture_output=True, timeout=30, check=True)


def main():
    state = load_state()
    now = time.time()
    fans_were_on = state.get("on", True)
    # Run time since the last check (the fans had the state the last run left them in). Capped so
    # a stopped timer or a powered-off node01 doesn't count as run time.
    if fans_were_on and "last_run" in state:
        state["on_seconds"] = state.get("on_seconds", 0) + min(max(now - state["last_run"], 0), 120)
    state["last_run"] = now
    temps, problems = {}, []

    try:
        temps = remote_temps(state)
        if state.pop("prom_down_since", None) and state.pop("prom_alerted", False):
            discord("Fan control: Prometheus back", "node01 reads Pi temperatures again.")
    except Exception as e:
        problems.append(f"Prometheus: {e}")
        state.setdefault("prom_down_since", now)
        if not state.get("prom_alerted") and now - state["prom_down_since"] >= PROM_ALERT_MIN * 60:
            discord("Fan control: Prometheus unreachable",
                    f"node01 can't read Pi temperatures for {PROM_ALERT_MIN}+ min ({e}); fans forced on.")
            state["prom_alerted"] = True
    try:
        temps[SELF] = local_temp()
    except OSError as e:
        problems.append(f"{SELF} sysfs: {e}")

    missing = [n for n in LIMITS if n not in temps]
    if missing:
        problems.append("no reading: " + ", ".join(missing))

    hot = [n for n, t in temps.items() if n in LIMITS and t >= LIMITS[n][0]]
    warm = [n for n, t in temps.items() if n in LIMITS and t > LIMITS[n][1]]
    if problems or hot:
        on = True
    elif fans_were_on:
        # stay on until every Pi is under its "off" limit
        on = bool(warm)
    else:
        on = False

    set_fans(on)
    summary = " ".join(f"{n}={temps[n]:.1f}" for n in sorted(temps))
    if on != fans_were_on or "on" not in state:
        why = "; ".join(problems) or (f"hot: {', '.join(hot)}" if hot else f"warm: {', '.join(warm)}" if on else "all cool")
        log(f"fans {'ON' if on else 'OFF'} ({why}) {summary}")
    state.pop("on_since", None)
    check_cooling(state, on, fans_were_on, temps, problems, now)
    state["on"] = on

    # Hot with the fans running: the fans aren't keeping up
    if hot:
        state.setdefault("hot_since", now)
        if not state.get("hot_alerted") and now - state["hot_since"] >= HOT_ALERT_MIN * 60:
            discord("Pi still hot with fans on",
                    f"Over the limit for {HOT_ALERT_MIN}+ min: {', '.join(f'{n} {temps[n]:.1f}°C' for n in hot)}")
            state["hot_alerted"] = True
    else:
        if state.pop("hot_since", None) and state.pop("hot_alerted", False):
            discord("Pi temperatures back to normal", summary)

    save_state(state)
    write_metrics(state)
    return 0


def set_hours(hours):
    state = load_state()
    state["on_seconds"] = float(hours) * 3600
    save_state(state)
    write_metrics(state)
    log(f"fan run time set to {float(hours):.0f} h")
    return 0


if __name__ == "__main__":
    # One run at a time: --set-hours must not race a timer run that saves the old state over it
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    lock = open(STATE_FILE + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    if len(sys.argv) == 3 and sys.argv[1] == "--set-hours":
        sys.exit(set_hours(sys.argv[2]))
    try:
        sys.exit(main())
    except Exception as e:
        log(f"error: {e}; forcing fans on")
        try:
            set_fans(True)
        finally:
            sys.exit(1)
