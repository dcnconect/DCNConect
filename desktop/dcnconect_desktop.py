#!/usr/bin/env python3
"""
DCNConect Desktop - envío RS-232 para Fadal VMC 4020 / control 88HS.

Requiere Python 3.10+, Tkinter y pyserial. Ejecuta con `python dcnconect_desktop.py`;
`--self-test` comprueba imports y funciones puras sin GUI ni hardware.
"""

from __future__ import annotations

import json
import hashlib
import os
import queue
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # la GUI arranca igual y avisa al conectar
    serial = None
    list_ports = None

APP_NAME = "DCNConect"
APP_TITLE = "DCNConect Desktop · Fadal VMC 4020 / 88HS"
APP_VERSION = "1.0.3"

XON = 0x11
XOFF = 0x13
ALLOWED_BAUDS = (2400, 4800, 9600, 19200, 38400)
MAX_BLOCK_LINES = 1
MIN_BLOCK_DELAY_MS = 5
MAX_PROGRAM_BYTES = 16 * 1024 * 1024
MAX_PROGRAM_LINES = 250_000

EOLS = {"crlf": "\r\n", "lf": "\n", "cr": "\r"}

SERIAL_HELP = (
    "Falta pyserial, el modulo que habla con el puerto serie.\n\n"
    "Instalalo con:\n"
    "  Windows:      py -m pip install pyserial\n"
    "  Linux:        pip install pyserial\n"
    "  Raspberry Pi: sudo apt install python3-serial"
)


# --------------------------------------------------------------------------
# Resolución de rutas de la aplicación de escritorio
# --------------------------------------------------------------------------


@dataclass
class AppPaths:
    base_dir: Path
    resources_dir: Path
    logs_dir: Path
    config_dir: Path
    config_file: Path
    send_log: Path
    monitor_log: Path


def _ensure_writable_dir(candidates: list[Path]) -> Path:
    """Devuelve la primera carpeta en la que se pueda crear y escribir."""
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            fd, probe_name = tempfile.mkstemp(prefix=".write_test-", dir=candidate)
            os.close(fd)
            Path(probe_name).unlink(missing_ok=True)
            return candidate
        except OSError:
            continue
    fallback = Path(tempfile.gettempdir()) / "dcnconect-desktop"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def resolve_app_paths() -> AppPaths:
    """Resuelve rutas de usuario para la aplicación de escritorio."""
    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent

    resources_dir = Path(getattr(sys, "_MEIPASS", base_dir))
    home = Path.home()

    if sys.platform.startswith("win"):
        local_app = os.environ.get("LOCALAPPDATA")
        roaming_app = os.environ.get("APPDATA")
        log_candidates = [
            *( [Path(local_app) / "dcnconect-desktop" / "logs"] if local_app else [] ),
            home / ".dcnconect-desktop" / "logs",
        ]
        cfg_candidates = [
            *( [Path(roaming_app) / "dcnconect-desktop"] if roaming_app else [] ),
            *( [Path(local_app) / "dcnconect-desktop"] if local_app else [] ),
            home / ".dcnconect-desktop",
        ]
    else:
        xdg_state = os.environ.get("XDG_STATE_HOME")
        xdg_config = os.environ.get("XDG_CONFIG_HOME")
        log_candidates = [
            *( [Path(xdg_state) / "dcnconect-desktop" / "logs"] if xdg_state else [] ),
            home / ".local" / "state" / "dcnconect-desktop" / "logs",
            home / ".dcnconect-desktop" / "logs",
        ]
        cfg_candidates = [
            *( [Path(xdg_config) / "dcnconect-desktop"] if xdg_config else [] ),
            home / ".config" / "dcnconect-desktop",
            home / ".dcnconect-desktop",
        ]

    logs_dir = _ensure_writable_dir(log_candidates)
    config_dir = _ensure_writable_dir(cfg_candidates)
    return AppPaths(
        base_dir=base_dir,
        resources_dir=resources_dir,
        logs_dir=logs_dir,
        config_dir=config_dir,
        config_file=config_dir / "config.json",
        send_log=logs_dir / "dcnconect_envio.log",
        monitor_log=logs_dir / "dcnconect_monitor.log",
    )


def load_config(paths: AppPaths) -> dict:
    try:
        if paths.config_file.is_file():
            data = json.loads(paths.config_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_config(paths: AppPaths, data: dict) -> None:
    tmp_name = None
    try:
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=paths.config_dir,
                                         prefix="config-", suffix=".tmp", delete=False) as tmp:
            tmp_name = tmp.name
            json.dump(data, tmp, indent=2, ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, paths.config_file)
    except OSError:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Programa y reglas del control
# --------------------------------------------------------------------------


@dataclass
class Program:
    name: str
    lines: list[str]
    blocks: list[str]
    total_chars: int
    warnings: list[str]
    resolved_path: str = ""
    sha256: str = ""
    config_key: str = ""
    tx_sha256: str = ""


def fadal_rules(lines: list[str]) -> list[tuple[bool, str]]:
    """Preflight básico; no garantiza aceptación ni seguridad del programa en CNC."""
    first = lines[0].strip() if lines else ""
    last = lines[-1].strip() if lines else ""
    code_lines = [strip_gcode_comments(line).strip() for line in lines]
    body = [line for line in code_lines if line and line != "%"]
    o_line = body[0] if body else ""
    tail = " ".join(body[-3:]).upper()
    outside = code_lines
    return [
        (first == "%", "% al inicio"),
        (last == "%", "% al final"),
        (bool(re.match(r"^O\d{1,4}\b", o_line)), "linea O####"),
        (bool(re.search(r"\bM\s*(30|02|2)\b", tail)), "M30 / M02"),
        (not any(re.search(r"[a-z]", line) for line in outside), "solo mayusculas"),
        (not any("\t" in line for line in lines), "sin tabuladores"),
        (not any(re.search(r"[^\x20-\x7e\t]", line) for line in lines), "solo ASCII"),
        (not any(len(line) > 255 for line in lines), "bloques <= 255"),
    ]


