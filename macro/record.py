import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from pynput import keyboard, mouse
import pyautogui

BASE_DIR = Path(__file__).resolve().parent
RECORDINGS_DIR = BASE_DIR / "Recordings"
LATEST_FILE = BASE_DIR / "recording.json"

START_DELAY_SEC = 5       # 5-second countdown before recording or playback
LOOP_PAUSE_SEC = 0.1      # Pause between loops when looping

SPECIAL_KEY_MAP = {
    "ctrl": "ctrl",
    "ctrl_l": "ctrlleft",
    "ctrl_r": "ctrlright",
    "shift": "shift",
    "shift_l": "shiftleft",
    "shift_r": "shiftright",
    "alt": "alt",
    "alt_l": "altleft",
    "alt_r": "altright",
    "alt_gr": "altright",
    "cmd": "win",
    "cmd_l": "winleft",
    "cmd_r": "winright",
    "caps_lock": "capslock",
    "num_lock": "numlock",
    "scroll_lock": "scrolllock",
    "page_up": "pageup",
    "page_down": "pagedown",
    "print_screen": "printscreen",
    "esc": "esc",
    "enter": "enter",
    "return": "enter",
    "tab": "tab",
    "backspace": "backspace",
    "delete": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "space": "space",
    "menu": "apps",
}

VK_TO_PYAUTOGUI = {
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x10: "shift",
    0x11: "ctrl",
    0x12: "alt",
    0x13: "pause",
    0x14: "capslock",
    0x1B: "esc",
    0x20: "space",
    0x21: "pageup",
    0x22: "pagedown",
    0x23: "end",
    0x24: "home",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x2C: "printscreen",
    0x2D: "insert",
    0x2E: "delete",
    0x5B: "winleft",
    0x5C: "winright",
    0x5D: "apps",
    0x60: "num0",
    0x61: "num1",
    0x62: "num2",
    0x63: "num3",
    0x64: "num4",
    0x65: "num5",
    0x66: "num6",
    0x67: "num7",
    0x68: "num8",
    0x69: "num9",
    0x6A: "multiply",
    0x6B: "add",
    0x6D: "subtract",
    0x6E: "decimal",
    0x6F: "divide",
    0x70: "f1",
    0x71: "f2",
    0x72: "f3",
    0x73: "f4",
    0x74: "f5",
    0x75: "f6",
    0x76: "f7",
    0x77: "f8",
    0x78: "f9",
    0x79: "f10",
    0x7A: "f11",
    0x7B: "f12",
    0x90: "numlock",
    0x91: "scrolllock",
    0xA0: "shiftleft",
    0xA1: "shiftright",
    0xA2: "ctrlleft",
    0xA3: "ctrlright",
    0xA4: "altleft",
    0xA5: "altright",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}

SHIFT_CHAR_TO_BASE = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
    "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
    ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
}


def next_version_name(base_dir: Path) -> str:
    base_dir.mkdir(parents=True, exist_ok=True)
    max_num = 0
    for item in base_dir.iterdir():
        if item.is_dir():
            m = re.match(r"^v(\d+)", item.name)
            if m:
                max_num = max(max_num, int(m.group(1)))
    return f"v{max_num + 1:03d}"


