#!/usr/bin/env python3
"""DCNConect - flujo guiado y conservador para archivos CNC Fadal.

La aplicación distingue inventario USB, puerto abierto, transporte y verificación.
Abrir un puerto no se presenta como conexión CNC. Un envío nunca se marca como
verificado sin comparar un archivo de lectura posterior.
"""
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import sys
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from transport_utils import create_verified_snapshot

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

APP_NAME = "DCNConect"
DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP_NAME
if os.name == "nt":
    DATA = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / APP_NAME
FOLDERS = DATA / "carpetas"
HISTORY = DATA / "historial.json"
AUDIT = DATA / "auditoria.jsonl"
TOTAL_SLOTS = 30
# Tabla de Section 14: Communications para Fadal CNC 88/88HS.
# El código CD,n debe coincidir con la velocidad configurada en el control.
FADAL_BAUD_CODES = {
    1: 110,
    2: 150,
    3: 300,
    4: 600,
    5: 1200,
    6: 2400,
    7: 4800,
    8: 9600,
    9: 19200,
    10: 38400,
    11: 57600,
    12: 115200,
}
BAUDS = tuple(FADAL_BAUD_CODES.values())
SERIAL_PROFILES = {
        "TA · programa almacenado": {
            "bytesize": 7,
            "parity": "E",
            "stopbits": 1,
            "xonxoff": True,
            "protocol": "TA",
            "supported": True,
            "note": "7E1 · XON/XOFF activado según el Manual del Usuario Fadal, Sección 14",
    },
    "DNC/PU · flujo o lectura": {
        "bytesize": 7,
        "parity": "E",
        "stopbits": 1,
        "xonxoff": True,
        "protocol": "DNC/PU",
            "supported": True,
            "note": "7E1 · XON/XOFF manual; flujo DNC sin verificación persistente",
    },
    "DNCX · XMODEM": {
        "bytesize": 8,
        "parity": "N",
        "stopbits": 1,
        "xonxoff": False,
        "protocol": "DNCX",
        "supported": False,
        "note": "8N1 · XMODEM; requiere implementación de paquetes y ACK/NAK",
    },
}
FADAL_COMMAND_HELP = (
    (
        "TRANSFERIR PROGRAMAS · ENTER NEXT COMMAND",
        (
            ("TA,1", "Recibe el programa enviado desde la PC y lo guarda en la memoria del CNC. Prepara el envío TA en DCNConect y sigue el procedimiento del control."),
            ("PU,2", "Envía a la PC el programa activo del CNC. Esta versión de DCNConect no recibe por RS-232: captura el archivo con el procedimiento aprobado y luego impórtalo en Verificación."),
            ("DNC", "Permite ejecutar un programa largo directamente desde la PC, sin almacenarlo completo en memoria. DCNConect transmite; no inicia el ciclo de la máquina."),
            ("DNCX", "Comando de alta velocidad y flujo continuo para Fadal 88HS y posteriores, de acuerdo con la configuración del control."),
        ),
    ),
    (
        "MEMORIA Y PROGRAMAS · ENTER NEXT COMMAND",
        (
            ("MU", "Muestra memoria disponible y programas cargados."),
            ("PR", "Lista los programas almacenados en memoria."),
            ("PA,#", "Activa un programa concreto. Ejemplo: PA,1001. Confirma el número antes de cambiar el programa activo."),
        ),
    ),
    (
        "PARÁMETROS DEL CONTROL",
        (
            ("SETP", "Permite cambiar y guardar parámetros permanentes, incluido BAUD RATE. Verifica el valor requerido por el procedimiento del taller antes de guardar."),
        ),
    ),
)
PAUSE = 0.035
XON = 0x11
XOFF = 0x13
XON_TIMEOUT = 20.0
FLOW_RESUME_TIMEOUT = 60.0

BG = "#0b1220"
PANEL = "#111c2e"
TEXT = "#f3f7fc"
MUTED = "#bac7d8"
BLUE = "#2563eb"
CYAN = "#22d3ee"
GREEN = "#15803d"
AMBER = "#f59e0b"
RED = "#b91c1c"