def strip_gcode_comments(line: str) -> str:
    """Elimina comentarios entre paréntesis y desde ; hasta fin de línea."""
    return re.sub(r"\([^)]*\)", "", line).split(";", 1)[0]


def read_lines(text: str, keep_empty: bool) -> list[str]:
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if not keep_empty:
        lines = [line for line in lines if line.strip()]
    return lines


def config_fingerprint(args: dict) -> str:
    relevant = {key: args.get(key) for key in (
        "port", "baud", "bytesize", "parity", "stopbits", "flow", "block_lines",
        "block_delay", "xon_timeout",
    )}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode("utf-8")).hexdigest()


def load_program(path: Path, keep_empty: bool, config: dict | None = None) -> Program:
    resolved = path.expanduser().resolve(strict=True)
    if resolved.stat().st_size > MAX_PROGRAM_BYTES:
        raise ValueError(f"El archivo supera el límite de seguridad de {MAX_PROGRAM_BYTES // (1024 * 1024)} MiB.")
    raw = resolved.read_bytes()
    if len(raw) > MAX_PROGRAM_BYTES:
        raise ValueError(f"El archivo supera el límite de seguridad de {MAX_PROGRAM_BYTES // (1024 * 1024)} MiB.")
    digest = hashlib.sha256(raw).hexdigest()
    line_breaks = raw.count(b"\n") + raw.count(b"\r") - raw.count(b"\r\n")
    line_count = line_breaks + (1 if raw and not raw.endswith((b"\n", b"\r")) else 0)
    if line_count > MAX_PROGRAM_LINES:
        raise ValueError(f"El archivo supera el límite de {MAX_PROGRAM_LINES:,} líneas.")
    try:
        text = raw.decode("ascii", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"El archivo contiene datos no ASCII (byte {exc.start}); no se enviará.") from exc
    bad_control = next(
        ((index, byte) for index, byte in enumerate(raw)
         if byte not in (0x0A, 0x0D) and not 0x20 <= byte <= 0x7E),
        None,
    )
    if bad_control is not None:
        offset, byte = bad_control
        raise ValueError(
            f"El archivo contiene un carácter de control 0x{byte:02x} en el byte {offset}; "
            "se bloquea para evitar alterar XON/XOFF u otros datos serie."
        )
    del raw
    lines = text.splitlines()
    del text
    too_long = next((i + 1 for i, line in enumerate(lines) if len(line) > 255), None)
    if too_long is not None:
        raise ValueError(f"La línea {too_long} supera 255 caracteres; no se enviará.")
    while lines and not lines[-1].strip():
        lines.pop()
    if not keep_empty:
        lines[:] = [line for line in lines if line.strip()]
    if not lines:
        raise ValueError(f"El archivo {path.name} no tiene lineas de programa.")

    warnings: list[str] = []
    tail = "\n".join(strip_gcode_comments(line) for line in lines[-25:]).upper()
    if not re.search(r"\bM\s*(?:30|02|2)\b", tail):
        warnings.append("No se encontro M30 / M02 al final del programa.")

    return Program(name=resolved.name, lines=lines, blocks=[], total_chars=0, warnings=warnings,
                   resolved_path=str(resolved), sha256=digest,
                   config_key=config_fingerprint(config) if config is not None else "")


def build_blocks(lines: list[str], eol: str, block_lines: int) -> tuple[list[str], int]:
    blocks: list[str] = []
    for index in range(0, len(lines), block_lines):
        chunk = lines[index:index + block_lines]
        blocks.append("".join(line + eol for line in chunk))
    return blocks, sum(len(block) for block in blocks)


def transmitted_sha256(blocks: list[str]) -> str:
    """Hash exacto de los bytes ASCII que send_program entrega al puerto."""
    digest = hashlib.sha256()
    for block in blocks:
        digest.update(block.encode("ascii", errors="strict"))
    return digest.hexdigest()


def analysis_is_current(program: Program, path: Path, config: dict) -> bool:
    """Relee el archivo y exige coincidencia de ruta resuelta, SHA-256 y parámetros."""
    try:
        current = load_program(path, keep_empty=False, config=config)
    except (OSError, ValueError):
        return False
    return (program.resolved_path == current.resolved_path
            and program.sha256 == current.sha256
            and program.config_key == config_fingerprint(config))


def estimate_seconds(baud: int, bytesize: int, parity: str, stopbits: float,
                     total_chars: int, blocks: int, block_delay_ms: int) -> float:
    bits = 1.0 + float(bytesize) + (0.0 if parity == "N" else 1.0) + float(stopbits)
    return (total_chars * bits) / max(1, baud) + blocks * (block_delay_ms / 1000.0)


def clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def outcome_status(outcome: str, log_path: str) -> str:
    labels = {"complete": "Completo (escritura local)", "stopped": "Detenido", "error": "Error"}
    return f"{labels.get(outcome, 'Error')}. Registro: {log_path}"


# --------------------------------------------------------------------------
# Enlace serie con lector en segundo plano
# --------------------------------------------------------------------------


