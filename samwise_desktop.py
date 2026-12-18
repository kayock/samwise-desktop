#!/usr/bin/env python3
"""Samwise Desktop v0.1 - local, read-only Ubuntu GNOME assistant.

The local model only chooses one of a small set of named actions with no
arguments. It never supplies shell commands or arbitrary inputs. All system
data comes from read-only Python code in this file.
"""
import glob
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib, Gdk  # noqa: E402

APP_ID = "org.samwise.SamwiseDesktop"
APP_NAME = "Samwise Desktop"
APP_VERSION = "0.1"
ALLOWED_ACTIONS = {"drives", "health", "blanking"}
AC_PATH = os.environ.get("SAMWISE_AC_PATH", "/sys/class/power_supply/AC/online")
LLAMA_ROOT = os.environ.get("SAMWISE_LLAMA_ROOT", os.path.expanduser("~/local-llm"))
LLAMA_BASE = os.path.join(LLAMA_ROOT, "llama.cpp")


def _latest_dir(pattern, default):
    matches = sorted(
        p for p in glob.glob(os.path.join(LLAMA_BASE, pattern)) if os.path.isdir(p)
    )
    return matches[-1] if matches else default


LLAMA_LIB_DIR = os.environ.get("SAMWISE_LLAMA_DIR") or _latest_dir("llama-b*", LLAMA_BASE)
LLAMA_BIN = os.environ.get("SAMWISE_LLAMA_BIN") or os.path.join(LLAMA_LIB_DIR, "llama-cli")
CUDART_DIR = os.environ.get("SAMWISE_CUDART_DIR") or _latest_dir("cudart-llama-*", LLAMA_BASE)
MODEL_PATH = os.environ.get(
    "SAMWISE_MODEL_PATH",
    os.path.join(LLAMA_ROOT, "models", "qwen2.5-3b-instruct-q4_k_m.gguf"),
)


def log(msg):
    try:
        print(f"[samwise] {msg}", flush=True)
    except Exception:
        pass


def fmt_gib(nbytes):
    return f"{nbytes / (1024 ** 3):.2f} GiB"


def fmt_seconds(secs):
    secs = int(secs)
    if secs == 0:
        return "Never (0 seconds)"
    m, s = divmod(secs, 60)
    if m and s:
        return f"{m} min {s} s ({secs} seconds)"
    if m:
        return f"{m} min ({secs} seconds)"
    return f"{s} seconds"


def read_ac_online():
    """Return True for AC online, False for battery, None if unknown."""
    try:
        with open(AC_PATH, "r", encoding="ascii") as f:
            return f.read().strip() == "1"
    except OSError:
        return None


def get_health_info():
    lines = ["Live RAM and GPU health"]
    try:
        mem = {}
        with open("/proc/meminfo", "r", encoding="ascii") as f:
            for line in f:
                m = re.match(r"^(\w+):\s+(\d+)\s+kB", line)
                if m:
                    mem[m.group(1)] = int(m.group(2)) * 1024
        total = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", mem.get("MemFree", 0))
        used = max(total - avail, 0)
        lines.append(f"RAM: {fmt_gib(used)} used of {fmt_gib(total)} total, {fmt_gib(avail)} available")
        st = mem.get("SwapTotal", 0)
        sf = mem.get("SwapFree", 0)
        if st:
            lines.append(f"Swap: {fmt_gib(max(st - sf, 0))} used of {fmt_gib(st)} total")
    except OSError as e:
        lines.append(f"RAM: unavailable ({e})")
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4, check=True,
        )
        for row in [x.strip() for x in r.stdout.splitlines() if x.strip()]:
            parts = [p.strip() for p in row.split(",")]
            if len(parts) >= 6:
                name, mt, mu, mf, util, temp = parts[:6]
                lines.append(
                    f"GPU: {name} - {mu} MiB used of {mt} MiB, {mf} MiB free, {util}% load, {temp} C"
                )
            else:
                lines.append(f"GPU: {row}")
    except Exception as e:
        lines.append(f"GPU: unavailable ({e})")
    lines.append(f"Power: {power_text(read_ac_online())}")
    return "\n".join(lines)


