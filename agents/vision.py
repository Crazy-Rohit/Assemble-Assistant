"""Vision - system analyzer: on-demand status + a lightweight background health monitor.

The monitor is ONE daemon thread that sleeps on an Event between samples (default 5 s). Each sample is two or three
Win32 syscalls (GetSystemTimes, GlobalMemoryStatusEx, GetSystemPowerStatus; disk every 12th sample),
far below 1% CPU on an i3. Alerts are gentle and rate-limited (sustained-RAM rule + cooldown, battery hysteresis).
"""
from __future__ import annotations

import threading
import time

from core import sysinfo
from core.logger import get_log
from core.types import Context, Decision, Result

from .base import Agent

GREEN, YELLOW, RED = "green", "yellow", "red"


def health_level(s: dict) -> str:
    """Badge colour for the HUD's health dot."""
    ram, cpu, batt, chg = s.get("ram") or 0, s.get("cpu") or 0, s.get("battery"), s.get("charging", True)
    low_batt = batt is not None and not chg
    if ram >= 90 or cpu >= 90 or (low_batt and batt < 10):
        return RED
    if ram >= 75 or cpu >= 70 or (low_batt and batt < 20):
        return YELLOW
    return GREEN


class AlertPolicy:
    """Pure state machine (unit-tested): when to raise a proactive alert."""

    def __init__(self, ram_limit=85, ram_sustain=3, battery_limit=15, cooldown_sec=600, clock=time.monotonic):
        self.ram_limit, self.ram_sustain, self.battery_limit = ram_limit, ram_sustain, battery_limit
        self.cooldown, self.clock = cooldown_sec, clock
        self._ram_streak, self._last_ram_alert, self._batt_alerted = 0, None, False

    def evaluate(self, s: dict) -> list[str]:
        alerts = []
        ram = s.get("ram")
        if ram is not None:
            self._ram_streak = self._ram_streak + 1 if ram > self.ram_limit else 0
            due = self._last_ram_alert is None or self.clock() - self._last_ram_alert >= self.cooldown
            if self._ram_streak >= self.ram_sustain and due:
                self._last_ram_alert = self.clock()
                alerts.append(f"Vision here: memory has stayed above {self.ram_limit}% (now {ram}%). "
                              f"Closing a few unused apps or browser tabs will help.")
        batt, charging = s.get("battery"), s.get("charging", True)
        if batt is not None:
            if charging or batt >= self.battery_limit + 5:   # hysteresis: re-arm only after real recovery
                self._batt_alerted = False
            elif batt < self.battery_limit and not self._batt_alerted:
                self._batt_alerted = True
                alerts.append(f"Vision here: battery is at {batt}%. Please plug in the charger soon.")
        return alerts


class HealthMonitor(threading.Thread):
    def __init__(self, on_sample=None, on_alert=None, interval=5.0, policy=None, sampler=None, disk_every=12):
        super().__init__(name="vision-monitor", daemon=True)
        self.on_sample, self.on_alert = on_sample, on_alert
        self.interval, self.policy, self.disk_every = interval, policy or AlertPolicy(), disk_every
        self._cpu = sysinfo.CpuSampler()
        self.sampler = sampler or (lambda n: sysinfo.health_sample(self._cpu, with_disk=n % disk_every == 0))
        self._halt = threading.Event()  # NOT _stop: that name belongs to Thread
        self.last: dict = {}

    def step(self, n: int) -> dict:
        s = self.sampler(n)
        s["level"] = health_level(s)
        self.last = s
        if self.on_sample:
            self.on_sample(s)
        for msg in self.policy.evaluate(s):
            get_log().info("vision alert: %s", msg)
            if self.on_alert:
                self.on_alert(msg, s)
        return s

    def run(self):
        n = 0
        while not self._halt.wait(self.interval):
            try:
                self.step(n)
            except Exception as e:  # monitoring must never crash the assistant
                get_log().error("vision monitor: %s", e)
            n += 1

    def stop(self):
        self._halt.set()


class Vision(Agent):
    key = "vision"

    def execute(self, d: Decision, ctx: Context) -> Result:  # read-only, safe to implement now
        s = sysinfo.scan()
        batt = s.get("battery_percent")
        return Result(True, (f"CPU {s['cpu']} ({s['logical_cores']} cores) | "
                             f"RAM {s.get('ram_used_percent', '?')}% used of {s.get('ram_total_gb', '?')} GB | "
                             f"Disk {s['disk_free_gb']} GB free of {s['disk_total_gb']} GB | "
                             f"Battery {'n/a' if batt is None else str(batt) + '%'}"))