class UiConsole:
    """Puente entre el hilo de envio y la ventana (nada de tocar Tk desde otro hilo)."""

    def __init__(self, events: "queue.Queue[tuple]") -> None:
        self.events = events
        self.quiet = False
        self.progress_cb = None

    def _post(self, event: tuple) -> None:
        try:
            self.events.put_nowait(event)
        except queue.Full:
            try:
                self.events.get_nowait()
                self.events.put_nowait(event)
            except (queue.Empty, queue.Full):
                pass

    def say(self, text: str) -> None:
        self._post(("log", text.strip()))

    def machine(self, text: str) -> None:
        self._post(("rx", text))

    def progress(self, done_chars: int, total_chars: int, blocks: int, total_blocks: int,
                 lines: int, total_lines: int, elapsed: float) -> None:
        fraction = done_chars / total_chars if total_chars else 0.0
        eta = (elapsed / fraction - elapsed) if fraction > 0 else 0.0
        self._post(("progress", fraction, blocks, total_blocks, lines, total_lines, elapsed, eta))

    def end_progress(self) -> None:
        self._post(("progress_end",))


class Link:
    def __init__(self, ser, console: UiConsole, log_path: Path | None) -> None:
        self.ser = ser
        self.console = console
        self.log_path = log_path
        self.log_file = None
        if log_path:
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                self.log_file = log_path.open("w", encoding="utf-8")
            except OSError as exc:
                self.console.say(f"Aviso: no se pudo abrir el archivo de log ({exc}).")
        self.xoff = False
        self.saw_xon = False
        self.paused = False
        self.stopped = False
        self.stop_reason = ""
        self.rx_bytes = 0
        self.tx_bytes = 0
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, name="rx", daemon=True)

    def log(self, kind: str, text: str) -> None:
        stamp = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        with self._lock:
            if not self.log_file:
                return
            self.log_file.write(f"{stamp} {kind:<3} {text}\n")
            self.log_file.flush()

    def _close_log_file(self) -> None:
        with self._lock:
            if self.log_file:
                self.log_file.close()
                self.log_file = None

    def request_stop(self, reason: str) -> None:
        if not self.stopped:
            self.stop_reason = reason
        self.stopped = True

    def toggle_pause(self) -> None:
        if self.stopped:
            return
        self.paused = not self.paused
        self.console.say("Pausa: el envio se detiene en el siguiente límite de byte."
                         if self.paused else "Envio reanudado.")
        self.log("SYS", "pausa" if self.paused else "reanudado")

    def start(self) -> None:
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            self._read_loop_body()
        finally:
            self._close_log_file()

    def _read_loop_body(self) -> None:
        text = ""
        while True:
            try:
                chunk = self.ser.read(256)
            except Exception as error:  # Incluye desconexión y errores del driver.
                if not self.stopped:
                    self.console.say(f"El puerto se cerró de forma inesperada: {error}")
                    self.request_stop("puerto perdido")
                return
            if self.stopped and not chunk:
                return
            if not chunk:
                if text:
                    self._flush_text(text)
                    text = ""
                continue
            for byte in chunk:
                self.rx_bytes += 1
                if byte == XON:
                    if self.xoff:
                        self.log("RX", "XON (la CNC reanuda)")
                        self.console.say("CNC: XON, reanuda el envio.")
                    self.xoff = False
                    self.saw_xon = True
                    continue
                if byte == XOFF:
                    self.log("RX", "XOFF (la CNC pide pausa)")
                    self.console.say("CNC: XOFF, buffer lleno. Esperando.")
                    self.xoff = True
                    continue
                if byte in (0x0A, 0x0D):
                    if text:
                        self._flush_text(text)
                        text = ""
                    continue
                text += chr(byte) if 32 <= byte <= 126 else f"\\x{byte:02x}"
            if len(text) > 200:
                self._flush_text(text)
                text = ""

    def _flush_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        self.log("RX", cleaned)
        self.console.machine(cleaned)

    def wait_xon(self, timeout: float) -> bool:
        if timeout <= 0:
            self.console.say("Tiempo de espera XON invalido; envio bloqueado.")
            return False
        self.console.say("Esperando XON. Pulsa Enviar en la PC y ahora introduce TA,1 en la CNC.")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.stopped:
                return False
            if self.saw_xon and not self.xoff:
                self.console.say("XON recibido por el puerto; comienza la escritura local.")
                return True
            time.sleep(0.02)
        self.console.say("No llego XON; envio bloqueado. Revisa modo cinta, cable y perfil serie.")
        self.log("SYS", "sin XON inicial")
        return False

    def wait_ready(self, xoff_timeout: float | None = None) -> bool:
        announced = False
        xoff_deadline = None
        while True:
            if self.stopped:
                return False
            if not self.paused and not self.xoff:
                return True
            if self.xoff:
                if xoff_deadline is None:
                    xoff_deadline = (time.monotonic() + xoff_timeout
                                     if xoff_timeout is not None and xoff_timeout > 0 else None)
                elif time.monotonic() >= xoff_deadline:
                    self.request_stop("timeout esperando XON después de XOFF")
                    self.console.say("Tiempo agotado esperando XON tras XOFF; envío detenido con error.")
                    self.log("SYS", self.stop_reason)
                    return False
            else:
                xoff_deadline = None
            if not announced:
                if self.xoff:
                    self.log("SYS", "esperando XON")
                announced = True
            time.sleep(0.02)

    def sleep(self, seconds: float, xoff_timeout: float | None = None) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.stopped:
                return False
            time.sleep(min(0.02, max(0.001, deadline - time.time())))
            if self.paused or self.xoff:
                if not self.wait_ready(xoff_timeout):
                    return False
        return True

    def close(self) -> None:
        self.request_stop("fin")
        try:
            self.ser.close()
        except Exception:
            pass
        if self._reader.ident is not None:
            self._reader.join(timeout=2.0)
        if not self._reader.is_alive():
            self._close_log_file()
        else:
            self.console.say("Aviso: el driver no liberó la lectura serie; el lector queda aislado como thread daemon.")