def power_text(ac):
    if ac is True:
        return "Plugged in (AC)"
    if ac is False:
        return "On battery"
    return "Unknown (cannot read AC state)"


def get_drives_info():
    lines = ["Detected drives and free space"]
    try:
        r = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        data = json.loads(r.stdout)
        disks = [d for d in data.get("blockdevices", []) if d.get("type") == "disk"]
        lines.append(f"Physical disks detected: {len(disks)}")
        shown = 0
        for disk in disks:
            model = (disk.get("model") or "").strip()
            size = int(disk.get("size") or 0)
            lines.append(f"Disk {disk.get('name')}: {model or 'unknown model'} ({fmt_gib(size)})")
            children = disk.get("children") or []
            for part in children:
                if part.get("type") != "part":
                    continue
                mps = part.get("mountpoints") or []
                mps = [m for m in mps if m]
                fs = part.get("fstype") or "unknown"
                psize = int(part.get("size") or 0)
                if not mps:
                    lines.append(f"  Partition {part.get('name')} ({fs}): {fmt_gib(psize)}, not mounted")
                    shown += 1
                    continue
                for mp in mps:
                    try:
                        st = os.statvfs(mp)
                        total = st.f_frsize * st.f_blocks
                        free = st.f_frsize * st.f_bavail
                        pct = (100.0 * free / total) if total else 0.0
                        lines.append(
                            f"  Partition {part.get('name')} mounted at {mp} ({fs}): "
                            f"{fmt_gib(total)} total, {fmt_gib(free)} free ({pct:.0f}% free)"
                        )
                        shown += 1
                    except OSError as e:
                        lines.append(f"  Partition {part.get('name')} mounted at {mp}: free space unknown ({e})")
                        shown += 1
        if shown == 0:
            lines.extend(_root_fallback())
    except Exception as e:
        lines.append(f"lsblk failed: {e}")
        lines.extend(_root_fallback())
    return "\n".join(lines)


def _root_fallback():
    lines = []
    for mp in ("/", "/boot/efi"):
        try:
            st = os.statvfs(mp)
            total = st.f_frsize * st.f_blocks
            free = st.f_frsize * st.f_bavail
            lines.append(f"Mount {mp}: {fmt_gib(total)} total, {fmt_gib(free)} free")
        except OSError:
            pass
    return lines or ["No mounted drives could be read."]


class ActionRejected(Exception):
    pass


class MissingModel(Exception):
    pass


def extract_last_json_object(text):
    dec = json.JSONDecoder()
    best = None
    idx = 0
    while True:
        idx = text.find("{", idx)
        if idx == -1:
            break
        try:
            obj, end = dec.raw_decode(text[idx:])
            if isinstance(obj, dict):
                best = obj
            idx = idx + max(end, 1)
        except json.JSONDecodeError:
            idx += 1
    return best


def validate_action(obj):
    if not isinstance(obj, dict):
        raise ActionRejected("Model reply was not a JSON object.")
    extra = set(obj) - {"action", "args"}
    if extra:
        raise ActionRejected(f"Rejected reply with unknown keys: {', '.join(sorted(extra))}.")
    action = obj.get("action")
    if not isinstance(action, str):
        raise ActionRejected("Model reply has no action name.")
    if action not in ALLOWED_ACTIONS:
        raise ActionRejected(
            f"Rejected action '{action}'. Allowed actions are: drives, health, blanking."
        )
    args = obj.get("args", {})
    if not isinstance(args, dict):
        raise ActionRejected("Rejected action: args must be an object.")
    if args:
        raise ActionRejected(
            f"Rejected action '{action}': it takes no inputs, but got: {', '.join(sorted(args))}."
        )
    return action, args


def clean_question(q):
    q = "".join(ch for ch in q if ch >= " " or ch == "\n").strip()
    return q[:300]


