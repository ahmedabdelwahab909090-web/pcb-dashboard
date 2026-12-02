"""Central configuration. Override anything with environment variables."""
import os
import shutil
from collections import OrderedDict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", os.path.join(BASE_DIR, "data"))
IMAGE_DIR = os.path.join(DATA_DIR, "images")
DB_PATH = os.path.join(DATA_DIR, "inspections.db")

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "5000"))

# DEMO=1 -> simulated camera/model/conveyor (works on any laptop).
# DEMO=0 -> real camera + YOLO + GPIO. Default: auto-detect (real only if rpicam-still exists).
_default_demo = "0" if shutil.which("rpicam-still") else "1"
DEMO = os.getenv("DEMO", _default_demo) == "1"

# If set, external scripts must send this in the X-API-Key header when pushing results.
API_KEY = os.getenv("API_KEY", "")

BOARD_MODEL = "HWD-12001B"

# ---- Vision ---------------------------------------------------------------
MODEL_PATH = os.getenv("MODEL_PATH", "yolo11s_ncnn_model")
CONF = float(os.getenv("CONF", "0.20"))
IMGSZ = int(os.getenv("IMGSZ", "640"))
CAMERA_W = int(os.getenv("CAMERA_W", "1280"))
CAMERA_H = int(os.getenv("CAMERA_H", "960"))
SETTLE_SECONDS = float(os.getenv("SETTLE_SECONDS", "0.6"))  # let the board stop vibrating

# ---- Golden reference (healthy board = 11 components) ---------------------
REFERENCE_COUNTS = OrderedDict([
    ("Capacitor",   3),
    ("C.capacitor", 1),
    ("M.capacitor", 1),
    ("IC",          2),
    ("Transformer", 1),
    ("Resistor",    1),
    ("Diode",       1),
    ("LED",         1),
])

COMPONENT_INFO = {
    "Capacitor":   {"label": "Electrolytic capacitor", "ref": "CE1, CE2, CE4"},
    "C.capacitor": {"label": "Ceramic capacitor (blue)", "ref": "CY1"},
    "M.capacitor": {"label": "Film capacitor (green)", "ref": "C1A"},
    "IC":          {"label": "IC / optocoupler", "ref": "IC1, U1"},
    "Transformer": {"label": "Transformer (yellow)", "ref": "T1"},
    "Resistor":    {"label": "Resistor", "ref": "R"},
    "Diode":       {"label": "Diode", "ref": "D"},
    "LED":         {"label": "LED (transparent)", "ref": "LED"},
}

# ---- Conveyor (stepper driver, e.g. A4988 / DRV8825 / TB6600) -------------
STEP_PIN = int(os.getenv("STEP_PIN", "17"))
DIR_PIN = int(os.getenv("DIR_PIN", "27"))
EN_PIN = int(os.getenv("EN_PIN", "22"))            # driver enable (active low), -1 to disable
ALERT_PIN = int(os.getenv("ALERT_PIN", "-1"))      # buzzer / reject lamp / diverter, -1 = none
DEFAULT_SPEED = int(os.getenv("CONVEYOR_SPEED", "800"))   # steps per second
AUTO_ADVANCE_SECONDS = float(os.getenv("AUTO_ADVANCE_SECONDS", "3.0"))  # belt run time per board
AUTO_DWELL_SECONDS = float(os.getenv("AUTO_DWELL_SECONDS", "1.0"))      # pause after inspection