def open_serial(port: str, baud: int, bytesize: int, parity: str, stopbits: float,
                flow: str, timeout: float = 0.1):
    if serial is None:
        raise RuntimeError(SERIAL_HELP)
    validate_serial_profile(baud, bytesize, parity, stopbits, flow)
    try:
        return serial.Serial(
            port=port,
            baudrate=baud,
            bytesize=bytesize,
            parity=parity,
            stopbits=stopbits,
            # El lector propio procesa XON/XOFF; el driver no debe consumirlos.
            rtscts=False,
            xonxoff=False,
            timeout=timeout,
            write_timeout=5,
        )
    except PermissionError as exc:
        if not sys.platform.startswith("win"):
            raise PermissionError(
                f"Sin permisos para abrir {port}. En Linux / Raspberry Pi ejecuta:\n"
                "  sudo usermod -a -G dialout $USER\n"
                "y cierra/vuelve a iniciar sesion."
            ) from exc
        raise


def validate_serial_profile(baud: int, bytesize: int, parity: str, stopbits: float, flow: str) -> None:
    if baud not in ALLOWED_BAUDS:
        raise ValueError(f"Baudios no permitidos. Elige uno de: {', '.join(map(str, ALLOWED_BAUDS))}.")
    if (bytesize, parity.upper(), float(stopbits), flow) != (7, "E", 1.0, "xonxoff"):
        raise ValueError("Perfil requerido: Fadal 7E1 con XON/XOFF gestionado por el lector manual.")


def write_all(ser, payload: bytes, before_write=None, chunk_size: int | None = None,
              flush_each: bool = False) -> int:
    """Escribe el payload completo y permite detenerse entre fragmentos controlados."""
    sent = 0
    while sent < len(payload):
        if before_write is not None and not before_write():
            error = InterruptedError("La transmisión se detuvo antes del siguiente fragmento.")
            error.sent = sent
            raise error
        end = len(payload) if chunk_size is None else min(len(payload), sent + max(1, chunk_size))
        try:
            written = ser.write(payload[sent:end])
        except Exception as error:
            try:
                error.sent = sent
            except Exception:
                pass
            raise
        if not isinstance(written, int) or written <= 0:
            error = OSError("La escritura serie no avanzó (write devolvió 0/None).")
            error.sent = sent
            raise error
        if written > end - sent:
            error = OSError("El driver informó más bytes escritos que los solicitados.")
            error.sent = sent
            raise error
        sent += written
        if flush_each:
            try:
                ser.flush()
            except Exception as error:
                try:
                    error.sent = sent
                except Exception:
                    pass
                raise
    return sent


def send_program(link: Link, program: Program, args: dict, console: UiConsole) -> str:
    console.say(f"Programa {program.name}: {len(program.lines)} lineas, "
                f"{len(program.blocks)} bloques, {program.total_chars} caracteres.")
    console.say(f"Serie {args['baud']} bps · {args['bytesize']}{args['parity']}{args['stopbits']}"
                f" · flujo {args['flow']} · bloques de {args['block_lines']} lineas")
    tx_hash = program.tx_sha256 or transmitted_sha256(program.blocks)
    console.say(f"SHA-256 de los bytes TX normalizados (CRLF): {tx_hash}")
    if not link.wait_xon(args["xon_timeout"]):
        console.say(f"Envio bloqueado: no se recibió XON ({link.stop_reason}).")
        return "stopped" if link.stop_reason == "detenido por el operador" else "error"

    started = time.time()
    done_chars = 0
    done_lines = 0
    for index, block in enumerate(program.blocks, start=1):
        if not link.wait_ready(args["xon_timeout"]):
            break
        try:
            payload = block.encode("ascii", errors="strict")
            sent = write_all(
                link.ser, payload,
                before_write=lambda: link.wait_ready(args["xon_timeout"]),
                chunk_size=1,
                flush_each=True,
            )
            link.tx_bytes += sent
            link.ser.flush()
        except Exception as error:
            partial = getattr(error, "sent", 0)
            link.tx_bytes += partial
            console.say(f"Error de escritura: {error}")
            link.request_stop("error de escritura")
            break
        link.log("TX", f"bloque {index}/{len(program.blocks)} ({len(block)} chars)")
        done_chars += len(block)
        done_lines += min(args["block_lines"], len(program.lines) - done_lines)
        console.progress(done_chars, program.total_chars, index, len(program.blocks),
                         done_lines, len(program.lines), time.time() - started)
        if index < len(program.blocks) and not link.sleep(
                args["block_delay"] / 1000.0, args["xon_timeout"]):
            break

    console.end_progress()
    elapsed = time.time() - started
    if link.stopped and link.stop_reason not in ("fin", ""):
        if link.stop_reason == "detenido por el operador":
            console.say(f"Detenido por el operador. Bloques completos: {done_chars}/{program.total_chars} caracteres; "
                        f"TX {link.tx_bytes} bytes. Los bytes transmitidos no se pueden retirar.")
            return "stopped"
        console.say(f"Error durante el envío ({link.stop_reason}). Bloques completos: "
                    f"{done_chars}/{program.total_chars} caracteres; TX {link.tx_bytes} bytes.")
        return "error"
    console.say(f"Escritura local completa: {done_chars} caracteres en {clock(elapsed)} "
                f"(TX {link.tx_bytes} · RX {link.rx_bytes}). No se confirma recepción ni ejecución CNC.")
    return "complete"