def ask_model_for_action(question, proc_holder):
    if not os.path.isfile(MODEL_PATH):
        raise MissingModel(f"Local model not found at {MODEL_PATH}. Put the GGUF file there or set SAMWISE_MODEL_PATH.")
    if not os.path.isfile(LLAMA_BIN) or not os.access(LLAMA_BIN, os.X_OK):
        raise MissingModel(f"llama.cpp runner not found or not executable at {LLAMA_BIN}.")
    prompt = (
        "You are the action chooser for Samwise Desktop. Reply with ONE JSON object and nothing else. "
        "Do not use markdown. Allowed actions are: drives (disk drives and free space), "
        "health (live RAM and GPU health), blanking (GNOME screen-blanking delay preview). "
        'Use this exact form: {"action":"drives","args":{}} . '
        "Never suggest shell commands. User question: " + question
    )
    env = os.environ.copy()
    ld = os.environ.get("LD_LIBRARY_PATH", "")
    parts = [LLAMA_LIB_DIR, CUDART_DIR]
    if ld:
        parts.append(ld)
    env["LD_LIBRARY_PATH"] = ":".join(parts)
    cmd = [
        LLAMA_BIN, "-m", MODEL_PATH, "-ngl", "99", "-c", "512", "-n", "120",
        "--temp", "0", "--seed", "42", "-st", "-p", prompt,
    ]
    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
        cwd=os.path.dirname(LLAMA_BIN),
    )
    proc_holder["proc"] = p
    try:
        out, _ = p.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
        raise ActionRejected("Local model timed out after 180 seconds.")
    finally:
        proc_holder["proc"] = None
    if p.returncode != 0:
        tail = "\n".join(out.strip().splitlines()[-4:])
        raise ActionRejected(f"Local model runner failed with exit code {p.returncode}.\n{tail}")
    obj = extract_last_json_object(out)
    if obj is None:
        tail = "\n".join(out.strip().splitlines()[-4:])
        raise ActionRejected(f"Rejected model reply: no JSON action found.\n{tail}")
    return validate_action(obj)


def set_idle_delay(settings, new_secs):
    """Set the ordinary blanking delay and return (old_secs, verified_secs)."""
    old_secs = settings.get_uint("idle-delay")
    settings.set_uint("idle-delay", int(new_secs))
    Gio.Settings.sync()
    return old_secs, settings.get_uint("idle-delay")


def restore_idle_delay(settings, target_secs):
    """Restore a saved blanking delay and return (previous_secs, verified_secs)."""
    current = settings.get_uint("idle-delay")
    settings.set_uint("idle-delay", int(target_secs))
    Gio.Settings.sync()
    return current, settings.get_uint("idle-delay")


CSS = b"""
window, .samwise-root { background-color: #000000; color: #ffffff; }
label { color: #ffffff; font-size: 19px; }
.title { font-size: 32px; font-weight: 800; color: #ffd400; }
.subtitle { font-size: 18px; color: #e0e0e0; }
.section-title { font-size: 23px; font-weight: 800; color: #ffd400; }
.hostline { font-size: 17px; color: #b0ffb0; }
.output { font-size: 19px; background-color: #101010; color: #ffffff; padding: 14px; border: 2px solid #ffd400; border-radius: 8px; }
.status-off { color: #e0e0e0; font-weight: 700; }
.status-active { color: #66ff99; font-weight: 800; }
.status-waiting { color: #ffb000; font-weight: 800; }
.status-error { color: #ff8080; font-weight: 800; }
button { font-size: 19px; font-weight: 800; padding: 12px 16px; background-color: #ffd400; color: #000000; border: 2px solid #ffffff; border-radius: 8px; }
button:disabled { background-color: #555555; color: #cccccc; }
entry { font-size: 19px; padding: 10px; background-color: #111111; color: #ffffff; border: 2px solid #ffffff; border-radius: 6px; }
switch { background-color: #555555; border: 2px solid #ffffff; border-radius: 20px; }
switch:checked { background-color: #00a040; }
spinbutton { font-size: 19px; background-color: #111111; color: #ffffff; border: 2px solid #ffffff; }
.toggle-row { background-color: #101010; border: 2px solid #ffffff; border-radius: 8px; padding: 12px; }
.health { background-color: #101010; border: 2px solid #808080; border-radius: 8px; padding: 10px; color: #b0ffb0; }
"""