def sanitize_macro_name(raw_name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", raw_name.strip())
    return cleaned.strip(" .")


def prompt_macro_name(base_dir: Path) -> Path:
    default_name = next_version_name(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)

    while True:
        raw = input(f"\nWhat do you want to name this macro? [{default_name}]: ").strip()
        name = default_name if not raw else sanitize_macro_name(raw)
        if not name:
            print("Invalid name. Try again.")
            continue

        target_dir = base_dir / name
        if not target_dir.exists():
            return target_dir

        choice = input(f"'{name}' already exists. [O]verwrite, [R]ename, or [A]uto-suffix? ").strip().lower()
        if choice in ("o", "overwrite"):
            return target_dir
        if choice in ("a", "auto"):
            i = 2
            while (base_dir / f"{name}_{i}").exists():
                i += 1
            return base_dir / f"{name}_{i}"


def normalize_key(key):
    """Returns (hold_id, pyautogui_key_name, meta) for accurate press/release pairing."""
    meta = {"repr": repr(key)}

    if isinstance(key, keyboard.Key):
        name = (key.name or "").lower()
        meta["name"] = name
        mapped = SPECIAL_KEY_MAP.get(name, name)
        return f"special:{name}", mapped or None, meta

    if isinstance(key, keyboard.KeyCode):
        char = key.char
        vk = getattr(key, "vk", None)
        meta["char"] = char
        meta["vk"] = vk

        if isinstance(vk, int) and vk in VK_TO_PYAUTOGUI:
            return f"vk:{vk}", VK_TO_PYAUTOGUI[vk], meta

        if isinstance(vk, int) and 0x41 <= vk <= 0x5A:
            return f"vk:{vk}", chr(vk).lower(), meta

        if isinstance(vk, int) and 0x30 <= vk <= 0x39:
            return f"vk:{vk}", chr(vk), meta

        if char is not None and char.isprintable():
            low = char.lower()
            mapped = SHIFT_CHAR_TO_BASE.get(low, low)
            hold_id = f"vk:{vk}" if isinstance(vk, int) else f"char:{mapped}"
            return hold_id, mapped, meta

        if char is not None and 1 <= ord(char) <= 26:
            ch = chr(ord("a") + ord(char) - 1)
            hold_id = f"vk:{vk}" if isinstance(vk, int) else f"char:{ch}"
            return hold_id, ch, meta

        if isinstance(vk, int):
            return f"vk:{vk}", None, meta

    return None, None, meta


def countdown(seconds, label):
    for remaining in range(seconds, 0, -1):
        print(f"{label} in {remaining}s...")
        time.sleep(1)


def wait_or_stop(seconds, stop_event):
    return stop_event.wait(timeout=max(0.0, seconds))


def release_all(held_buttons, held_keys_by_id):
    for btn in set(held_buttons) | {"left", "right", "middle"}:
        try:
            pyautogui.mouseUp(button=btn, _pause=False)
        except Exception:
            pass
    for key_name in set(held_keys_by_id.values()):
        if not key_name:
            continue
        try:
            pyautogui.keyUp(key_name, _pause=False)
        except Exception:
            pass
    held_buttons.clear()
    held_keys_by_id.clear()


def list_macros(base_dir: Path) -> list[Path]:
    if not base_dir.exists():
        return []
    return sorted(
        [d for d in base_dir.iterdir() if d.is_dir() and (d / "recording.json").exists()],
        key=lambda d: (d / "recording.json").stat().st_mtime,
        reverse=True,
    )


def resolve_play_file(spec: str | None) -> Path:
    macros = list_macros(RECORDINGS_DIR)

    if not spec:
        if macros:
            print(f"\nAvailable macros in {RECORDINGS_DIR}:")
            for idx, d in enumerate(macros, start=1):
                print(f"  {idx}. {d.name}")
            while True:
                choice = input("Enter macro number or name (or 'latest'): ").strip()
                if not choice or choice.lower() == "latest":
                    return macros[0] / "recording.json"
                if choice.isdigit() and 1 <= int(choice) <= len(macros):
                    return macros[int(choice) - 1] / "recording.json"
                match = next((d for d in macros if d.name.lower() == choice.lower()), None)
                if match:
                    return match / "recording.json"
                print("Macro not found. Try again.")
        return LATEST_FILE

    if spec.lower() == "latest":
        if macros:
            return macros[0] / "recording.json"
        return LATEST_FILE

    cleaned = spec.strip()
    if cleaned.isdigit():
        if 1 <= int(cleaned) <= len(macros):
            return macros[int(cleaned) - 1] / "recording.json"
        padded = f"v{int(cleaned):03d}"
        version_json = RECORDINGS_DIR / padded / "recording.json"
        if version_json.exists():
            return version_json

    version_json = RECORDINGS_DIR / cleaned / "recording.json"
    if version_json.exists():
        return version_json

    p = Path(spec)
    if p.is_dir():
        return p / "recording.json"
    return p


def record():
    countdown(START_DELAY_SEC, "Recording starts")

    events = []
    start = time.perf_counter()
    stop_flag = False
    mouse_controller = mouse.Controller()
    active_holds = {}
    active_mouse_holds = set()
    state_lock = threading.Lock()

    def elapsed():
        return time.perf_counter() - start

    def on_move(x, y):
        if stop_flag:
            return False
        events.append({"type": "move", "t": elapsed(), "x": x, "y": y})

    def on_click(x, y, button, pressed):
        if stop_flag:
            return False
        btn = button.name
        with state_lock:
            if pressed:
                if btn in active_mouse_holds:
                    return
                active_mouse_holds.add(btn)
            else:
                if btn not in active_mouse_holds:
                    return
                active_mouse_holds.discard(btn)
        state = "down" if pressed else "up"
        events.append({
            "type": "click",
            "t": elapsed(),
            "x": x,
            "y": y,
            "button": btn,
            "pressed": pressed,
        })
        print(f"[click {state}] {btn} at ({x}, {y})")

    def on_scroll(x, y, dx, dy):
        if stop_flag:
            return False
        events.append({
            "type": "scroll",
            "t": elapsed(),
            "x": x,
            "y": y,
            "dx": dx,
            "dy": dy,
        })

    def on_key_press(key):
        if stop_flag:
            return False
        if key == keyboard.Key.esc:
            return
        hold_id, key_name, meta = normalize_key(key)
        if not hold_id or not key_name:
            return

        with state_lock:
            if hold_id in active_holds:
                return
            active_holds[hold_id] = key_name

        x, y = mouse_controller.position
        events.append({
            "type": "key",
            "t": elapsed(),
            "hold_id": hold_id,
            "key": key_name,
            "meta": meta,
            "pressed": True,
            "x": x,
            "y": y,
        })
        print(f"[key down]   {key_name} ({hold_id}) at ({x}, {y})")

    def on_key_release(key):
        nonlocal stop_flag
        if key == keyboard.Key.esc:
            stop_flag = True
            return False

        hold_id, key_name, meta = normalize_key(key)
        with state_lock:
            if hold_id in active_holds:
                key_name = active_holds.pop(hold_id)
            elif not key_name:
                return

        x, y = mouse_controller.position
        events.append({
            "type": "key",
            "t": elapsed(),
            "hold_id": hold_id,
            "key": key_name,
            "meta": meta,
            "pressed": False,
            "x": x,
            "y": y,
        })
        print(f"[key up]     {key_name} ({hold_id}) at ({x}, {y})")

    print("Recording... Press ESC to stop.")
    mouse_listener = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll)
    key_listener = keyboard.Listener(on_press=on_key_press, on_release=on_key_release)

    mouse_listener.start()
    key_listener.start()
    key_listener.join()
    mouse_listener.stop()

    now_t = elapsed()
    x, y = mouse_controller.position
    with state_lock:
        for hold_id, key_name in active_holds.items():
            events.append({
                "type": "key",
                "t": now_t,
                "hold_id": hold_id,
                "key": key_name,
                "meta": {"flushed": True},
                "pressed": False,
                "x": x,
                "y": y,
            })
        active_holds.clear()

    macro_dir = prompt_macro_name(RECORDINGS_DIR)
    macro_dir.mkdir(parents=True, exist_ok=True)
    out_path = macro_dir / "recording.json"

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(events, f)

    meta_info = {
        "name": macro_dir.name,
        "version": macro_dir.name,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "event_count": len(events),
    }
    with open(macro_dir / "meta.json", "w", encoding="utf-8") as f:
        json.dump(meta_info, f, indent=2)

    LATEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(out_path, LATEST_FILE)
    print(f"Saved {len(events)} events to {out_path} (and updated {LATEST_FILE}).")