# --------------------------------------------------------------------------
# Ventana
# --------------------------------------------------------------------------


def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    paths = resolve_app_paths()
    saved_cfg = load_config(paths)

    events: "queue.Queue[tuple]" = queue.Queue(maxsize=10_000)
    console = UiConsole(events)
    state: dict = {"link": None, "thread": None, "program": None, "busy": False,
                   "last_log": None, "closing": False, "stop_requested": False}

    root = tk.Tk()
    root.title(f"{APP_TITLE} · v{APP_VERSION}")
    root.geometry("900x640")
    root.minsize(760, 540)

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
    style.configure("Hint.TLabel", foreground="#4a5a66")
    style.configure("Send.TButton", font=("Segoe UI", 10, "bold"))

    outer = ttk.Frame(root, padding=14)
    outer.pack(fill="both", expand=True)

    ttk.Label(outer, text="DCNConect Desktop", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Label(outer, text="Transferencia RS-232 para VMC 4020 / control 88HS; no inicia el ciclo de la máquina",
              style="Hint.TLabel").grid(row=1, column=0, columnspan=6, sticky="w", pady=(0, 10))

    # --- puerto y parametros ---
    serial_box = ttk.LabelFrame(outer, text="Puerto y parametros", padding=10)
    serial_box.grid(row=2, column=0, columnspan=6, sticky="ew")
    for col in (1, 3, 5):
        serial_box.columnconfigure(col, weight=1)

    ttk.Label(serial_box, text="Puerto").grid(row=0, column=0, sticky="w")
    port_var = tk.StringVar()
    port_box = ttk.Combobox(serial_box, textvariable=port_var, width=22)
    port_box.grid(row=0, column=1, sticky="ew", padx=(6, 6))

    def refresh_ports() -> None:
        if list_ports is None:
            port_box["values"] = ()
            log_line(SERIAL_HELP)
            return
        devices = [p.device for p in sorted(list_ports.comports(), key=lambda p: p.device)]
        port_box["values"] = devices
        if devices and port_var.get() not in devices:
            port_var.set(devices[0])
        if not devices:
            log_line("No se detecto ningun puerto serie. Revisa el cable y el driver del adaptador USB-RS232.")

    ttk.Button(serial_box, text="Buscar", command=refresh_ports).grid(row=0, column=2, sticky="w")

    ttk.Label(serial_box, text="Baudios").grid(row=0, column=3, sticky="w", padx=(10, 0))
    baud_var = tk.StringVar(value=str(saved_cfg.get("baud", "9600")))
    ttk.Combobox(serial_box, textvariable=baud_var, width=8,
                 values=[str(value) for value in ALLOWED_BAUDS]).grid(
        row=0, column=4, sticky="w", padx=(6, 0))

    ttk.Label(serial_box, text="Flujo").grid(row=0, column=5, sticky="w", padx=(10, 0))
    flow_var = tk.StringVar(value="xonxoff")
    ttk.Label(serial_box, text="XON/XOFF (lector manual)").grid(row=0, column=6, sticky="w", padx=(6, 0))

    ttk.Label(serial_box, text="Datos").grid(row=1, column=0, sticky="w", pady=(8, 0))
    bytesize_var = tk.StringVar(value="7")
    ttk.Label(serial_box, text="7 (fijo)").grid(row=1, column=1, sticky="w", padx=(6, 6), pady=(8, 0))

    ttk.Label(serial_box, text="Paridad").grid(row=1, column=2, sticky="w", pady=(8, 0))
    parity_var = tk.StringVar(value="E")
    ttk.Label(serial_box, text="E (fija)").grid(row=1, column=3, sticky="w", padx=(6, 0), pady=(8, 0))

    ttk.Label(serial_box, text="Parada").grid(row=1, column=4, sticky="w", pady=(8, 0))
    stopbits_var = tk.StringVar(value="1")
    ttk.Label(serial_box, text="1 (fija)").grid(row=1, column=5, sticky="w", padx=(6, 0), pady=(8, 0))

    # --- programa ---
    prog_box = ttk.LabelFrame(outer, text="Programa", padding=10)
    prog_box.grid(row=3, column=0, columnspan=6, sticky="ew", pady=(10, 0))
    prog_box.columnconfigure(1, weight=1)

    file_var = tk.StringVar()
    file_var.trace_add("write", lambda *_: state.update(program=None))
    ttk.Label(prog_box, text="Archivo").grid(row=0, column=0, sticky="w")
    ttk.Entry(prog_box, textvariable=file_var).grid(row=0, column=1, sticky="ew", padx=(6, 6))

    def choose_file() -> None:
        initial = saved_cfg.get("last_dir", "")
        if not initial or not Path(initial).is_dir():
            initial = str(Path.home())
        chosen = filedialog.askopenfilename(
            title="Programa de codigo G",
            initialdir=initial,
            filetypes=[("Programas NC", "*.nc *.txt *.tap *.gcd"), ("Todos", "*.*")],
        )
        if chosen:
            file_var.set(chosen)
            saved_cfg["last_dir"] = str(Path(chosen).parent)
            save_config(paths, saved_cfg)
            analyze()

    ttk.Button(prog_box, text="Elegir...", command=choose_file).grid(row=0, column=2, sticky="w")

    rules_var = tk.StringVar(value="Sin archivo cargado.")
    ttk.Label(prog_box, textvariable=rules_var, style="Hint.TLabel").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))

    blocks_box = ttk.Frame(prog_box)
    blocks_box.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
    ttk.Label(blocks_box, text="Líneas por bloque (fijo)").pack(side="left")
    block_lines_var = tk.StringVar(value="1")
    ttk.Spinbox(blocks_box, from_=1, to=MAX_BLOCK_LINES, width=6, textvariable=block_lines_var,
                state="readonly").pack(
        side="left", padx=(6, 14))
    ttk.Label(blocks_box, text="Pausa entre líneas (ms)").pack(side="left")
    block_delay_var = tk.StringVar(value=str(saved_cfg.get("block_delay", "10")))
    ttk.Spinbox(blocks_box, from_=MIN_BLOCK_DELAY_MS, to=5000, increment=5, width=7,
                textvariable=block_delay_var).pack(side="left", padx=(6, 14))
    ttk.Label(blocks_box, text="Espera XON (s)").pack(side="left")
    xon_var = tk.StringVar(value=str(saved_cfg.get("xon_timeout", "120")))
    ttk.Spinbox(blocks_box, from_=1, to=120, width=6, textvariable=xon_var).pack(side="left", padx=(6, 0))

    # --- acciones ---
    actions = ttk.Frame(outer)
    actions.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(10, 0))

    progress = ttk.Progressbar(actions, orient="horizontal", mode="determinate", maximum=100)
    progress.pack(fill="x")

    status_var = tk.StringVar(value="Preparado. Selecciona el archivo, analiza y confirma el puerto.")
    ttk.Label(actions, textvariable=status_var, style="Hint.TLabel").pack(anchor="w", pady=(6, 8))

    buttons = ttk.Frame(actions)
    buttons.pack(fill="x")

    def log_line(text: str) -> None:
        log.configure(state="normal")
        log.insert("end", text + "\n")
        line_count = int(log.index("end-1c").split(".", 1)[0])
        if line_count > 5_000:
            log.delete("1.0", f"{line_count - 5_000}.0")
        log.see("end")
        log.configure(state="disabled")

    send_btn = ttk.Button(buttons, text="Enviar", style="Send.TButton")
    send_btn.pack(side="left")
    pause_btn = ttk.Button(buttons, text="Pausar / Reanudar", state="disabled")
    pause_btn.pack(side="left", padx=(8, 0))
    stop_btn = ttk.Button(buttons, text="Detener", state="disabled")
    stop_btn.pack(side="left", padx=(8, 0))
    monitor_btn = ttk.Button(buttons, text="Solo escuchar (Monitor)")
    monitor_btn.pack(side="left", padx=(8, 0))
    analyze_btn = ttk.Button(buttons, text="Analizar")
    analyze_btn.pack(side="left", padx=(8, 0))

    # --- consola ---
    log = ScrolledText(outer, height=14, font=("Consolas", 9), wrap="none")
    log.grid(row=5, column=0, columnspan=6, sticky="nsew", pady=(10, 0))
    log.configure(state="disabled")
    outer.rowconfigure(5, weight=1)

    def params(require_port: bool = True) -> dict:
        try:
            baud = int(baud_var.get())
            bytesize = 7
            stopbits = float(stopbits_var.get())
            block_lines = int(float(block_lines_var.get()))
            block_delay = int(float(block_delay_var.get()))
            xon_timeout = float(xon_var.get())
        except ValueError:
            raise ValueError("Revisa los numeros de la configuracion.")
        if baud not in ALLOWED_BAUDS:
            raise ValueError("Baudios permitidos para este perfil 88HS: 2400, 4800, 9600, 19200 y 38400.")
        if block_lines != 1:
            raise ValueError("El perfil seguro usa exactamente una línea por bloque.")
        if block_delay < MIN_BLOCK_DELAY_MS or block_delay > 5000:
            raise ValueError(f"La pausa debe ser de {MIN_BLOCK_DELAY_MS} a 5000 ms.")
        if not 1 <= xon_timeout <= 120:
            raise ValueError("La espera XON debe ser de 1 a 120 segundos.")
        port_name = port_var.get().strip()
        if require_port and not port_name:
            raise ValueError("Elige un puerto serie (boton Buscar).")
        return {
            "port": port_name,
            "baud": baud,
            "bytesize": bytesize,
            "parity": "E",
            "stopbits": stopbits,
            "flow": "xonxoff",
            "block_lines": block_lines,
            "block_delay": block_delay,
            "xon_timeout": xon_timeout,
        }

    def analyze() -> None:
        state["program"] = None
        rules_var.set("Analizando archivo y configuración...")
        raw_path = file_var.get().strip()
        path = Path(raw_path)
        if not raw_path or not path.is_file():
            rules_var.set("Elige un archivo de programa valido.")
            return
        try:
            config = params(require_port=False)
            program = load_program(path, keep_empty=False, config=config)
        except (ValueError, OSError) as error:
            rules_var.set(str(error))
            return
        blocks, total = build_blocks(program.lines, EOLS["crlf"], config["block_lines"])
        program.blocks, program.total_chars = blocks, total
        program.tx_sha256 = transmitted_sha256(blocks)
        state["program"] = program
        checks = fadal_rules(program.lines)
        ok = sum(1 for passed, _ in checks if passed)
        failing = ", ".join(label for passed, label in checks if not passed)
        eta = estimate_seconds(config["baud"], config["bytesize"], config["parity"], config["stopbits"],
                               total, len(blocks), config["block_delay"])
        rules_var.set(
            f"{program.name}: {len(program.lines)} lineas · {len(blocks)} bloques · {total} caracteres · "
            f"~{clock(eta)} a {config['baud']} bps · SHA TX {program.tx_sha256[:16]} · "
            f"preflight básico {ok}/{len(checks)}"
            + (f" (falla: {failing})" if failing else " (todas OK)")
        )
        log_line(f"Analizado {program.name}: {len(program.lines)} líneas, {len(blocks)} bloques, "
                 f"{total} caracteres, preflight básico {ok}/{len(checks)}.")
        log_line(f"SHA-256 archivo origen: {program.sha256}")
        log_line(f"SHA-256 bytes TX normalizados CRLF: {program.tx_sha256}")
        for warning in program.warnings:
            log_line(f"AVISO: {warning}")

    def set_busy(busy: bool) -> None:
        state["busy"] = busy
        if busy:
            state["stop_requested"] = False
        send_btn.configure(state="disabled" if busy else "normal")
        monitor_btn.configure(state="disabled" if busy else "normal")
        analyze_btn.configure(state="disabled" if busy else "normal")
        pause_btn.configure(state="normal" if busy else "disabled")
        stop_btn.configure(state="normal" if busy else "disabled")

    def worker_send(program: Program, config: dict) -> None:
        link = None
        outcome = "error"
        try:
            ser = open_serial(config["port"], config["baud"], config["bytesize"], config["parity"],
                              config["stopbits"], config["flow"])
            link = Link(ser, console, paths.send_log)
            state["link"] = link
            if state["stop_requested"]:
                link.request_stop("detenido por el operador")
            state["last_log"] = paths.send_log
            link.start()
            outcome = send_program(link, program, config, console)
        except Exception as error:  # noqa: BLE001
            console.say(f"Error: {error}")
            outcome = "error"
        finally:
            if link is not None:
                link.close()
            state["link"] = None
            events.put(("done", outcome, str(paths.send_log)))

    def start_send() -> None:
        if state["busy"]:
            return
        if serial is None:
            messagebox.showerror("Falta pyserial", SERIAL_HELP)
            return
        try:
            config = params(require_port=True)
        except ValueError as error:
            messagebox.showwarning("Configuracion", str(error))
            return
        saved_cfg.update({
            "baud": config["baud"],
            "bytesize": config["bytesize"],
            "parity": config["parity"],
            "stopbits": config["stopbits"],
            "flow": config["flow"],
            "block_lines": config["block_lines"],
            "block_delay": config["block_delay"],
            "xon_timeout": config["xon_timeout"],
        })
        save_config(paths, saved_cfg)

        path_text = file_var.get().strip()
        if not path_text or not Path(path_text).is_file():
            messagebox.showwarning("Programa", "Elige primero el archivo .nc a enviar.")
            return
        program = state.get("program")
        if not program:
            messagebox.showwarning("Programa", "Analiza el archivo antes de enviar.")
            return
        if not analysis_is_current(program, Path(path_text), config):
            state["program"] = None
            messagebox.showwarning(
                "Requiere nuevo análisis",
                "Cambió la ruta, el contenido del archivo o la configuración desde el análisis. "
                "Vuelve a analizar antes de enviar.",
            )
            return
        checks = fadal_rules(program.lines)
        failing = [label for passed, label in checks if not passed]
        if failing and not messagebox.askyesno(
            "Preflight básico",
            "El programa no cumple estas reglas: " + ", ".join(failing) +
            ".\n\nSon comprobaciones preflight básicas, no garantizan aceptación ni ejecución segura. "
            "¿Continuar de todas formas?",
        ):
            return
        log_line("--- Envio iniciado ---")
        set_busy(True)
        status_var.set("Abriendo puerto...")
        state["thread"] = threading.Thread(target=worker_send, args=(program, config), daemon=False)
        state["thread"].start()

    def worker_monitor(config: dict) -> None:
        link = None
        outcome = "complete"
        try:
            ser = open_serial(config["port"], config["baud"], config["bytesize"], config["parity"],
                              config["stopbits"], config["flow"])
            link = Link(ser, console, paths.monitor_log)
            state["link"] = link
            if state["stop_requested"]:
                link.request_stop("detenido por el operador")
            state["last_log"] = paths.monitor_log
            link.start()
            console.say(f"Monitor en {config['port']}: pulsa Detener para salir.")
            while not link.stopped:
                time.sleep(0.2)
            if link.stop_reason == "puerto perdido":
                outcome = "error"
                console.say(f"Error de monitor: puerto perdido; bytes recibidos: {link.rx_bytes}.")
            else:
                outcome = "stopped" if link.stop_reason == "detenido por el operador" else "complete"
                console.say(f"Monitor cerrado. Bytes recibidos: {link.rx_bytes}.")
        except Exception as error:  # noqa: BLE001
            console.say(f"Error: {error}")
            outcome = "error"
        finally:
            if link is not None:
                link.close()
            state["link"] = None
            events.put(("done", outcome, str(paths.monitor_log)))

    def start_monitor() -> None:
        if state["busy"]:
            return
        if serial is None:
            messagebox.showerror("Falta pyserial", SERIAL_HELP)
            return
        try:
            config = params(require_port=True)
        except ValueError as error:
            messagebox.showwarning("Configuracion", str(error))
            return
        log_line("--- Monitor iniciado ---")
        set_busy(True)
        status_var.set("Escuchando la CNC...")
        state["thread"] = threading.Thread(target=worker_monitor, args=(config,), daemon=False)
        state["thread"].start()

    def pause_toggle() -> None:
        link = state.get("link")
        if link is not None:
            link.toggle_pause()
            status_var.set("En pausa" if link.paused else "Enviando...")

    def stop_all() -> None:
        state["stop_requested"] = True
        link = state.get("link")
        if link is not None:
            link.request_stop("detenido por el operador")
            console.say("Detención solicitada. Puede quedar un byte ya en tránsito; los bytes enviados no se pueden retirar.")
        status_var.set("Deteniendo...")

    send_btn.configure(command=start_send)
    monitor_btn.configure(command=start_monitor)
    pause_btn.configure(command=pause_toggle)
    stop_btn.configure(command=stop_all)
    analyze_btn.configure(command=analyze)

    def pump() -> None:
        try:
            processed = 0
            while processed < 500:
                event = events.get_nowait()
                processed += 1
                kind = event[0]
                if kind == "log":
                    log_line(event[1])
                elif kind == "rx":
                    log_line(f"CNC> {event[1]}")
                elif kind == "progress":
                    _, fraction, blocks, total_blocks, lines, total_lines, elapsed, eta = event
                    progress["value"] = fraction * 100
                    status_var.set(
                        f"{fraction * 100:5.1f}% · bloque {blocks}/{total_blocks} · "
                        f"lineas {lines}/{total_lines} · {clock(elapsed)} / ~{clock(eta)}"
                    )
                elif kind == "progress_end":
                    # El porcentaje final se fija solo al recibir outcome=complete.
                    pass
                elif kind == "done":
                    set_busy(False)
                    state["thread"] = None
                    outcome = event[1]
                    log_path_str = event[2] if len(event) > 2 else str(paths.logs_dir)
                    if outcome == "complete":
                        progress["value"] = 100
                    status_var.set(outcome_status(outcome, log_path_str))
                    if state["closing"]:
                        root.destroy()
                        return
        except queue.Empty:
            pass
        root.after(120, pump)

    refresh_ports()
    log_line(f"DCNConect Desktop v{APP_VERSION}. Sin navegador: acceso RS-232 nativo.")
    log_line(f"Carpeta de logs: {paths.logs_dir}")
    log_line(f"Archivo de config: {paths.config_file}")
    log_line("Secuencia: pulsa Enviar en la PC; al esperar XON, introduce TA,1 en la CNC. No confirma inicio de ciclo.")
    log_line("Preflight básico solamente; se requiere validar con la CNC real y supervisión del operador.")

    def close_window() -> None:
        if state["busy"]:
            if not messagebox.askyesno(
                "Envío/monitor activo",
                "Se solicitará detener y la ventana esperará la finalización del worker. "
                "Los bytes ya transmitidos no se pueden retirar. ¿Cerrar?",
            ):
                return
            state["closing"] = True
            stop_all()
            status_var.set("Deteniendo; la ventana cerrará al finalizar el worker...")
            return
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close_window)
    root.after(120, pump)
    root.mainloop()
    return 0