class ConfirmDialog(Gtk.Window):
    def __init__(self, parent, old_secs, new_secs, on_confirm):
        super().__init__(title="Confirm blanking delay change")
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(620, 320)
        self._on_confirm = on_confirm
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        root.set_margin_top(24); root.set_margin_bottom(24)
        root.set_margin_start(24); root.set_margin_end(24)
        self.set_child(root)
        head = Gtk.Label(label="Change the ordinary screen-blanking delay?")
        head.add_css_class("section-title")
        head.set_wrap(True)
        head.set_xalign(0)
        root.append(head)
        detail = Gtk.Label(
            label=(
                f"Change from {fmt_seconds(old_secs)} to {fmt_seconds(new_secs)}.\n\n"
                "This ordinary delay applies on both AC and battery.\n\n"
                "Manual locking, suspend, lid-close behavior, and battery settings are not changed."
            )
        )
        detail.set_wrap(True)
        detail.set_xalign(0)
        root.append(detail)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        confirm = Gtk.Button(label="Confirm change")
        cancel.connect("clicked", lambda *_: self.close())
        confirm.connect("clicked", self._confirm)
        row.append(cancel)
        row.append(confirm)
        root.append(row)

    def _confirm(self, *_args):
        self.close()
        self._on_confirm()


class SamwiseWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title(f"{APP_NAME} v{APP_VERSION}")
        self.set_default_size(1100, 860)
        self.settings = Gio.Settings.new("org.gnome.desktop.session")
        self.previous_delay = None
        self.inhibit_cookie = None
        self.keep_enabled = False
        self.last_keep_state = "off"
        self.proc_holder = {"proc": None}
        self.closed = False
        self.tick_count = 0

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_child(scroller)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.add_css_class("samwise-root")
        root.set_margin_top(20); root.set_margin_bottom(20)
        root.set_margin_start(24); root.set_margin_end(24)
        scroller.set_child(root)

        title = Gtk.Label(label=f"Samwise Desktop v{APP_VERSION}")
        title.add_css_class("title")
        title.set_xalign(0)
        root.append(title)

        host = socket.gethostname()
        sub = Gtk.Label(label=f"Local, private, read-only assistant on {host}")
        sub.add_css_class("subtitle")
        sub.set_xalign(0)
        root.append(sub)

        self.health_label = Gtk.Label(label=get_health_info())
        self.health_label.add_css_class("health")
        self.health_label.set_wrap(True)
        self.health_label.set_xalign(0)
        root.append(self.health_label)

        # Quick answers
        quick_title = Gtk.Label(label="Quick answers")
        quick_title.add_css_class("section-title")
        quick_title.set_xalign(0)
        root.append(quick_title)

        quick_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        quick_row.set_homogeneous(True)
        for label, action in (
            ("Drives and free space", "drives"),
            ("RAM and GPU health", "health"),
            ("Screen blanking delay", "blanking"),
        ):
            b = Gtk.Button(label=label)
            b.connect("clicked", self._on_quick_clicked, action)
            quick_row.append(b)
        root.append(quick_row)

        # Ask row
        ask_title = Gtk.Label(label="Ask Samwise (local Qwen2.5-3B, runs only on demand)")
        ask_title.add_css_class("section-title")
        ask_title.set_xalign(0)
        root.append(ask_title)

        ask_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.question_entry = Gtk.Entry()
        self.question_entry.set_placeholder_text("Ask about drives, RAM/GPU health, or screen-blanking delay...")
        self.question_entry.set_hexpand(True)
        self.question_entry.connect("activate", self._on_ask_clicked)
        self.ask_button = Gtk.Button(label="Ask")
        self.ask_button.connect("clicked", self._on_ask_clicked)
        ask_row.append(self.question_entry)
        ask_row.append(self.ask_button)
        root.append(ask_row)

        self.output_label = Gtk.Label()
        self.output_label.add_css_class("output")
        self.output_label.set_wrap(True)
        self.output_label.set_xalign(0)
        self.output_label.set_valign(Gtk.Align.START)
        out_scroll = Gtk.ScrolledWindow()
        out_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        out_scroll.set_min_content_height(230)
        out_scroll.set_child(self.output_label)
        root.append(out_scroll)
        self._set_output(
            "Ready. Local model is not loaded until you press Ask.\n"
            "Use a quick button or ask a question. The model can only choose: drives, health, or blanking.\n"
            "No shell commands are run from model text."
        )

        # Blanking preview and change
        delay_title = Gtk.Label(label="GNOME screen-blanking delay preview")
        delay_title.add_css_class("section-title")
        delay_title.set_xalign(0)
        root.append(delay_title)

        self.delay_label = Gtk.Label()
        self.delay_label.set_wrap(True)
        self.delay_label.set_xalign(0)
        root.append(self.delay_label)

        delay_controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl = Gtk.Label(label="New ordinary delay (minutes):")
        self.delay_spin = Gtk.SpinButton.new_with_range(1, 120, 1)
        self.change_button = Gtk.Button(label="Change delay...")
        self.change_button.connect("clicked", self._on_change_delay_clicked)
        self.undo_button = Gtk.Button(label="Undo")
        self.undo_button.set_sensitive(False)
        self.undo_button.connect("clicked", self._on_undo_clicked)
        delay_controls.append(lbl)
        delay_controls.append(self.delay_spin)
        delay_controls.append(self.change_button)
        delay_controls.append(self.undo_button)
        root.append(delay_controls)

        # Keep screen on toggle
        keep_title = Gtk.Label(label="Keep screen on while plugged in")
        keep_title.add_css_class("section-title")
        keep_title.set_xalign(0)
        root.append(keep_title)

        toggle_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        toggle_row.add_css_class("toggle-row")
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.keep_label = Gtk.Label(label="Keep screen on while plugged in (off by default)")
        self.keep_label.set_hexpand(True)
        self.keep_label.set_xalign(0)
        self.keep_switch = Gtk.Switch()
        self.keep_switch.set_active(False)
        try:
            self.keep_switch.update_property(
                [Gtk.AccessibleProperty.LABEL], ["Keep screen on while plugged in"]
            )
        except Exception:
            pass
        self.keep_switch.connect("notify::active", self._on_keep_switch_changed)
        top_row.append(self.keep_label)
        top_row.append(self.keep_switch)
        toggle_row.append(top_row)
        self.keep_status = Gtk.Label(label="Off. Screen blanking works normally.")
        self.keep_status.add_css_class("status-off")
        self.keep_status.set_wrap(True)
        self.keep_status.set_xalign(0)
        toggle_row.append(self.keep_status)
        note = Gtk.Label(
            label=(
                "Uses a temporary GNOME idle-only inhibitor while on AC power. "
                "It does not change the global blanking delay, manual locking, suspend, lid-close, or battery settings."
            )
        )
        note.set_wrap(True)
        note.set_xalign(0)
        toggle_row.append(note)
        root.append(toggle_row)

        self.power_label = Gtk.Label(label=f"Power: {power_text(read_ac_online())}")
        self.power_label.set_xalign(0)
        root.append(self.power_label)

        self.connect("close-request", self._on_close)
        self._refresh_delay()
        self.update_keep_screen()
        GLib.timeout_add(500, self._on_timer)

    def _set_output(self, text):
        self.output_label.set_text(text)

    def _delay_preview_text(self):
        secs = self.settings.get_uint("idle-delay")
        return (
            f"GNOME screen-blanking delay: {fmt_seconds(secs)}.\n"
            "This ordinary delay applies on both AC and battery.\n"
            "Samwise Desktop leaves it unchanged unless you confirm a change in this app.\n"
            "The 'Keep screen on while plugged in' toggle does not change this delay."
        )

    def _refresh_delay(self):
        secs = self.settings.get_uint("idle-delay")
        self.delay_label.set_text(self._delay_preview_text())
        mins = max(1, min(120, round(secs / 60))) if secs else 1
        self.delay_spin.set_value(mins)

    def _on_quick_clicked(self, _button, action):
        self._set_output(self._run_action(action))

    def _run_action(self, action):
        if action == "drives":
            return get_drives_info()
        if action == "health":
            return get_health_info()
        if action == "blanking":
            return self._delay_preview_text()
        return f"Rejected action '{action}'."

    def _on_ask_clicked(self, *_args):
        q = clean_question(self.question_entry.get_text())
        if not q:
            self._set_output("Type a question first. The local model runs only when you ask.")
            return
        self.ask_button.set_sensitive(False)
        self._set_output("Thinking locally with Qwen2.5-3B...\nThe model is choosing one named action. It cannot run shell commands.")
        threading.Thread(target=self._ask_worker, args=(q,), daemon=True).start()

    def _ask_worker(self, q):
        try:
            action, _args = ask_model_for_action(q, self.proc_holder)
            log(f"model chose allowed action: {action}")
            text = self._run_action(action)
            extra = f"\n\nModel action (validated): {action}"
        except MissingModel as e:
            log(f"missing model: {e}")
            text = f"Local model unavailable.\n{e}\n\nQuick buttons still work without the model."
            extra = ""
        except ActionRejected as e:
            log(f"rejected model reply: {e}")
            text = f"Model action rejected. Nothing was run.\n{e}"
            extra = ""
        except Exception as e:
            log(f"model error: {e}")
            text = f"Local model error. Nothing was run.\n{e}"
            extra = ""
        GLib.idle_add(self._finish_ask, text + extra)

    def _finish_ask(self, text):
        if not self.closed:
            self._set_output(text)
            self.ask_button.set_sensitive(True)
        return False

    def _on_change_delay_clicked(self, *_args):
        old_secs = self.settings.get_uint("idle-delay")
        new_secs = int(self.delay_spin.get_value()) * 60
        if new_secs == old_secs:
            self._set_output(f"The ordinary delay is already {fmt_seconds(old_secs)}. Nothing changed.")
            return
        dlg = ConfirmDialog(self, old_secs, new_secs, lambda: self._apply_delay_change(new_secs))
        dlg.present()

    def _apply_delay_change(self, new_secs):
        old_secs = self.settings.get_uint("idle-delay")
        if self.previous_delay is None:
            self.previous_delay = old_secs
        _old, actual = set_idle_delay(self.settings, new_secs)
        if actual == new_secs:
            log(f"delay changed from {old_secs} to {actual} (previous {self.previous_delay} saved for undo)")
            self._set_output(
                f"Changed the ordinary screen-blanking delay from {fmt_seconds(old_secs)} to {fmt_seconds(actual)}.\n"
                "This applies on both AC and battery.\n"
                f"Previous value saved for Undo: {fmt_seconds(self.previous_delay)}."
            )
            self.undo_button.set_sensitive(True)
        else:
            self._set_output(
                f"Change could not be verified. Requested {fmt_seconds(new_secs)} but read back {fmt_seconds(actual)}."
            )
        self._refresh_delay()

    def _on_undo_clicked(self, *_args):
        if self.previous_delay is None:
            self._set_output("Nothing to undo.")
            return
        target = self.previous_delay
        cur = self.settings.get_uint("idle-delay")
        _prev, actual = restore_idle_delay(self.settings, target)
        if actual == target:
            log(f"delay restored from {cur} to {actual}")
            self.previous_delay = None
            self.undo_button.set_sensitive(False)
            self._set_output(
                f"Restored the ordinary screen-blanking delay to {fmt_seconds(actual)}.\n"
                "Restore verified. Previous value cleared."
            )
        else:
            self._set_output(
                f"Restore could not be verified. Requested {fmt_seconds(target)} but read back {fmt_seconds(actual)}."
            )
        self._refresh_delay()

    def _set_keep_status(self, text, css_class):
        for c in ("status-off", "status-active", "status-waiting", "status-error"):
            self.keep_status.remove_css_class(c)
        self.keep_status.add_css_class(css_class)
        self.keep_status.set_text(text)

    def _acquire_inhibitor(self):
        if self.inhibit_cookie is not None:
            return True, None
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            res = bus.call_sync(
                "org.gnome.SessionManager",
                "/org/gnome/SessionManager",
                "org.gnome.SessionManager",
                "Inhibit",
                GLib.Variant(
                    "(susu)",
                    ("samwise-desktop", 0, "Samwise Desktop: keep screen on while plugged in", 8),
                ),
                GLib.VariantType.new("(u)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            self.inhibit_cookie = int(res.unpack()[0])
            log(f"idle inhibitor acquired cookie={self.inhibit_cookie} flags=8")
            return True, None
        except Exception as e:
            log(f"idle inhibitor failed: {e}")
            return False, str(e)

    def _release_inhibitor(self):
        if self.inhibit_cookie is None:
            return
        cookie = self.inhibit_cookie
        self.inhibit_cookie = None
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync(
                "org.gnome.SessionManager",
                "/org/gnome/SessionManager",
                "org.gnome.SessionManager",
                "Uninhibit",
                GLib.Variant("(u)", (cookie,)),
                None,
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            log(f"idle inhibitor released cookie={cookie}")
        except Exception as e:
            log(f"idle inhibitor release failed: {e}")

    def update_keep_screen(self):
        active = bool(self.keep_switch.get_active())
        ac = read_ac_online()
        self.power_label.set_text(f"Power: {power_text(ac)}")
        self.keep_enabled = active
        if not active:
            self._release_inhibitor()
            state = "off"
            self._set_keep_status("Off. Screen blanking works normally.", "status-off")
        elif ac is None:
            self._release_inhibitor()
            state = "waiting"
            self._set_keep_status("Waiting: cannot detect AC power right now.", "status-waiting")
        elif not ac:
            self._release_inhibitor()
            state = "waiting"
            self._set_keep_status("Waiting for AC power. Screen can blank while on battery.", "status-waiting")
        else:
            ok, err = self._acquire_inhibitor()
            if ok:
                state = "active"
                self._set_keep_status("Active - screen stays on while plugged in.", "status-active")
            else:
                state = "limited"
                self._set_keep_status(
                    "Limited: this session could not add the idle-only inhibitor. No global setting was changed. "
                    + err,
                    "status-error",
                )
        if state != self.last_keep_state:
            log(f"keep-screen state: {state}")
            self.last_keep_state = state

    def _on_keep_switch_changed(self, *_args):
        self.update_keep_screen()

    def _on_timer(self):
        if self.closed:
            return False
        self.tick_count += 1
        if self.keep_switch.get_active():
            self.update_keep_screen()
        else:
            self.power_label.set_text(f"Power: {power_text(read_ac_online())}")
        if self.tick_count % 4 == 0:
            self.health_label.set_text(get_health_info())
        return True

    def _on_close(self, *_args):
        self.closed = True
        self._release_inhibitor()
        p = self.proc_holder.get("proc")
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        log("window closed, cleanup done")
        return False


class SamwiseApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.props.active_window
        if win is None:
            win = SamwiseWindow(self)
            log(f"started on {socket.gethostname()}")
        win.present()


def main():
    app = SamwiseApp()
    try:
        Gdk.set_allowed_backends("wayland,x11,*")
    except Exception:
        pass
    display = Gdk.Display.get_default()
    if display is not None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS, -1)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
