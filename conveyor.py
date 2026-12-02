"""Stepper conveyor controller with a simulation fallback when GPIO is unavailable."""
import threading
import time

import config

try:
    if config.DEMO:
        raise ImportError("demo mode")
    from gpiozero import OutputDevice
    HAVE_GPIO = True
except Exception:  # not on a Pi, or demo mode
    HAVE_GPIO = False


class Conveyor:
    def __init__(self):
        self.running = False
        self.direction = 1
        self.speed = config.DEFAULT_SPEED
        self.alert = False
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.step = self.dir = self.en = self.alert_dev = None
        if HAVE_GPIO:
            self.step = OutputDevice(config.STEP_PIN)
            self.dir = OutputDevice(config.DIR_PIN)
            if config.EN_PIN >= 0:
                self.en = OutputDevice(config.EN_PIN, initial_value=True)  # disabled (active low)
            if config.ALERT_PIN >= 0:
                self.alert_dev = OutputDevice(config.ALERT_PIN)

    # -- state ---------------------------------------------------------------
    def state(self):
        return {
            "running": self.running,
            "direction": "forward" if self.direction > 0 else "reverse",
            "speed": self.speed,
            "alert": self.alert,
            "hardware": HAVE_GPIO,
        }

    # -- motion --------------------------------------------------------------
    def _enable(self, on):
        if self.en:
            self.en.value = not on

    def _pulse_loop(self, max_steps=None):
        self._enable(True)
        if self.dir:
            self.dir.value = self.direction > 0
        n = 0
        while not self._stop.is_set() and (max_steps is None or n < max_steps):
            half = 0.5 / max(self.speed, 1)
            if self.step:
                self.step.on(); time.sleep(half); self.step.off(); time.sleep(half)
            else:
                time.sleep(0.05)  # simulation tick
            n += 1
        self._enable(False)
        self.running = False

    def start(self):
        with self._lock:
            if self.running:
                return
            self._stop.clear()
            self.running = True
            self._thread = threading.Thread(target=self._pulse_loop, daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stop.set()
            t = self._thread
        if t and t.is_alive():
            t.join(timeout=1.5)
        self.running = False

    def run_for(self, seconds):
        """Run the belt for a fixed time (used by auto cycle). Blocks."""
        self.start()
        time.sleep(seconds)
        self.stop()

    def jog(self, steps=400):
        if self.running:
            return
        self._stop.clear()
        self.running = True
        threading.Thread(target=self._pulse_loop, args=(steps,), daemon=True).start()

    def reverse(self):
        was = self.running
        self.stop()
        self.direction *= -1
        if was:
            self.start()

    def set_speed(self, sps):
        self.speed = max(50, min(int(sps), 4000))

    # -- reject / alert ------------------------------------------------------
    def reject(self, seconds=1.5):
        """Signal a defective board (buzzer / lamp / diverter on ALERT_PIN)."""
        self.alert = True
        if self.alert_dev:
            self.alert_dev.on()

        def _off():
            time.sleep(seconds)
            if self.alert_dev:
                self.alert_dev.off()
            self.alert = False
        threading.Thread(target=_off, daemon=True).start()