def _test_print(message: str) -> None:
    stream = sys.stdout
    if stream is None:
        return
    try:
        print(message, file=stream)
    except (OSError, ValueError):
        pass


def self_test() -> int:
    """Smoke test sin GUI, puertos ni transmisión; útil tras empaquetar."""
    results: list[tuple[str, bool, str]] = []
    try:
        import tkinter
        interpreter = tkinter.Tcl()
        if not interpreter.eval("info library"):
            raise RuntimeError("Tcl no encontró sus recursos")
        results.append(("runtime Tkinter/Tcl", True, ""))
    except Exception as error:
        results.append(("runtime Tkinter/Tcl", False, str(error)))
    results.append(("import pyserial", serial is not None and hasattr(serial, "Serial"),
                    "" if serial is not None else "pyserial no está disponible"))
    try:
        validate_serial_profile(9600, 7, "E", 1.0, "xonxoff")
        if ALLOWED_BAUDS != (2400, 4800, 9600, 19200, 38400):
            raise AssertionError("tabla baud inesperada")
        if "M30" in strip_gcode_comments("(M30) ; M30"):
            raise AssertionError("se contó un M30 que solo aparece en comentarios")
        if fadal_rules(["%", "O1", "(M30)", "%"])[3][0]:
            raise AssertionError("el preflight detectó M30 en comentario")
        results.append(("funciones puras", True, ""))
    except Exception as error:
        results.append(("funciones puras", False, str(error)))
    for name, ok, detail in results:
        _test_print(f"{'OK' if ok else 'ERROR'}: {name}" + (f" — {detail}" if detail else ""))
    return 0 if all(ok for _, ok, _ in results) else 1


def gui_self_test() -> int:
    """Construye y destruye widgets Tk; requiere display (por ejemplo Xvfb)."""
    root = None
    try:
        import tkinter as tk
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText

        root = tk.Tk()
        root.withdraw()
        frame = ttk.Frame(root)
        ttk.Label(frame, text="DCNConect Desktop").pack()
        ttk.Button(frame, text="Enviar").pack()
        ScrolledText(frame, height=2, width=20)
        frame.pack()
        root.update_idletasks()
        _test_print("OK: widgets Tk y runtime de interfaz")
        return 0
    except Exception as error:
        _test_print(f"ERROR: prueba GUI Tk — {error}")
        return 1
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def main() -> int:
    if "--self-test-gui" in sys.argv[1:]:
        return gui_self_test()
    if "--self-test" in sys.argv[1:]:
        return self_test()
    if sys.version_info < (3, 10):
        print("Hace falta Python 3.10 o superior.")
        return 1
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("Falta Tkinter, la libreria de ventanas.")
        print("  Windows / macOS: viene con Python desde python.org")
        print("  Debian / Raspberry Pi: sudo apt install python3-tk")
        return 1
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