def play(speed=1.0, snap_on_key=True, loop=False, version_spec=None):
    in_path = resolve_play_file(version_spec)
    if not in_path.exists():
        print(f"Could not find {in_path}.")
        return

    with open(in_path, "r", encoding="utf-8") as f:
        events = json.load(f)

    if not events:
        print("No events to play.")
        return

    stop_event = threading.Event()

    def on_key_press(key):
        if key == keyboard.Key.esc:
            print("\nESC pressed — stopping...")
            stop_event.set()
            return False

    listener = keyboard.Listener(on_press=on_key_press)
    listener.start()

    held_buttons = set()
    held_keys_by_id = {}

    try:
        print(f"Loaded {len(events)} events from {in_path} ({speed}x speed).")
        countdown(START_DELAY_SEC, "Playback starts")

        loop_num = 1
        while not stop_event.is_set():
            if loop:
                print(f"--- Loop {loop_num} (ESC to stop) ---")
            prev_t = events[0]["t"]

            for ev in events:
                if stop_event.is_set():
                    break

                dt = (ev["t"] - prev_t) / speed
                if dt > 0 and wait_or_stop(dt, stop_event):
                    break
                prev_t = ev["t"]

                kind = ev["type"]
                if kind == "move":
                    pyautogui.moveTo(ev["x"], ev["y"], _pause=False)
                elif kind == "click":
                    pyautogui.moveTo(ev["x"], ev["y"], _pause=False)
                    btn = ev["button"]
                    if ev["pressed"]:
                        held_buttons.add(btn)
                        pyautogui.mouseDown(button=btn, _pause=False)
                    else:
                        held_buttons.discard(btn)
                        pyautogui.mouseUp(button=btn, _pause=False)
                elif kind == "scroll":
                    pyautogui.moveTo(ev["x"], ev["y"], _pause=False)
                    pyautogui.scroll(int(ev["dy"]), _pause=False)
                elif kind == "key":
                    key_name = ev.get("key")
                    if not key_name:
                        continue
                    hold_id = ev.get("hold_id") or f"key:{key_name}"
                    if snap_on_key and "x" in ev and "y" in ev:
                        pyautogui.moveTo(ev["x"], ev["y"], _pause=False)
                    try:
                        if ev["pressed"]:
                            held_keys_by_id[hold_id] = key_name
                            pyautogui.keyDown(key_name, _pause=False)
                        else:
                            release_name = held_keys_by_id.pop(hold_id, key_name)
                            pyautogui.keyUp(release_name, _pause=False)
                    except Exception:
                        held_keys_by_id.pop(hold_id, None)

            release_all(held_buttons, held_keys_by_id)

            if not loop or stop_event.is_set():
                break

            loop_num += 1
            if LOOP_PAUSE_SEC > 0 and wait_or_stop(LOOP_PAUSE_SEC, stop_event):
                break

    except pyautogui.FailSafeException:
        print("Playback aborted by failsafe.")
    except KeyboardInterrupt:
        print("\nStopped by Ctrl+C.")
    finally:
        stop_event.set()
        release_all(held_buttons, held_keys_by_id)
        listener.stop()
        print("Done.")


if __name__ == "__main__":
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else "record"
    if mode in ("play", "loop"):
        is_loop = mode == "loop"
        version_arg = None
        spd = 1.0
        flags = set()

        for arg in sys.argv[2:]:
            low = arg.lower()
            if low in ("no-snap", "loop"):
                flags.add(low)
            elif re.match(r"^v?\d+$", low):
                version_arg = arg
            else:
                try:
                    spd = float(arg)
                except ValueError:
                    version_arg = arg

        play(
            speed=spd,
            snap_on_key=("no-snap" not in flags),
            loop=is_loop or ("loop" in flags),
            version_spec=version_arg,
        )
    else:
        record()