def parse_memory_limit_kb(value):
    """Devuelve el límite informado en bytes; un límite informado debe ser finito y positivo."""
    text = str(value).strip()
    if not text:
        return None
    try:
        memory_kb = float(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("Introduce la memoria disponible en KB usando un número finito y positivo.") from exc
    if not math.isfinite(memory_kb) or memory_kb <= 0:
        raise ValueError("La memoria disponible debe ser un número finito mayor que cero.")
    return memory_kb * 1024


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_lines(path):
    """Representación conservadora para comparar original y lectura posterior.

    No modifica el archivo original ni se usa para enviarlo automáticamente.
    El operador debe aprobar cualquier transformación de formato.
    """
    raw = Path(path).read_text(encoding="ascii", errors="replace")
    return [line.rstrip("\r\n") for line in raw.splitlines()]


def iter_canonical_lines(path):
    """Itera un programa sin cargarlo completo en memoria."""
    with open(path, "r", encoding="ascii", errors="strict", newline=None) as stream:
        for line in stream:
            yield line.rstrip("\r\n")


def canonical_hash(path):
    h = hashlib.sha256()
    first = True
    for line in iter_canonical_lines(path):
        if not first:
            h.update(b"\n")
        h.update(line.encode("utf-8"))
        first = False
    return h.hexdigest()


class GuidedButton(tk.Button):
    def __init__(self, master, **kwargs):
        self.normal_bg = kwargs.get("bg", PANEL)
        self.normal_fg = kwargs.get("fg", TEXT)
        super().__init__(master, bd=0, relief="flat", cursor="hand2", highlightthickness=0, **kwargs)
        self._blink = False
        self._blinking = False

    def start_blink(self):
        """Resalta de forma estática el siguiente paso, sin animación intermitente."""
        if str(self["state"]) == "disabled":
            self.stop_blink()
            return
        self._blinking = True
        self.configure(highlightthickness=2, highlightbackground=CYAN, highlightcolor=CYAN)

    def _blink_once(self):
        if not self._blinking or str(self["state"]) == "disabled":
            self.stop_blink()
            return
        self._blink = not self._blink
        self.configure(bg="#facc15" if self._blink else self.normal_bg, fg="#111827" if self._blink else TEXT)
        self.after(420, self._blink_once)

    def stop_blink(self):
        self._blinking = False
        self._blink = False
        self.configure(bg=self.normal_bg, fg=self.normal_fg, highlightthickness=0)


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("DCNConect · Panel de comunicación CNC")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(1440, max(900, int(screen_width * 0.94)))
        height = min(900, max(660, int(screen_height * 0.90)))
        min_width = min(960, screen_width)
        min_height = min(680, screen_height)
        self.root.minsize(min_width, min_height)
        width = min(1440, max(min(900, screen_width), int(screen_width * 0.94)))
        height = min(900, max(min(660, screen_height), int(screen_height * 0.90)))
        self.root.geometry(f"{width}x{height}+{max(0, (screen_width - width) // 2)}+{max(0, (screen_height - height) // 2)}")
        self.root.attributes("-fullscreen", False)
        self.root.configure(bg=BG)
        self.root.option_add("*Font", ("Segoe UI", 13))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<F11>", self.toggle_fullscreen)
        FOLDERS.mkdir(parents=True, exist_ok=True)
        self.meta = self.load_json(DATA / "carpetas.json", {})
        self.history = self.load_json(HISTORY, [])
        for i in range(1, TOTAL_SLOTS + 1):
            (FOLDERS / f"{i:02d}").mkdir(exist_ok=True)
            self.meta.setdefault(f"{i:02d}", {"nombre": f"Carpeta {i:02d}", "archivo": ""})
        self.save_json(DATA / "carpetas.json", self.meta)

        # Esta edición opera únicamente con hardware real; el antiguo flujo
        # simulado se retiró para evitar confundirlo con una transmisión CNC.
        self.mode = tk.StringVar(value="HARDWARE")
        self.port = tk.StringVar(value="Auto")
        self.baud = tk.IntVar(value=9600)
        self.protocol = tk.StringVar(value="TA · programa almacenado")
        self.line_delay_ms = tk.IntVar(value=35)
        self.memory_kb = tk.StringVar(value="")
        self.file = None
        self.readback = None
        self.selected_slot = 1
        self.phase = 1
        self.stop_flag = False
        self.cancel_event = threading.Event()
        self.sending = False
        self.closing = False
        self.port_obj = None
        self.send_snapshot = None
        self.transmitted_snapshot = None
        self.reviewed_raw_sha256 = None
        self.reviewed_file_signature = None
        self.transport_port = None
        self.transport_baud = None
        self.transport_profile = None
        self.flow_condition = threading.Condition()
        self.flow_paused = False
        self.flow_error = None
        self.flow_monitor_stop = threading.Event()
        self.flow_monitor_thread = None
        self.total_bytes = 0
        self.bytes_sent = 0
        self.total_lines = 0
        self.lines_sent = 0
        self.transport_started_at = None
        self.connection_confirmed = False
        self.probing_connection = False
        self.blinkers = []
        self.usb_serial_devices = []
        self.review_valid = False
        self.review_warnings = []
        self.build()
        self.refresh_ports()
        self.show_phase(1)

    def load_json(self, path, default):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8")) if path.exists() else default
        except Exception:
            return default

    def save_json(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def audit(self, state, detail, **extra):
        record = {"time": dt.datetime.now().isoformat(timespec="seconds"), "state": state, "detail": detail}
        record.update(extra)
        AUDIT.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def build(self):
        self.build_accent_strip()
        header = tk.Frame(self.root, bg=PANEL, padx=22, pady=14)
        header.pack(fill="x")

        brand_row = tk.Frame(header, bg=PANEL)
        brand_row.pack(fill="x")
        brand = tk.Frame(brand_row, bg=PANEL)
        brand.pack(side="left", fill="x", expand=True)
        tk.Label(brand, text="DCNConect", font=("Segoe UI", 27, "bold"), fg=CYAN, bg=PANEL).pack(anchor="w")
        tk.Label(brand, text="Panel de comunicación · flujo guiado para Fadal", font=("Segoe UI", 13), fg=MUTED, bg=PANEL).pack(anchor="w", pady=(1, 0))
        self.status = tk.Label(brand_row, text="HARDWARE REAL", font=("Segoe UI", 15, "bold"), fg="#fef3c7", bg="#78350f", padx=15, pady=9)
        self.status.pack(side="right", padx=(12, 0))

        tools = tk.Frame(header, bg=PANEL)
        tools.pack(fill="x", pady=(13, 0))
        tools_row_1 = tk.Frame(tools, bg=PANEL)
        tools_row_1.pack(fill="x")
        tools_row_2 = tk.Frame(tools, bg=PANEL)
        tools_row_2.pack(fill="x", pady=(7, 0))
        tk.Button(tools_row_1, text="AYUDA", command=self.show_tips, bg="#243247", fg=TEXT, activebackground="#334155", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=10, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tools_row_1, text="MANUAL RS-232", command=self.show_connection_manual, bg="#0e7490", fg=TEXT, activebackground="#0891b2", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=10, cursor="hand2").pack(side="left", padx=6)
        tk.Button(tools_row_1, text="MANUAL PDF", command=self.show_manual_pdf, bg="#155e75", fg=TEXT, activebackground="#0e7490", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=10, cursor="hand2").pack(side="left", padx=6)
        tk.Button(tools_row_2, text="REINICIAR", command=self.reset_flow, bg="#334155", fg=TEXT, activebackground="#475569", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=10, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tools_row_2, text="SALIR", command=self.close, bg="#991b1b", fg=TEXT, activebackground="#b91c1c", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=10, cursor="hand2").pack(side="left", padx=6)
        self.test_comm_btn = GuidedButton(tools_row_2, text="PROBAR CANAL SERIAL", command=self.test_communication, bg="#6d28d9", fg=TEXT, activebackground="#7c3aed", font=("Segoe UI", 13, "bold"), padx=17, pady=10)
        self.test_comm_btn.pack(side="left", padx=(12, 7))
        self.connection_label = tk.Label(tools_row_2, text="SIN PRUEBA", font=("Segoe UI", 13, "bold"), fg="#fef3c7", bg="#78350f", padx=14, pady=9)
        self.connection_label.pack(side="left", padx=(3, 0))

        safety = tk.Frame(self.root, bg="#3d2b11", padx=16, pady=10)
        safety.pack(fill="x", padx=16, pady=(10, 0))
        self.safety_banner = tk.Label(safety, text="Comprobando seguridad del puerto…", font=("Segoe UI", 15, "bold"), fg="#fef3c7", bg="#3d2b11", anchor="w", justify="left")
        self.safety_banner.pack(side="left", fill="x", expand=True)
        tk.Button(safety, text="ACTUALIZAR PUERTOS", command=self.refresh_ports, bg=AMBER, fg="#111827", activebackground="#fbbf24", font=("Segoe UI", 14, "bold"), bd=0, padx=16, pady=10, cursor="hand2").pack(side="right", padx=(10, 0))

        self.build_machine_banner()

        self.steps = tk.Frame(self.root, bg=BG, padx=18, pady=10)
        self.steps.pack(fill="x")
        self.step_labels = []
        for n, label_text in enumerate(("1  Modo", "2  Archivo", "3  Revisión", "4  Envío", "5  Verificación"), 1):
            label = tk.Label(self.steps, text=label_text, font=("Segoe UI", 17, "bold"), fg=MUTED, bg=BG, padx=12, pady=11)
            label.pack(side="left", fill="x", expand=True)
            self.step_labels.append(label)

        self.guidance = tk.Label(
            self.root,
            text="",
            font=("Segoe UI", 17, "bold"),
            fg="#111827",
            bg=AMBER,
            padx=18,
            pady=12,
            anchor="w",
            justify="left",
        )
        self.guidance.pack(fill="x", padx=16, pady=(0, 10))
        self.root.bind("<Configure>", self._resize_guidance, add="+")

        self.content = tk.Frame(self.root, bg=BG, padx=24, pady=4)
        self.content.pack(fill="both", expand=True)
        self.build_mode()
        self.build_file()
        self.build_review()
        self.build_send()
        self.build_verify()
        self.footer = tk.Label(self.root, text="El transporte no equivale a recepción: verifica con una lectura posterior.", fg=MUTED, bg=BG, font=("Segoe UI", 13), pady=10)
        self.footer.pack(fill="x")

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TButton", font=("Segoe UI", 14, "bold"), padding=(10, 7), background="#243247", foreground=TEXT)
        style.map("TButton", background=[("active", "#334155")], foreground=[("disabled", "#8793a4")])
        style.configure("TCombobox", font=("Segoe UI", 13), padding=8, fieldbackground="#1c2a3e", background="#1c2a3e", foreground=TEXT, arrowcolor=TEXT)
        style.map("TCombobox", fieldbackground=[("readonly", "#1c2a3e")], foreground=[("readonly", TEXT)])
        style.configure("DCNC.Horizontal.TProgressbar", troughcolor="#243247", background=CYAN, bordercolor="#243247", lightcolor=CYAN, darkcolor=CYAN, thickness=20)

    def _resize_guidance(self, event):
        if event.widget is self.root and hasattr(self, "guidance"):
            self.guidance.configure(wraplength=max(400, event.width - 80))
    def build_accent_strip(self):
        """Franja cromática redimensionable que acompaña la identidad visual."""
        self.accent_strip = tk.Canvas(self.root, height=6, highlightthickness=0, bd=0, bg=BG)
        self.accent_strip.pack(fill="x", side="top")
        self.accent_strip.bind("<Configure>", self._draw_accent_strip)

    def _draw_accent_strip(self, event):
        self.accent_strip.delete("all")
        colors = ("#22d3ee", "#06b6d4", "#2563eb", "#4f46e5", "#7c3aed")
        segment = event.width / len(colors)
        for index, color in enumerate(colors):
            x0 = index * segment
            x1 = (index + 1) * segment
            self.accent_strip.create_rectangle(x0, 0, x1, event.height, fill=color, outline=color)
    def build_machine_banner(self):
        banner = tk.Frame(self.root, bg="#111827", height=150)
        banner.pack(fill="x", padx=14, pady=(0, 6))
        banner.pack_propagate(False)
        image_path = Path(__file__).with_name("fadal_background.png")
        if image_path.exists():
            try:
                self.hero_photo = tk.PhotoImage(file=str(image_path))
                tk.Label(banner, image=self.hero_photo, bg="#111827", bd=0).pack(fill="both", expand=True)
            except tk.TclError:
                self.hero_photo = None
        tk.Label(banner, text="FADAL VMC 4020 · CNC 88HS\nCOMUNICACIÓN SERIAL GUIADA", font=("Segoe UI", 22, "bold"), fg="#e0f2fe", bg="#0f2740", padx=22, pady=12).place(relx=0.03, rely=0.18, anchor="nw")

    def show_tips(self):
        """Abre una ayuda desplazable con comandos del control y límites de la app."""
        window = tk.Toplevel(self.root)
        window.title("Tips y ayuda · Fadal CNC")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(900, max(520, screen_width - 64))
        height = min(760, max(430, screen_height - 96))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.minsize(min(680, width), min(560, height))
        window.configure(bg=BG)
        window.transient(self.root)
        window.bind("<Escape>", lambda _event: window.destroy())

        header = tk.Frame(window, bg=PANEL, padx=22, pady=16)
        header.pack(fill="x")
        tk.Label(
            header,
            text="Tips y ayuda",
            font=("Segoe UI", 22, "bold"),
            fg=CYAN,
            bg=PANEL,
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Referencia para ENTER NEXT COMMAND y uso de DCNConect.",
            font=("Segoe UI", 13),
            fg=MUTED,
            bg=PANEL,
        ).pack(anchor="w", pady=(3, 0))

        content = tk.Frame(window, bg=BG, padx=16, pady=14)
        content.pack(fill="both", expand=True)
        view = ScrolledText(
            content,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            font=("Segoe UI", 13),
            wrap="word",
            relief="flat",
            borderwidth=0,
            padx=18,
            pady=16,
            spacing1=2,
        )
        view.pack(fill="both", expand=True)
        view.tag_configure("intro", foreground=MUTED, font=("Segoe UI", 13), spacing3=12)
        view.tag_configure("section", foreground=CYAN, font=("Segoe UI", 15, "bold"), spacing1=12, spacing3=7)
        view.tag_configure("command", foreground="#67e8f9", font=("Consolas", 13, "bold"), lmargin1=12, lmargin2=12)
        view.tag_configure("description", foreground=TEXT, font=("Segoe UI", 12), lmargin1=12, lmargin2=12, spacing3=9)
        view.tag_configure("warning", foreground="#fde68a", background="#3d2b11", font=("Segoe UI", 12, "bold"), lmargin1=10, lmargin2=10, spacing1=5, spacing3=10)

        view.insert(
            "end",
            "Los comandos de esta guía se escriben en el control Fadal. DCNConect no introduce comandos en ENTER NEXT COMMAND ni controla el movimiento o el ciclo de la máquina.\n\n",
            "intro",
        )
        for section, commands in FADAL_COMMAND_HELP:
            view.insert("end", section + "\n", "section")
            for command, description in commands:
                view.insert("end", command + "\n", "command")
                view.insert("end", description + "\n", "description")

        view.insert("end", "LÍMITES Y SEGURIDAD DE LA APLICACIÓN\n", "section")
        view.insert(
            "end",
            "DNCX está documentado como comando del control, pero el perfil DNCX/XMODEM de esta versión de DCNConect está deshabilitado. La aplicación no implementa el envío de paquetes XMODEM, ACK/NAK ni reintentos. No selecciones DNCX en la app.\n\n",
            "warning",
        )
        view.insert(
            "end",
            "TA trabaja con 7E1 y XON/XOFF. El perfil DNC/PU de la app ofrece envío por flujo no persistente; no integra un receptor serial PU. Si obtienes una lectura con una herramienta externa, impórtala en Verificación. Completar un envío no demuestra que el programa haya quedado almacenado. SETP guarda parámetros permanentes; confirma los valores con el manual del control y el procedimiento del taller.\n\n",
            "description",
        )

        for section, tips in (
            (
                "ANTES DE TRANSMITIR",
                (
                    "Esta versión trabaja únicamente con hardware real.",
                    "Verifica la alimentación del adaptador USB-RS232 y observa sus indicadores TX/RX.",
                    "PROBAR COMUNICACIÓN envía solo XON/DC1; no inicia movimiento ni ciclo.",
                    "Un puerto detectado no confirma la identidad del control.",
                    "El programa debe iniciar y terminar con %. Revisa nombre, tamaño y SHA-256.",
                ),
            ),
            (
                "ARCHIVOS GRANDES Y PAUSAS",
                (
                    "Empieza con 35 ms por bloque; si aparece BUFFER OVERFLOW, aumenta el retardo.",
                    "Usa DNC solo con el procedimiento aprobado para el control concreto.",
                    "XOFF pausa y XON reanuda el flujo. No desconectes el cable durante una pausa.",
                ),
            ),
            (
                "SI APARECE UN FALLO",
                (
                    "No ejecutes el ciclo en la Fadal.",
                    "Pulsa DETENER si hay un transporte activo; los bytes ya enviados no se pueden retirar.",
                    "Corrige el problema y reinicia el procedimiento desde el principio; no reanudes desde la mitad.",
                    "La recepción solo se declara verificada tras comparar una lectura posterior.",
                ),
            ),
        ):
            view.insert("end", section + "\n", "section")
            for tip in tips:
                view.insert("end", "• " + tip + "\n", "description")

        view.configure(state="disabled")
        footer = tk.Frame(window, bg=BG, padx=16, pady=(0, 14))
        footer.pack(fill="x")
        tk.Button(
            footer,
            text="MANUAL RS-232",
            command=self.show_connection_manual,
            bg="#0e7490",
            fg=TEXT,
            activebackground="#0891b2",
            activeforeground=TEXT,
            font=("Segoe UI", 12, "bold"),
            bd=0,
            padx=16,
            pady=9,
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            footer,
            text="CERRAR",
            command=window.destroy,
            bg="#334155",
            fg=TEXT,
            activebackground="#475569",
            activeforeground=TEXT,
            font=("Segoe UI", 12, "bold"),
            bd=0,
            padx=20,
            pady=9,
            cursor="hand2",
        ).pack(side="right")
        window.focus_set()

    def toggle_fullscreen(self, _event=None):
        current = str(self.root.attributes("-fullscreen")).lower() in ("1", "true", "yes")
        self.root.attributes("-fullscreen", not current)

    def test_communication(self):
        """Prueba el canal serial con XON/DC1 y nunca envía código de movimiento."""
        if self.connection_confirmed or self.probing_connection or self.sending:
            return
        if not serial or not list_ports:
            messagebox.showerror("Prueba no disponible", "pyserial no está instalado o no hay soporte de puertos seriales.")
            return
        selected = self.port.get()
        available = [p.device for p in list_ports.comports()]
        usb_available = self.usb_serial_ports()
        if selected == "Auto" and len(usb_available) == 1:
            selected = usb_available[0]
            self.port.set(selected)
        if selected == "Auto":
            messagebox.showwarning("Selecciona un puerto", "Selecciona manualmente el puerto USB en el Paso 4 antes de probar comunicación.")
            self.show_phase(4)
            return
        if selected not in available:
            messagebox.showerror("Puerto no disponible", "El puerto USB seleccionado ya no está presente. Pulsa COMPROBAR SEGURIDAD y vuelve a intentar.")
            self.refresh_ports()
            return
        self.probing_connection = True
        self.test_comm_btn.configure(text="PROBANDO…", state="disabled", bg=AMBER, fg="#111827")
        self.connection_label.configure(text="PROBANDO…", bg="#78350f", fg="#fef3c7")
        profile = self.selected_serial_profile()
        baud = int(self.baud.get())
        threading.Thread(target=self.communication_probe_worker, args=(selected, profile, baud), daemon=True).start()

    def communication_probe_worker(self, selected, profile, baud):
        port_obj = None
        response = b""
        try:
            bytesize = serial.SEVENBITS if profile["bytesize"] == 7 else serial.EIGHTBITS
            parity = serial.PARITY_EVEN if profile["parity"] == "E" else serial.PARITY_NONE
            port_obj = serial.Serial(selected, baud, bytesize=bytesize, parity=parity, stopbits=serial.STOPBITS_ONE, xonxoff=False, rtscts=False, dsrdtr=False, timeout=0.25, write_timeout=2)
            port_obj.write(bytes([XON]))
            port_obj.flush()
            self.audit("COMMUNICATION_PROBE_SENT", "Se envió XON/DC1 para probar el canal y los LEDs", port=selected)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                data = port_obj.read(64)
                if data:
                    response += data
                    break
            connected = bool(response)
            self.root.after(0, lambda: self.finish_communication_probe(selected, connected, response))
        except Exception as exc:
            error_text = str(exc)
            self.root.after(0, lambda: self.finish_communication_probe(selected, False, b"", error_text))
        finally:
            if port_obj:
                try:
                    port_obj.close()
                except Exception:
                    pass

    def finish_communication_probe(self, selected, connected, response, error_text=None):
        self.probing_connection = False
        if connected:
            self.connection_confirmed = True
            self.selected_port = selected
            self.test_comm_btn.configure(text="RESPUESTA RECIBIDA", state="disabled", bg=GREEN, fg="#f0fdf4")
            self.connection_label.configure(text="RESPUESTA SERIAL", bg="#166534", fg="#dcfce7")
            self.safety_banner.configure(text=f"RESPUESTA SERIAL · {selected} devolvió datos tras XON/DC1. Esto indica actividad del canal, no identifica la máquina ni confirma que esté lista.", fg="#dcfce7", bg="#166534")
            self.audit("SERIAL_RESPONSE_RECEIVED", "El puerto devolvió datos después de la prueba XON/DC1; no se verificó identidad del control", port=selected, response=response.hex())
        else:
            self.connection_confirmed = False
            self.test_comm_btn.configure(text="PROBAR COMUNICACIÓN", state="normal", bg="#7c3aed", fg=TEXT)
            self.connection_label.configure(text="SIN RESPUESTA", bg="#991b1b", fg="#fee2e2")
            detail = f"No se recibieron datos desde {selected}; el LED TX pudo parpadear sin que el canal devolviera respuesta."
            if error_text:
                detail += f" Error: {error_text}"
            self.safety_banner.configure(text=detail, fg="#fee2e2", bg="#991b1b")
            self.audit("COMMUNICATION_PROBE_FAILED", detail, port=selected)

    def usb_serial_ports(self):
        """Detecta adaptadores USB-serial sin confundir el UART interno."""
        if not list_ports:
            return []
        try:
            devices = []
            for p in list_ports.comports():
                is_linux_usb = p.device.startswith(("/dev/ttyUSB", "/dev/ttyACM"))
                is_windows_serial = p.device.upper().startswith("COM")
                if is_linux_usb or is_windows_serial or p.vid is not None:
                    devices.append(p.device)
            return sorted(set(devices))
        except Exception:
            return []

    def update_safety_banner(self):
        self.usb_serial_devices = self.usb_serial_ports()
        if getattr(self, "connection_confirmed", False) and getattr(self, "selected_port", None) not in self.usb_serial_devices:
            self.connection_confirmed = False
            if hasattr(self, "test_comm_btn"):
                self.test_comm_btn.configure(text="PROBAR COMUNICACIÓN", state="normal", bg="#7c3aed", fg=TEXT)
            if hasattr(self, "connection_label"):
                self.connection_label.configure(text="SIN CONEXIÓN", bg="#991b1b", fg="#fee2e2")
        if getattr(self, "connection_confirmed", False):
            return
        devices = ", ".join(self.usb_serial_devices) if self.usb_serial_devices else "ninguno detectado"
        self.safety_banner.config(
            text=f"HARDWARE REAL · USB-serial: {devices}. Selecciona manualmente el puerto autorizado y confirma el procedimiento.",
            fg="#fef3c7", bg="#78350f"
        )

    def reset_flow(self):
        if self.sending:
            messagebox.showwarning("Transporte activo", "Detén primero el transporte antes de reiniciar el recorrido.")
            return
        if not messagebox.askyesno("Reiniciar recorrido", "¿Borrar el archivo seleccionado y volver al Paso 1?\n\nNo se borra ningún archivo del disco."):
            return
        self._clear_transmitted_snapshot()
        self.file = None
        self.readback = None
        self.reviewed_raw_sha256 = None
        self.reviewed_file_signature = None
        self.review_valid = False
        self.review_warnings = []
        self.file_info.config(text="Ningún archivo seleccionado", fg="#fde68a")
        self.review.config(state="normal")
        self.review.delete("1.0", "end")
        self.review.config(state="disabled")
        self.review_hash.config(text="Hash: —")
        self.review_validation.config(text="Esperando archivo…", fg="#fde68a")
        self.review_diagnostics.config(state="normal")
        self.review_diagnostics.delete("1.0", "end")
        self.review_diagnostics.config(state="disabled")
        self.send_ack.set(False)
        self.hardware_ack.set(False)
        self.progress["value"] = 0
        self.send_status.config(text="Esperando confirmación.", fg=MUTED)
        self.verify_result.config(text="Estado: TRANSPORTE NO VERIFICADO", fg="#fde68a")
        self.verify_info.config(text="Aún no hay una transferencia para verificar.")
        self.verify_ack.set(False)
        self.verify_hashes.config(text="Hashes y diagnóstico: —")
        self.readback_btn.config(state="disabled")
        self.show_phase(1)

    def show_connection_manual(self):
        """Muestra la guía serial incluida, sin tratarla como programa CNC."""
        manual = Path(__file__).with_name("Fadal_VMC_4020_Comunicacion_Serial.txt")
        if not manual.exists():
            messagebox.showerror("Manual no encontrado", f"No se encontró la guía:\n{manual}")
            return
        window = tk.Toplevel(self.root)
        window.title("Manual conexión · Fadal VMC 4020")
        window.geometry("1050x720")
        window.minsize(760, 500)
        window.configure(bg=PANEL)
        tk.Label(window, text="Manual de conexión y comunicación serial", font=("Segoe UI", 19, "bold"), fg=CYAN, bg=PANEL).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(window, text="Referencia solamente. No selecciones este manual como programa CNC para transmitir.", font=("Segoe UI", 13, "bold"), fg="#fde68a", bg=PANEL).pack(anchor="w", padx=18, pady=(0, 10))
        view = ScrolledText(window, bg="#0b1220", fg="#e2e8f0", insertbackground=TEXT, font=("Consolas", 13), wrap="none")
        view.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        view.insert("1.0", manual.read_text(encoding="utf-8", errors="replace"))
        view.configure(state="disabled")
        tk.Button(window, text="CERRAR MANUAL", command=window.destroy, bg="#475569", fg=TEXT, activebackground="#64748b", activeforeground=TEXT, font=("Segoe UI", 14, "bold"), bd=0, padx=18, pady=9).pack(anchor="e", padx=18, pady=(0, 16))

    def show_manual_pdf(self):
        pdf = Path(__file__).with_name("Manual_del_Usuario.pdf")
        if not pdf.exists():
            messagebox.showerror("Manual PDF no encontrado", f"No se encontró:\n{pdf}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(pdf))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(pdf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(["xdg-open", str(pdf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            messagebox.showerror("No se pudo abrir el PDF", str(exc))

    def panel(self, parent):
        return tk.Frame(parent, bg=PANEL, padx=24, pady=20)

    def title(self, parent, text, help_text):
        tk.Label(parent, text=text, font=("Segoe UI", 24, "bold"), fg=TEXT, bg=PANEL).pack(anchor="w")
        tk.Label(parent, text=help_text, font=("Segoe UI", 13), fg=MUTED, bg=PANEL, wraplength=880, justify="left").pack(anchor="w", pady=(8, 18))

    def build_mode(self):
        self.p_mode = self.panel(self.content)
        self.title(self.p_mode, "Paso 1 · Preparar conexión real", "Esta versión no tiene modo simulación: abre únicamente un puerto serial real y exige confirmar el procedimiento aprobado antes de transmitir.")
        tk.Label(self.p_mode, text="HARDWARE REAL · RS-232 FADAL", fg="#86efac", bg=PANEL, font=("Segoe UI", 18, "bold")).pack(anchor="w", pady=8)
        self.hardware_ack = tk.BooleanVar(value=False)
        tk.Checkbutton(self.p_mode, text="Confirmo que usaré el procedimiento del taller y que DCNConect no controla movimiento, spindle, offsets ni ciclo.", variable=self.hardware_ack, fg="#fde68a", bg=PANEL, selectcolor=BG, activebackground=PANEL, activeforeground="#fde68a", wraplength=850, justify="left", command=self.update_next).pack(anchor="w", pady=(14, 6))
        self.next_mode = GuidedButton(self.p_mode, text="CONTINUAR A ARCHIVO →", command=lambda: self.show_phase(2), bg=BLUE, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=15, state="disabled")
        self.next_mode.pack(anchor="e", pady=(20, 0))

    def build_file(self):
        self.p_file = self.panel(self.content)
        self.title(self.p_file, "Paso 2 · Selecciona el programa", "El original nunca se sobrescribe. Solo se muestran archivos de Descargas, Escritorio, DCNC y unidades USB.")
        row = tk.Frame(self.p_file, bg=PANEL)
        row.pack(fill="x")
        self.choose_btn = GuidedButton(row, text="ABRIR ARCHIVO", command=self.choose_file, bg=BLUE, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=15)
        self.choose_btn.pack(side="left", padx=(0, 16))
        self.file_info = tk.Label(row, text="Ningún archivo seleccionado", fg="#fde68a", bg=PANEL, font=("Segoe UI", 13, "bold"), anchor="w", justify="left")
        self.file_info.pack(side="left", fill="x", expand=True)
        nav = tk.Frame(self.p_file, bg=PANEL)
        nav.pack(fill="x", pady=(28, 0))
        GuidedButton(nav, text="← VOLVER A MODO", command=lambda: self.show_phase(1), bg="#475569", fg=TEXT, font=("Segoe UI", 14, "bold"), padx=14, pady=10).pack(side="left")
        self.next_file = GuidedButton(nav, text="CONTINUAR A REVISIÓN →", command=lambda: self.show_phase(3), bg=BLUE, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=15, state="disabled")
        self.next_file.pack(side="right")

    def build_review(self):
        self.p_review = self.panel(self.content)
        self.title(self.p_review, "Paso 3 · Revisión local real", "Aquí DCNConect lee el archivo seleccionado en la Raspberry Pi, calcula su identidad y valida el formato antes de permitir avanzar. Todavía no hay comunicación con la Fadal.")
        self.review = ScrolledText(self.p_review, height=15, bg="#0b1220", fg="#bbf7d0", insertbackground=TEXT, font=("Consolas", 13), state="disabled")
        self.review.pack(fill="both", expand=True)
        self.review_validation = tk.Label(self.p_review, text="Esperando archivo…", fg="#fde68a", bg=PANEL, font=("Segoe UI", 14, "bold"), anchor="w", justify="left", wraplength=900)
        self.review_validation.pack(fill="x", pady=(12, 0))
        self.review_diagnostics = ScrolledText(self.p_review, height=5, bg="#0b1220", fg="#fecaca", insertbackground=TEXT, font=("Consolas", 13), state="disabled", wrap="word")
        self.review_diagnostics.pack(fill="x", pady=(8, 0))
        row = tk.Frame(self.p_review, bg=PANEL)
        row.pack(fill="x", pady=(14, 0))
        GuidedButton(row, text="← VOLVER A ARCHIVO", command=lambda: self.show_phase(2), bg="#475569", fg=TEXT, font=("Segoe UI", 14, "bold"), padx=14, pady=10).pack(side="left")
        self.review_hash = tk.Label(row, text="Hash: —", fg=MUTED, bg=PANEL, font=("Consolas", 13), anchor="w")
        self.review_hash.pack(side="left", fill="x", expand=True)
        self.next_review = GuidedButton(row, text="CONTINUAR A ENVÍO →", command=lambda: self.show_phase(4), bg=BLUE, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=15, state="disabled")
        self.next_review.pack(side="right")

    def build_send(self):
        self.p_send = self.panel(self.content)
        self.title(self.p_send, "Paso 4 · Transporte solamente", "Aquí se confirma el procedimiento y se transmite. Abrir el puerto o terminar de escribir bytes no prueba que el control almacenó el programa.")
        config = tk.Frame(self.p_send, bg=PANEL)
        config.pack(fill="x", pady=(0, 14))
        tk.Label(config, text="Puerto detectado:", fg=MUTED, bg=PANEL).pack(side="left")
        self.port_combo = ttk.Combobox(config, textvariable=self.port, width=22, state="readonly")
        self.port_combo.pack(side="left", padx=8)
        self.port_combo.bind("<<ComboboxSelected>>", self.port_changed)
        tk.Button(config, text="Actualizar", command=self.refresh_ports, bg="#243247", fg=TEXT, activebackground="#334155", activeforeground=TEXT, font=("Segoe UI", 13, "bold"), bd=0, padx=12, pady=7, cursor="hand2").pack(side="left")
        tk.Label(config, text="Baudios:", fg=MUTED, bg=PANEL).pack(side="left", padx=(24, 4))
        ttk.Combobox(config, textvariable=self.baud, values=BAUDS, width=10, state="readonly").pack(side="left")
        tk.Label(config, text="Perfil:", fg=MUTED, bg=PANEL).pack(side="left", padx=(24, 4))
        self.protocol_combo = ttk.Combobox(config, textvariable=self.protocol, values=tuple(SERIAL_PROFILES), width=30, state="readonly")
        self.protocol_combo.pack(side="left", padx=4)
        self.protocol_combo.bind("<<ComboboxSelected>>", lambda _event: self.update_serial_profile())
        self.serial_profile_label = tk.Label(self.p_send, text="", fg=CYAN, bg=PANEL, font=("Segoe UI", 13, "bold"), anchor="w")
        self.serial_profile_label.pack(fill="x", pady=(0, 8))
        tuning = tk.Frame(self.p_send, bg=PANEL)
        tuning.pack(fill="x", pady=(2, 6))
        tk.Label(tuning, text="Retardo por bloque (ms):", fg=MUTED, bg=PANEL, font=("Segoe UI", 13, "bold")).pack(side="left")
        delay_combo = ttk.Combobox(tuning, textvariable=self.line_delay_ms, values=(35, 50, 75, 100), width=8, state="readonly")
        delay_combo.pack(side="left", padx=(8, 18))
        delay_combo.bind("<<ComboboxSelected>>", lambda _event: self.update_large_file_hint())
        tk.Label(tuning, text="Memoria CNC disponible (KB):", fg=MUTED, bg=PANEL, font=("Segoe UI", 13, "bold")).pack(side="left")
        memory_entry = tk.Entry(tuning, textvariable=self.memory_kb, width=10, bg="#0b1220", fg=TEXT, insertbackground=TEXT, font=("Consolas", 13))
        memory_entry.pack(side="left", padx=8)
        memory_entry.bind("<KeyRelease>", lambda _event: self.update_large_file_hint())
        self.large_file_hint = tk.Label(self.p_send, text="Selecciona un archivo para calcular tamaño y recomendación.", fg=MUTED, bg=PANEL, font=("Segoe UI", 13, "bold"), anchor="w", justify="left", wraplength=900)
        self.large_file_hint.pack(fill="x", pady=(0, 8))
        self.check_text = tk.Label(self.p_send, text="Paso siguiente: revisa puerto, parámetros y procedimiento aprobado antes de habilitar el envío.", fg="#fde68a", bg=PANEL, font=("Segoe UI", 14, "bold"), wraplength=850, justify="left")
        self.check_text.pack(anchor="w", pady=8)
        self.send_ack = tk.BooleanVar(value=False)
        tk.Checkbutton(self.p_send, text="Confirmo que el control está preparado según el procedimiento aprobado; no iniciaré ciclo ni movimiento desde esta aplicación.", variable=self.send_ack, command=self.update_next, fg=TEXT, bg=PANEL, selectcolor=BG, activebackground=PANEL, activeforeground=TEXT, wraplength=850, justify="left").pack(anchor="w", pady=8)
        self.progress = ttk.Progressbar(self.p_send, maximum=100, style="DCNC.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=18)
        self.transport_stats = tk.Label(self.p_send, text="0 B / 0 B · 0 líneas · velocidad — · restante —", fg=MUTED, bg=PANEL, font=("Consolas", 13), anchor="w")
        self.transport_stats.pack(fill="x", pady=(0, 6))
        self.send_status = tk.Label(self.p_send, text="Esperando confirmación.", fg=MUTED, bg=PANEL, font=("Segoe UI", 14, "bold"), anchor="w")
        self.send_status.pack(fill="x")
        row = tk.Frame(self.p_send, bg=PANEL)
        row.pack(fill="x", pady=(22, 0))
        self.stop_btn = GuidedButton(row, text="DETENER", command=self.stop_send, bg=RED, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=14, state="disabled")
        self.stop_btn.pack(side="left")
        GuidedButton(row, text="← VOLVER A REVISIÓN", command=lambda: self.show_phase(3), bg="#475569", fg=TEXT, font=("Segoe UI", 14, "bold"), padx=14, pady=10).pack(side="left", padx=(14, 0))
        self.send_btn = GuidedButton(row, text="TRANSMITIR TA (NO VERIFICADO)", command=self.start_send, bg=AMBER, fg="#111827", font=("Segoe UI", 18, "bold"), padx=22, pady=15, state="disabled")
        self.send_btn.pack(side="right")
        self.update_serial_profile()

    def selected_serial_profile(self):
        """Devuelve una copia del perfil, nunca una configuración arbitraria."""
        return dict(SERIAL_PROFILES[self.protocol.get()])

    def port_changed(self, _event=None):
        if self.connection_confirmed and self.port.get() != getattr(self, "selected_port", None):
            self.connection_confirmed = False
            self.test_comm_btn.configure(text="PROBAR COMUNICACIÓN", state="normal", bg="#7c3aed", fg=TEXT)
            self.connection_label.configure(text="NO PROBADO", bg="#78350f", fg="#fef3c7")
            self.update_safety_banner()

    def selected_cd_code(self):
        for code, baud in FADAL_BAUD_CODES.items():
            if baud == int(self.baud.get()):
                return code
        return None

    def update_serial_profile(self):
        profile = self.selected_serial_profile()
        code = self.selected_cd_code()
        baud_text = f"CD,{code} = {self.baud.get()} baud" if code else "velocidad no documentada"
        self.serial_profile_label.config(text=f"Perfil validado: {profile['note']} · {baud_text}", fg=CYAN if profile["supported"] else AMBER)
        if hasattr(self, "send_btn"):
            if profile["supported"]:
                label = "TRANSMITIR DNC (NO PERSISTENTE)" if profile["protocol"] == "DNC/PU" else "TRANSMITIR TA (NO VERIFICADO)"
                self.send_btn.config(text=label)
            else:
                self.send_btn.config(text="PERFIL NO IMPLEMENTADO", state="disabled")
        self.update_large_file_hint()
        self.update_next()

    def validate_serial_configuration(self):
        """Rechaza cualquier combinación fuera del perfil Fadal seleccionado."""
        profile = self.selected_serial_profile()
        cd_code = self.selected_cd_code()
        errors = []
        if cd_code is None:
            errors.append("La velocidad no pertenece a la tabla CD documentada.")
        if profile["bytesize"] not in (7, 8):
            errors.append("Bits de datos no válidos.")
        if profile["parity"] not in ("E", "N") or profile["stopbits"] != 1:
            errors.append("Paridad o bits de parada no válidos.")
        if profile["protocol"] == "TA" and not profile["xonxoff"]:
            errors.append("TA requiere XON/XOFF activado según la Sección 14 del manual Fadal.")
        if profile["protocol"] == "DNCX" and (profile["bytesize"], profile["parity"]) != (8, "N"):
            errors.append("DNCX requiere 8N1.")
        if not profile["supported"]:
            errors.append("Este perfil está reservado: su protocolo todavía no está implementado por DCNConect.")
        return profile, cd_code, errors

    def build_verify(self):
        self.p_verify = self.panel(self.content)
        self.title(self.p_verify, "Paso 5 · Verificación independiente", "La transmisión de bytes no demuestra almacenamiento. Primero usa PU en la Fadal para obtener una lectura posterior, guárdala en la Raspberry y después compárala con el original.")
        self.verify_info = tk.Label(self.p_verify, text="Aún no hay una transferencia para verificar.", fg="#fde68a", bg=PANEL, font=("Segoe UI", 14, "bold"), wraplength=900, justify="left")
        self.verify_info.pack(anchor="w", pady=8)
        self.verify_ack = tk.BooleanVar(value=False)
        tk.Checkbutton(self.p_verify, text="Confirmo que el archivo seleccionado abajo proviene de una lectura posterior PU de la Fadal. No declararé recepción verificada usando solamente el fin de la transmisión.", variable=self.verify_ack, fg=TEXT, bg=PANEL, selectcolor=BG, activebackground=PANEL, activeforeground=TEXT, wraplength=900, justify="left").pack(anchor="w", pady=(8, 4))
        self.readback_btn = GuidedButton(self.p_verify, text="IMPORTAR LECTURA POSTERIOR", command=self.choose_readback, bg=BLUE, fg=TEXT, font=("Segoe UI", 18, "bold"), padx=22, pady=15, state="disabled")
        self.readback_btn.pack(anchor="w", pady=(18, 8))
        self.verify_result = tk.Label(self.p_verify, text="Estado: TRANSPORTE NO VERIFICADO", fg="#fde68a", bg=PANEL, font=("Segoe UI", 18, "bold"), anchor="w")
        self.verify_result.pack(fill="x", pady=18)
        self.verify_hashes = tk.Label(self.p_verify, text="Hashes y diagnóstico: —", fg=MUTED, bg=PANEL, font=("Consolas", 13), anchor="w", justify="left", wraplength=900)
        self.verify_hashes.pack(fill="x", pady=(0, 18))
        self.back_btn = GuidedButton(self.p_verify, text="VOLVER A REVISIÓN", command=lambda: self.show_phase(3), bg="#475569", fg=TEXT, font=("Segoe UI", 14, "bold"), padx=14, pady=10)
        self.back_btn.pack(anchor="e")

    def mode_changed(self):
        self.mode.set("HARDWARE")
        self.status.config(text="HARDWARE REAL", bg="#78350f", fg="#fef3c7")
        self.update_safety_banner()
        self.update_next()

    def update_next(self):
        enabled_mode = self.hardware_ack.get()
        self.set_button(self.next_mode, enabled_mode)
        self.set_button(self.next_file, bool(self.file) and enabled_mode)
        self.set_button(self.next_review, bool(self.file) and self.review_valid)
        self.set_button(self.choose_btn, not bool(self.file))
        profile_ok = self.selected_serial_profile()["supported"] if hasattr(self, "protocol") else True
        self.set_button(self.send_btn, enabled_mode and bool(self.file) and profile_ok and self.send_ack.get() and not self.sending and self.port.get() != "Auto")

    def set_button(self, button, enabled):
        button.configure(state="normal" if enabled else "disabled")
        if enabled and self.phase == self.phase_for(button):
            button.start_blink()
        else:
            button.stop_blink()

    def phase_for(self, button):
        mapping = {
            self.next_mode: 1,
            self.choose_btn: 2,
            self.next_file: 2,
            self.next_review: 3,
            self.send_btn: 4,
        }
        if hasattr(self, "readback_btn"):
            mapping[self.readback_btn] = 5
        return mapping.get(button, 0)

    def update_guidance(self):
        messages = {
            1: "AHORA: confirma el procedimiento de hardware. Después pulsa CONTINUAR A ARCHIVO.",
            2: "AHORA: pulsa ABRIR ARCHIVO. Solo se buscará en Descargas, Escritorio, DCNC y unidades USB.",
            3: "AHORA: revisa el archivo. Confirma nombre, tamaño, líneas, delimitadores y SHA-256 antes de continuar.",
            4: "AHORA: confirma puerto USB, baud y perfil TA. Datos: puerto autorizado, CD,# documentado, 7E1 y XON/XOFF activo; después pulsa TRANSMITIR.",
            5: "AHORA: importa la lectura posterior. Datos: archivo leído desde el control mediante PU.",
        }
        self.guidance.config(text=messages[self.phase])

    def show_phase(self, n):
        if n == 4 and not self.hardware_ack.get():
            return
        self.phase = n
        for p in (self.p_mode, self.p_file, self.p_review, self.p_send, self.p_verify):
            p.pack_forget()
        (self.p_mode, self.p_file, self.p_review, self.p_send, self.p_verify)[n - 1].pack(fill="both", expand=True)
        for i, label in enumerate(self.step_labels, 1):
            if i < n:
                label.configure(text=f"✓ {i}. {('Modo', 'Archivo', 'Revisión', 'Envío', 'Verificación')[i - 1]}", fg="#86efac", bg="#14532d")
            elif i == n:
                label.configure(text=f"▶ {i}. {('Modo', 'Archivo', 'Revisión', 'Envío', 'Verificación')[i - 1]}", fg=CYAN, bg="#164e63")
            else:
                label.configure(text=f"{i}. {('Modo', 'Archivo', 'Revisión', 'Envío', 'Verificación')[i - 1]}", fg=MUTED, bg=BG)
        self.update_guidance()
        self.update_next()

    def allowed_file_roots(self):
        """Devuelve únicamente carpetas autorizadas para buscar programas CNC."""
        home = Path.home()
        candidates = [
            home / "Downloads", home / "Descargas", home / "Desktop", home / "Escritorio",
            home / "DCNC", Path("/DCNC"),
        ]
        for parent in (home, home / "Downloads", home / "Descargas", home / "Desktop", home / "Escritorio"):
            if parent.is_dir():
                candidates.extend(p for p in parent.iterdir() if p.is_dir() and p.name.upper() == "DCNC")
        # Montajes habituales de memorias USB en Linux/Raspberry Pi.
        for mount_parent in (Path("/media") / home.name, Path("/run/media") / home.name, Path("/mnt")):
            if mount_parent.is_dir():
                candidates.extend(p for p in mount_parent.iterdir() if p.is_dir())
        # Unidades extraíbles en Windows: se incluyen letras distintas a la del sistema.
        if os.name == "nt":
            system_drive = Path(os.environ.get("SystemDrive", "C:")).drive.upper()
            for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
                drive = Path(f"{letter}:\\")
                if drive.drive.upper() != system_drive and drive.exists():
                    candidates.append(drive)
        result = []
        seen = set()
        for candidate in candidates:
            try:
                resolved = candidate.expanduser().resolve()
                if resolved.is_dir() and resolved not in seen:
                    result.append(resolved)
                    seen.add(resolved)
            except OSError:
                continue
        return result

    @staticmethod
    def _resolve_restricted_path(path, roots):
        """Resuelve symlinks y solo devuelve rutas contenidas en alguna raíz aprobada."""
        try:
            resolved = Path(path).expanduser().resolve(strict=True)
            for root in roots:
                approved = Path(root).expanduser().resolve(strict=True)
                try:
                    resolved.relative_to(approved)
                    return resolved
                except ValueError:
                    continue
        except (OSError, RuntimeError):
            return None
        return None

    @classmethod
    def _restricted_parent(cls, path, roots):
        resolved = cls._resolve_restricted_path(path, roots)
        if resolved is None:
            return None
        for root in roots:
            approved = cls._resolve_restricted_path(root, roots)
            if approved == resolved:
                return None
        return cls._resolve_restricted_path(resolved.parent, roots)

    def choose_restricted_file(self, title):
        """Selector controlado: no permite salir de las carpetas autorizadas."""
        roots = self.allowed_file_roots()
        if not roots:
            messagebox.showerror("Carpetas no encontradas", "No se encontró Descargas, Escritorio, DCNC ni una unidad USB montada.")
            return None
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.geometry("980x620")
        dialog.minsize(760, 480)
        dialog.configure(bg=PANEL)
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="Selecciona un programa CNC", font=("Segoe UI", 20, "bold"), fg=TEXT, bg=PANEL).pack(anchor="w", padx=18, pady=(16, 2))
        tk.Label(dialog, text="Búsqueda limitada a Descargas, Escritorio, DCNC y unidades USB.", font=("Segoe UI", 13, "bold"), fg="#86efac", bg=PANEL).pack(anchor="w", padx=18, pady=(0, 12))
        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18)
        left = tk.Frame(body, bg="#0b1220", padx=10, pady=10)
        left.pack(side="left", fill="y", padx=(0, 12))
        tk.Label(left, text="Ubicaciones autorizadas", fg=CYAN, bg="#0b1220", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        root_list = tk.Listbox(left, width=30, height=20, bg="#0b1220", fg=TEXT, selectbackground=BLUE, font=("Segoe UI", 13), activestyle="none", exportselection=False)
        root_list.pack(fill="y", expand=True, pady=(8, 0))
        right = tk.Frame(body, bg="#0b1220", padx=10, pady=10)
        right.pack(side="left", fill="both", expand=True)
        current_label = tk.Label(right, text="", fg=MUTED, bg="#0b1220", font=("Consolas", 13), anchor="w")
        current_label.pack(fill="x")
        entries = tk.Listbox(right, bg="#0b1220", fg=TEXT, selectbackground=BLUE, font=("Consolas", 13), activestyle="none", exportselection=False)
        entries.pack(fill="both", expand=True, pady=(8, 0))
        selected = {"path": None}
        current = {"path": roots[0]}
        listing = []
        extensions = {".nc", ".cnc", ".tap", ".txt"}

        def render(path):
            path = self._resolve_restricted_path(path, roots)
            if path is None or not path.is_dir():
                return
            current["path"] = path
            current_label.config(text=str(path))
            entries.delete(0, "end")
            listing.clear()
            try:
                children = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
            except OSError as exc:
                messagebox.showerror("No se puede leer", str(exc), parent=dialog)
                return
            parent = self._restricted_parent(path, roots)
            if parent is not None:
                entries.insert("end", "..  (volver a la carpeta autorizada)")
                listing.append(parent)
            for child in children:
                safe_child = self._resolve_restricted_path(child, roots)
                if safe_child is None:
                    continue
                if safe_child.is_dir():
                    entries.insert("end", f"📁 {child.name}")
                    listing.append(safe_child)
                elif safe_child.is_file() and safe_child.suffix.lower() in extensions:
                    entries.insert("end", f"📄 {child.name}")
                    listing.append(safe_child)

        def open_selected(_event=None):
            selection = entries.curselection()
            if not selection:
                return
            item = self._resolve_restricted_path(listing[selection[0]], roots)
            if item is None:
                return
            if item.is_dir():
                render(item)
            elif item.is_file():
                selected["path"] = item
                dialog.destroy()

        def choose_current():
            open_selected()

        for root_path in roots:
            root_list.insert("end", str(root_path))
        root_list.selection_set(0)
        root_list.bind("<<ListboxSelect>>", lambda _event: render(roots[root_list.curselection()[0]]) if root_list.curselection() else None)
        entries.bind("<Double-Button-1>", open_selected)
        render(roots[0])
        actions = tk.Frame(dialog, bg=PANEL)
        actions.pack(fill="x", padx=18, pady=16)
        tk.Button(actions, text="CANCELAR", command=dialog.destroy, bg="#475569", fg=TEXT, font=("Segoe UI", 15, "bold"), bd=0, padx=20, pady=12).pack(side="left")
        tk.Button(actions, text="ELEGIR ARCHIVO", command=choose_current, bg=BLUE, fg=TEXT, font=("Segoe UI", 16, "bold"), bd=0, padx=22, pady=12).pack(side="right")
        dialog.wait_window()
        return selected["path"]

    def choose_file(self):
        path = self.choose_restricted_file("Seleccionar programa CNC")
        if not path:
            return
        self._clear_transmitted_snapshot()
        self.file = Path(path)
        self.readback = None
        try:
            self.reviewed_file_signature = self._file_signature(self.file)
            self.reviewed_raw_sha256 = sha256_file(self.file)
            self.file_info.config(text=f"Seleccionado: {self.file.name}\n{self.file.stat().st_size} bytes · SHA-256: {self.reviewed_raw_sha256[:20]}…", fg="#bbf7d0")
            self.prepare_review()
        except (OSError, UnicodeDecodeError) as exc:
            self.review_valid = False
            self.file_info.config(text=f"No se pudo revisar el archivo: {exc}", fg="#fecaca")
            self.review_validation.config(text="REVISIÓN BLOQUEADA · archivo inaccesible o con formato no válido.", fg="#fecaca")
        self.update_next()
    def prepare_review(self):
        preview_lines = []
        total_lines = 0
        signature_before = self._file_signature(self.file)
        for line in iter_canonical_lines(self.file):
            total_lines += 1
            if len(preview_lines) < 80:
                preview_lines.append(line)
        self.review.configure(state="normal")
        self.review.delete("1.0", "end")
        self.review.insert("end", "\n".join(preview_lines))
        if total_lines > 80:
            self.review.insert("end", f"\n\n… {total_lines - 80} líneas no mostradas")
        self.review.configure(state="disabled")
        self.review_hash.config(text=f"SHA-256 canónico: {canonical_hash(self.file)} · Líneas: {total_lines}")
        errors, warnings = self.analyze_ta_file()
        signature_after = self._file_signature(self.file)
        if signature_before != signature_after or signature_after != self.reviewed_file_signature:
            errors.insert(0, "El archivo cambió durante la revisión. Vuelve a seleccionarlo para revisar una versión estable.")
        self.review_warnings = warnings
        self.review_valid = not errors
        self.review_diagnostics.config(state="normal")
        self.review_diagnostics.delete("1.0", "end")
        if errors:
            report = ["RESULTADO: REVISIÓN BLOQUEADA", "", "ERRORES:"]
            report.extend(f"• {error}" for error in errors)
        else:
            report = ["RESULTADO: REVISIÓN APROBADA", "", "ERRORES: ninguno"]
        report.extend(["", "ADVERTENCIAS:"])
        report.extend(f"• {warning}" for warning in warnings) if warnings else report.append("• ninguna")
        report.extend(["", "La revisión es local; no prueba todavía la recepción en la Fadal."])
        self.review_diagnostics.insert("end", "\n".join(report))
        self.review_diagnostics.config(state="disabled")
        if self.review_valid:
            self.review_validation.config(text=f"REVISIÓN APROBADA · 0 errores · {len(warnings)} advertencias. El archivo puede pasar a envío real.", fg="#86efac")
        else:
            self.review_validation.config(text=f"REVISIÓN BLOQUEADA · {len(errors)} errores · {len(warnings)} advertencias. Corrige el archivo antes de continuar.", fg="#fecaca")
        self.update_large_file_hint()

    @staticmethod
    def _file_signature(path):
        stat = Path(path).stat()
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    def update_large_file_hint(self):
        if not hasattr(self, "large_file_hint") or not self.file:
            return
        size = self.file.stat().st_size
        memory_text = self.memory_kb.get().strip()
        try:
            memory = parse_memory_limit_kb(memory_text)
        except ValueError as exc:
            self.large_file_hint.config(text=str(exc), fg="#fecaca")
            return
        if memory is not None and size > memory and self.protocol.get().startswith("TA"):
            self.large_file_hint.config(text=f"ARCHIVO GRANDE · {size / 1024:.1f} KB supera la memoria indicada ({memory / 1024:.1f} KB). TA será bloqueado; usa DNC si el procedimiento del control lo permite.", fg="#fecaca")
        elif size >= 512 * 1024:
            self.large_file_hint.config(text=f"ARCHIVO GRANDE · {size / 1024:.1f} KB. Se enviará por streaming línea a línea. Recomendación: confirmar memoria o usar DNC.", fg="#fde68a")
        else:
            self.large_file_hint.config(text=f"Tamaño: {size / 1024:.1f} KB. Streaming habilitado · retardo {self.line_delay_ms.get()} ms por bloque.", fg="#86efac")

    def refresh_ports(self):
        ports = []
        if list_ports:
            try:
                ports = sorted(p.device for p in list_ports.comports())
            except Exception:
                ports = []
        self.port_combo["values"] = ["Auto"] + ports
        if self.port.get() not in self.port_combo["values"]:
            self.port.set("Auto")
        self.update_safety_banner()
        self.update_next()

    def validate_ta_file(self):
        """Devuelve solo errores bloqueantes para impedir un envío inválido."""
        errors, _warnings = self.analyze_ta_file()
        return errors

    def analyze_ta_file(self):
        """Analiza la estructura y sintaxis básica documentada para entrada TA."""
        errors = []
        warnings = []
        line_count = 0
        first_line = None
        last_line = None
        program_line = None
        has_end_code = False
        try:
            stream = iter_canonical_lines(self.file)
            for line in stream:
                line_count += 1
                if first_line is None:
                    first_line = line
                last_line = line
                if line_count == 2:
                    program_line = line
                if re.search(r"\bM(?:2|30)\b", line, re.IGNORECASE):
                    has_end_code = True
                if "\t" in line:
                    errors.append(f"Línea {line_count}: contiene tabulador; elimínalo para la comunicación serial.")
                if any(ord(char) < 32 and char not in ("\t",) for char in line):
                    errors.append(f"Línea {line_count}: contiene un carácter de control no permitido.")
                if line != line.upper() and line_count not in (1,):
                    warnings.append(f"Línea {line_count}: contiene minúsculas; revisa que el control espere palabras en mayúsculas.")
                if line.count("(") != line.count(")"):
                    errors.append(f"Línea {line_count}: comentario entre paréntesis sin cerrar o con paréntesis desbalanceados.")
                code = re.sub(r"\([^\r\n]*\)", " ", line)
                for address, value in re.findall(r"([A-Z])([+-]?(?:\d+(?:\.\d*)?|\.\d+))?", code.upper()):
                    if not value and address in "GMXYZABFSTRQIJKNOPLE":
                        errors.append(f"Línea {line_count}: falta el valor numérico después de {address}.")
                for letter, value in re.findall(r"\b([GM])(\d+(?:\.\d+)?)\b", code.upper()):
                    numeric = value.rstrip("0").rstrip(".") if "." in value else value
                    if letter == "G" and numeric not in {"0", "00", "1", "2", "3", "4", "5", "8", "9", "10", "17", "18", "19", "28", "29", "40", "41", "42", "43", "44", "45", "46", "47", "48", "49", "50", "51", "52", "53", "54", "55", "56", "57", "58", "59", "60", "61", "62", "63", "64", "65", "66", "67", "68", "69", "70", "71", "80", "81", "82", "83", "84", "85", "86", "87", "88", "89", "90", "91", "91.1", "91.2", "92", "93", "94", "94.1", "95", "95.1", "96", "95.1", "96", "97", "98", "99"}:
                        warnings.append(f"Línea {line_count}: código G{value} no está en el catálogo básico cargado; verificar en el manual antes de transmitir.")
                    if letter == "M" and not 0 <= int(float(value)) <= 99:
                        errors.append(f"Línea {line_count}: código M{value} fuera del rango 0-99.")
        except UnicodeDecodeError as exc:
            return [f"Línea {line_count + 1}: carácter no ASCII en la posición {exc.start}."], []
        except OSError as exc:
            return [f"No se puede leer el archivo: {exc}"], []

        if not line_count:
            return ["Archivo vacío: no hay bloques para revisar."], []
        if first_line != "%":
            errors.append(f"Línea 1: se esperaba exactamente %, encontrado: {first_line!r}.")
        if last_line != "%":
            errors.append(f"Línea {line_count}: se esperaba exactamente % como cierre, encontrado: {last_line!r}.")
        if line_count >= 2 and first_line == "%":
            if not re.match(r"^\s*(?:N\d+(?:\.\d+)?\s*)?O\d{1,4}(?:\s*\([^\r\n]*\))?\s*$", program_line, re.IGNORECASE):
                errors.append(f"Línea 2: se esperaba el primer bloque con O seguido de 1 a 4 dígitos y comentario opcional; encontrado: {program_line!r}.")
        if line_count >= 3 and last_line == "%" and not has_end_code:
            errors.append(f"Líneas 2-{line_count - 1}: falta M2 o M30 antes del delimitador final %.")
        return errors, warnings

    def start_send(self):
        if self.sending or not self.file:
            return
        if not self.hardware_ack.get() or not self.send_ack.get():
            return
        if not self.review_valid or not self.reviewed_raw_sha256:
            messagebox.showerror("Revisión requerida", "No se inicia la transmisión: primero selecciona y revisa un archivo válido.")
            return
        profile, cd_code, errors = self.validate_serial_configuration()
        if errors:
            messagebox.showerror(
                "Configuración Fadal rechazada",
                "No se inicia la transmisión:\n\n- " + "\n- ".join(errors) +
                f"\n\nPerfil: {self.protocol.get()}\nVelocidad: {self.baud.get()} baud (CD,{cd_code or '?'})"
            )
            self.audit("SERIAL_CONFIGURATION_REJECTED", "; ".join(errors), profile=self.protocol.get(), baud=self.baud.get(), cd_code=cd_code)
            return
        if profile["protocol"] == "TA":
            try:
                memory_bytes = parse_memory_limit_kb(self.memory_kb.get())
            except ValueError as exc:
                messagebox.showerror("Memoria inválida", str(exc))
                return
            if memory_bytes is not None and self.file.stat().st_size > memory_bytes:
                messagebox.showerror("Programa demasiado grande para TA", "El archivo supera la memoria CNC indicada. Selecciona DNC solo si el procedimiento del control lo permite.")
                self.audit("MEMORY_PREFLIGHT_REJECTED", "Archivo mayor que memoria declarada", file=str(self.file), memory_kb=self.memory_kb.get())
                return
        if not serial:
            messagebox.showerror("Dependencia faltante", "pyserial no está instalado. No se inicia ningún envío.")
            return
        selected = self.port.get()
        if selected == "Auto":
            messagebox.showerror("Puerto no seleccionado", "Selecciona manualmente el puerto USB autorizado.")
            return
        try:
            current_ports = [p.device for p in list_ports.comports()] if list_ports else []
        except Exception as exc:
            messagebox.showerror("No se pudo consultar el puerto", str(exc))
            return
        if selected not in current_ports:
            messagebox.showerror("Puerto no disponible", "El puerto seleccionado ya no está presente.")
            return

        self.sending = True
        self.stop_flag = False
        self.cancel_event.clear()
        self.flow_monitor_stop.clear()
        with self.flow_condition:
            self.flow_paused = False
            self.flow_error = None
        self.transport_protocol = profile["protocol"]
        self.transport_delay_ms = int(self.line_delay_ms.get())
        self.transport_port = selected
        self.transport_baud = int(self.baud.get())
        self.transport_profile = profile
        self.total_lines = 0
        self.total_bytes = 0
        self.bytes_sent = 0
        self.lines_sent = 0
        self.transport_started_at = None
        self.progress["value"] = 0
        self.transport_stats.configure(text="Preparando una copia verificada · memoria acotada · puerto todavía cerrado")
        self.stop_btn.configure(state="normal")
        self.send_btn.configure(state="disabled")
        self.send_status.configure(text="PREPARANDO ARCHIVO · verificando que coincida con la revisión; aún no se abre el puerto.", fg="#fde68a")
        self.update_next()
        self.audit(
            "TRANSMISSION_PREPARING",
            "Preparación de copia exacta revisada; el puerto permanece cerrado hasta validar el contenido",
            file=str(self.file), mode=self.mode.get(), profile=self.protocol.get(), baud=self.transport_baud,
            cd_code=cd_code, bytesize=profile["bytesize"], parity=profile["parity"],
            stopbits=profile["stopbits"], xonxoff=profile["xonxoff"], reviewed_sha256=self.reviewed_raw_sha256,
        )
        threading.Thread(target=self.send_worker, daemon=True, name="DCNConect-serial-transfer").start()
    def wait_for_initial_xon(self):
        """Espera la autorización XON/DC1 que precede al TA según el manual."""
        if not self.port_obj:
            raise RuntimeError("El puerto serial no está abierto.")
        deadline = time.monotonic() + XON_TIMEOUT
        while time.monotonic() < deadline:
            if self.stop_flag:
                raise InterruptedError("Transporte cancelado mientras se esperaba XON/DC1.")
            data = self.port_obj.read(1)
            if not data:
                continue
            for byte in data:
                if byte == XON:
                    self.audit("TA_XON_RECEIVED", "Fadal autorizó el inicio del transporte")
                    self.audit("TA_XONXOFF_ENABLED", "XON/XOFF gestionado explícitamente después del XON inicial")
                    return True
                if byte == XOFF:
                    continue
        raise TimeoutError(f"No se recibió XON/DC1 de la Fadal en {XON_TIMEOUT:.0f} segundos.")

    def start_flow_monitor(self):
        self.flow_monitor_stop.clear()
        with self.flow_condition:
            self.flow_paused = False
            self.flow_error = None
        self.flow_monitor_thread = threading.Thread(target=self.flow_monitor_worker, daemon=True, name="DCNConect-xonxoff-monitor")
        self.flow_monitor_thread.start()
    def flow_monitor_worker(self):
        """Lee XON/XOFF y comunica cualquier fallo al emisor; no falla en silencio."""
        while not self.flow_monitor_stop.is_set() and self.port_obj:
            try:
                data = self.port_obj.read(1)
            except Exception as exc:
                error = f"Falló la lectura de control XON/XOFF: {type(exc).__name__}: {exc}"
                with self.flow_condition:
                    self.flow_error = error
                    self.flow_condition.notify_all()
                self._queue_transport_status("ERROR DE COMUNICACIÓN · " + error, "#fecaca")
                return
            if not data:
                continue
            for byte in data:
                if byte == XOFF:
                    with self.flow_condition:
                        self.flow_paused = True
                        self.flow_condition.notify_all()
                    self.audit("FLOW_PAUSED_XOFF", "La Fadal pidió pausar el flujo")
                    self._queue_transport_status("TRANSPORTE PAUSADO · se recibió XOFF", "#fde68a")
                elif byte == XON:
                    was_paused = False
                    with self.flow_condition:
                        was_paused = self.flow_paused
                        self.flow_paused = False
                        self.flow_condition.notify_all()
                    if was_paused:
                        self.audit("FLOW_RESUMED_XON", "La Fadal autorizó reanudar el flujo")
                        self._queue_transport_status("TRANSPORTE EN CURSO · XON recibido", "#86efac")

    def _queue_transport_status(self, text, foreground):
        if self.closing:
            return
        try:
            self.root.after(0, lambda: self.send_status.configure(text=text, fg=foreground) if not self.closing else None)
        except tk.TclError:
            pass
    def wait_for_flow_resume(self):
        deadline = time.monotonic() + FLOW_RESUME_TIMEOUT
        with self.flow_condition:
            while True:
                if self.stop_flag:
                    raise InterruptedError("Transporte cancelado mientras esperaba XON.")
                if self.flow_error:
                    raise RuntimeError(self.flow_error)
                if not self.flow_paused:
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"No se recibió XON para reanudar en {FLOW_RESUME_TIMEOUT:.0f} segundos.")
                self.flow_condition.wait(timeout=min(0.25, remaining))

    def wait_transport_delay(self, seconds):
        if self.cancel_event.wait(seconds) or self.stop_flag:
            raise InterruptedError("Transporte cancelado; no se enviarán más bloques.")
    def format_bytes(value):
        units = ("B", "KB", "MB", "GB")
        amount = float(value)
        for unit in units:
            if amount < 1024 or unit == units[-1]:
                return f"{amount:.1f} {unit}"
            amount /= 1024

    def update_transport_stats(self):
        elapsed = max(0.001, time.monotonic() - (self.transport_started_at or time.monotonic()))
        speed = self.bytes_sent / elapsed
        remaining = (self.total_bytes - self.bytes_sent) / speed if speed > 0 else 0
        progress = (self.bytes_sent * 100 / self.total_bytes) if self.total_bytes else 0
        self.progress.configure(value=progress)
        self.transport_stats.configure(text=f"{self.format_bytes(self.bytes_sent)} / {self.format_bytes(self.total_bytes)} · {self.lines_sent}/{self.total_lines} líneas · {self.format_bytes(speed)}/s · restante {remaining:.0f}s")

    def send_worker(self):
        """Prepara una copia íntegra antes del puerto y transmite con progreso coalescido."""
        snapshot = None
        completed = False
        final_text = "ERROR DE TRANSPORTE · resultado no verificado."
        monitor_thread = None
        try:
            snapshot = create_verified_snapshot(
                self.file,
                self.reviewed_raw_sha256,
                DATA,
                cancel_check=lambda: self.stop_flag,
            )
            self.send_snapshot = snapshot
            self.total_lines = 0
            self.total_bytes = 0
            for source_line in iter_canonical_lines(snapshot):
                if self.stop_flag:
                    raise InterruptedError("Preparación cancelada antes de abrir el puerto.")
                self.total_lines += 1
                self.total_bytes += len((source_line + "\r").encode("ascii"))
            if not self.total_lines:
                raise ValueError("El archivo revisado está vacío.")
            if self.stop_flag:
                raise InterruptedError("Preparación cancelada antes de abrir el puerto.")

            self.transport_started_at = time.monotonic()
            self._queue_transport_status("COPIA VERIFICADA · esperando XON/DC1; el envío aún no está confirmado.", "#fde68a")
            try:
                ports = [p.device for p in list_ports.comports()] if list_ports else []
            except Exception as exc:
                raise RuntimeError(f"No se pudo volver a comprobar el puerto: {exc}") from exc
            if self.transport_port not in ports:
                raise RuntimeError("El puerto seleccionado ya no está presente.")
            if self.stop_flag:
                raise InterruptedError("Preparación cancelada antes de abrir el puerto.")

            profile = self.transport_profile
            bytesize = serial.SEVENBITS if profile["bytesize"] == 7 else serial.EIGHTBITS
            parity = serial.PARITY_EVEN if profile["parity"] == "E" else serial.PARITY_NONE
            self.port_obj = serial.Serial(
                self.transport_port,
                self.transport_baud,
                bytesize=bytesize,
                parity=parity,
                stopbits=serial.STOPBITS_ONE,
                # DCNConect lee manualmente el XON inicial y los cambios XON/XOFF.
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
                timeout=0.2,
                write_timeout=2,
            )
            self.root.after(0, self._transport_port_opened)
            self.wait_for_initial_xon()
            self.start_flow_monitor()
            monitor_thread = self.flow_monitor_thread
            self._queue_transport_status("TRANSPORTE EN CURSO · XON/XOFF activo · recepción aún no verificada.", "#fde68a")

            last_ui_update = 0.0
            for line in iter_canonical_lines(snapshot):
                if self.stop_flag:
                    raise InterruptedError("Transporte cancelado por el operador.")
                if self.flow_error:
                    raise RuntimeError(self.flow_error)
                self.wait_for_flow_resume()
                data = (line + "\r").encode("ascii", errors="strict")
                written = self.port_obj.write(data)
                accepted = written if isinstance(written, int) and 0 <= written <= len(data) else 0
                self.bytes_sent += accepted
                if accepted != len(data):
                    raise IOError(f"Escritura incompleta del bloque {self.lines_sent + 1}: {written!r}/{len(data)} bytes.")
                self.lines_sent += 1
                now = time.monotonic()
                if now - last_ui_update >= 0.25:
                    last_ui_update = now
                    if not self.closing:
                        try:
                            self.root.after(0, self.update_transport_stats)
                        except tk.TclError:
                            pass
                self.wait_transport_delay(max(PAUSE, self.transport_delay_ms / 1000))

            if self.stop_flag:
                raise InterruptedError("Cancelación solicitada al terminar el último bloque.")
            if self.flow_error:
                raise RuntimeError(self.flow_error)
            final_text = "DNC COMPLETADO · integridad persistente no verificable" if self.transport_protocol == "DNC/PU" else "TRANSPORTE COMPLETADO · recepción no verificada"
            completed = True
        except InterruptedError as exc:
            final_text = f"DETENIDO · {exc} Bytes contabilizados localmente: {self.bytes_sent}/{self.total_bytes}; inicia desde el principio para reintentar."
        except Exception as exc:
            final_text = f"ERROR DE TRANSPORTE · {type(exc).__name__}: {exc} Bytes contabilizados localmente: {self.bytes_sent}/{self.total_bytes}; resultado no verificado."
        finally:
            self.flow_monitor_stop.set()
            with self.flow_condition:
                self.flow_condition.notify_all()
            if monitor_thread and monitor_thread.is_alive():
                monitor_thread.join(timeout=1.0)
            if self.port_obj:
                try:
                    self.port_obj.close()
                except Exception:
                    pass
                self.port_obj = None
            if snapshot and completed:
                # La primera copia terminada queda como referencia estable para todos
                # los intentos de lectura; una retransmisión del mismo archivo revisado
                # no sustituye ni altera esa referencia.
                if self.transmitted_snapshot is None:
                    self.transmitted_snapshot = snapshot
                    snapshot = None
            if snapshot:
                try:
                    snapshot.unlink(missing_ok=True)
                except OSError:
                    pass
            self.send_snapshot = None
            try:
                self.root.after(0, lambda text=final_text, result=completed: self.finish_send(text, result))
            except tk.TclError:
                pass

    def _transport_port_opened(self):
        if not self.closing:
            self.transport_stats.configure(
                text=f"0 B / {self.format_bytes(self.total_bytes)} · 0/{self.total_lines} bloques · esperando autorización XON/DC1"
            )
            self.send_status.configure(text="PUERTO ABIERTO · esperando XON/DC1; aún no se han enviado bloques.", fg="#fde68a")
    def finish_send(self, text, completed):
        self.sending = False
        self.stop_btn.configure(state="disabled")
        self.send_status.configure(text=text, fg="#bbf7d0" if completed else "#fecaca")
        self.send_btn.configure(state="disabled")
        self.readback_btn.configure(state="normal" if completed else "disabled")
        self.audit(
            "TRANSPORT_COMPLETED" if completed else "TRANSPORT_FAILED",
            text,
            file=str(self.file),
            bytes_accounted_locally=self.bytes_sent,
            total_bytes=self.total_bytes,
            lines_sent=self.lines_sent,
            total_lines=self.total_lines,
            verified=False,
        )
        if completed and getattr(self, "transport_protocol", "TA") == "DNC/PU":
            self.readback_btn.configure(state="disabled")
            self.verify_info.config(text="El flujo DNC terminó. El programa no se considera almacenado y no existe verificación persistente mediante PU.")
            self.verify_result.config(text="ESTADO: DNC COMPLETADO · NO PERSISTENTE", fg="#fde68a")
        else:
            self.verify_info.config(text="Transporte terminado. Importa ahora la lectura posterior del programa almacenado para comparar contenido.")
        if self.closing:
            self._poll_close_when_idle()
        else:
            self.show_phase(5)

    def stop_send(self):
        if not self.sending:
            return
        self.stop_flag = True
        self.cancel_event.set()
        self.flow_monitor_stop.set()
        with self.flow_condition:
            self.flow_condition.notify_all()
        port_obj = self.port_obj
        if port_obj is not None:
            try:
                port_obj.close()
            except Exception:
                pass
        self.send_status.configure(text="DETENCIÓN SOLICITADA · se dejarán de iniciar bloques; los bytes ya entregados no se pueden retirar.", fg="#fde68a")
    def choose_readback(self):
        if not self.verify_ack.get():
            messagebox.showwarning("Confirmación requerida", "Confirma primero que el archivo proviene de una lectura PU posterior en la Fadal.")
            return
        path = self.choose_restricted_file("Seleccionar lectura posterior desde la Fadal")
        if not path:
            return
        self.readback = Path(path)
        verification_source = self.transmitted_snapshot or self.file
        try:
            expected = canonical_hash(verification_source)
            actual = canonical_hash(self.readback)
            expected_count = 0
            actual_count = 0
            first_difference = None
            expected_iter = iter_canonical_lines(verification_source)
            actual_iter = iter_canonical_lines(self.readback)
            sentinel = object()
            while True:
                original_line = next(expected_iter, sentinel)
                readback_line = next(actual_iter, sentinel)
                if original_line is sentinel and readback_line is sentinel:
                    break
                expected_count += original_line is not sentinel
                actual_count += readback_line is not sentinel
                if first_difference is None and original_line != readback_line:
                    first_difference = f"línea {max(expected_count, actual_count)}: original={original_line!r} · lectura={readback_line!r}"
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            self.verify_result.config(text="ESTADO: LECTURA POSTERIOR INVÁLIDA · NO EJECUTAR", fg="#fecaca")
            self.verify_info.config(text=f"No se pudo leer o interpretar el archivo seleccionado: {exc}")
            self.verify_hashes.config(text="Hashes y diagnóstico: no disponibles")
            self.audit("READBACK_INVALID", str(exc), source=str(verification_source), readback=str(self.readback))
            return
        self.verify_hashes.config(text=f"SHA-256 canónico original: {expected}\nSHA-256 canónico lectura:  {actual}\nLíneas original/lectura: {expected_count}/{actual_count}\nDiagnóstico: {first_difference or 'sin diferencias'}")
        if expected == actual:
            self.verify_result.config(text="ESTADO: PROGRAMA VERIFICADO · lectura posterior idéntica", fg="#86efac")
            self.verify_info.config(text="Coincidencia confirmada por comparación canónica de la lectura posterior PU. Esta es la evidencia de recepción/almacenamiento disponible para este flujo.")
            state = "VERIFIED"
        else:
            self.verify_result.config(text="ESTADO: NO COINCIDE · NO EJECUTAR", fg="#fecaca")
            self.verify_info.config(text="La lectura posterior no coincide. No ejecutes el programa; revisa el diagnóstico y vuelve a leerlo desde la Fadal.")
            state = "READBACK_MISMATCH"
        self.audit(state, "Comparación de lectura posterior", source=str(verification_source), readback=str(self.readback), expected=expected, actual=actual)

    def _clear_transmitted_snapshot(self):
        snapshot = getattr(self, "transmitted_snapshot", None)
        if snapshot:
            try:
                Path(snapshot).unlink(missing_ok=True)
            except OSError:
                pass
        self.transmitted_snapshot = None

    def close(self):
        if self.closing:
            return
        if self.sending and not messagebox.askyesno("Transporte activo", "¿Solicitar la detención y esperar a que el transporte cierre el puerto? El resultado será parcial y no verificado."):
            return
        self.closing = True
        if not self.sending:
            self._clear_transmitted_snapshot()
        if self.sending:
            self.stop_send()
        if self.probing_connection:
            self._poll_close_when_idle()
            return
        if self.sending:
            self._poll_close_when_idle()
            return
        self.root.destroy()

    def _poll_close_when_idle(self):
        if self.sending or self.probing_connection:
            try:
                self.root.after(100, self._poll_close_when_idle)
            except tk.TclError:
                pass
            return
        self._clear_transmitted_snapshot()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
