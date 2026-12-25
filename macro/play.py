import json
import re
import sys
import threading
import time
from pathlib import Path
from pynput import keyboard
import pyautogui

BASE_DIR = Path(__file__).resolve().parent
RECORDINGS_DIR = BASE_DIR / "Recordings"
LATEST_FILE = BASE_DIR / "recording.json"

START_DELAY_SEC = 5   # 5-second countdown before starting
LOOP_PAUSE_SEC = 0.1  # Tiny gap between loops (set to 0.0 for instant repeat)
SPEED = 1.0           # 1.0 = normal speed
DEBUG = False         # Set True to print skipped/failed events during playback

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0

VALID_MOUSE_BUTTONS = {"left", "right", "middle"}

KEY_ALIASES = {
    "ctrl_l": "ctrlleft",
    "ctrl_r": "ctrlright",
    "shift_l": "shiftleft",
    "shift_r": "shiftright",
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
    "return": "enter",
    "menu": "apps",
}


def canonical_key_name(raw_key) -> str | None:
    if not raw_key:
        return None
    name = str(raw_key).strip().lower()
    if name.startswith("key."):
        name = name.split(".", 1)[1]
    if name.startswith("vk_"):
        return None
    name = KEY_ALIASES.get(name, name)
    if len(name) == 1 and name.isupper():
        name = name.lower()
    return name


def countdown(seconds):
    for remaining in range(seconds, 0, -1):
        print(f"Starting in {remaining}s... (Press ESC anytime to stop)")
        time.sleep(1)


def wait_or_stop(seconds, stop_event):
    """Sleeps for `seconds`, but returns immediately if ESC is pressed."""
    return stop_event.wait(timeout=max(0.0, seconds))


def release_all(held_buttons: set[str], held_keys_by_id: dict[str, str], active_keys: set[str]):
    for btn in set(held_buttons) | VALID_MOUSE_BUTTONS:
        try:
            pyautogui.mouseUp(button=btn, _pause=False)
        except Exception:
            pass

    keys_to_release = set(held_keys_by_id.values()) | set(active_keys)
    for key_name in keys_to_release:
        if not key_name:
            continue
        try:
            pyautogui.keyUp(key_name, _pause=False)
        except Exception:
            pass

    held_buttons.clear()
    held_keys_by_id.clear()
    active_keys.clear()


def discover_macros(recordings_dir: Path) -> list[dict]:
    if not recordings_dir.exists():
        return []

    macros = []
    for entry in recordings_dir.iterdir():
        if not entry.is_dir():
            continue
        rec_file = entry / "recording.json"
        if not rec_file.exists():
            continue

        meta = {}
        meta_file = entry / "meta.json"
        if meta_file.exists():
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        meta = loaded
            except Exception:
                meta = {}

        try:
            mtime = rec_file.stat().st_mtime
        except OSError:
            mtime = 0.0

        macros.append({
            "name": entry.name,
            "path": rec_file,
            "created_at": meta.get("created_at", ""),
            "event_count": meta.get("event_count"),
            "mtime": mtime,
        })

    macros.sort(key=lambda m: m["mtime"], reverse=True)
    return macros


def prompt_for_macro(macros: list[dict]) -> Path | None:
    if not macros:
        print(f"No macros found in {RECORDINGS_DIR}.")
        if LATEST_FILE.exists():
            ans = input(f"Play fallback {LATEST_FILE.name}? [y/N]: ").strip().lower()
            if ans in ("y", "yes"):
                return LATEST_FILE
        return None

    print(f"\nAvailable macros in {RECORDINGS_DIR}:")
    for idx, m in enumerate(macros, start=1):
        details = []
        if m["event_count"] is not None:
            details.append(f"{m['event_count']} events")
        if m["created_at"]:
            details.append(m["created_at"])
        info = f" ({', '.join(details)})" if details else ""
        print(f"  {idx}. {m['name']}{info}")

    by_name = {m["name"].lower(): m["path"] for m in macros}

    while True:
        choice = input("\nEnter macro number or name (or 'q' to quit): ").strip()
        if not choice:
            continue
        if choice.lower() in ("q", "quit", "exit"):
            return None
        if choice.isdigit():
            num = int(choice)
            if 1 <= num <= len(macros):
                return macros[num - 1]["path"]
            print(f"Pick a number between 1 and {len(macros)}.")
            continue
        matched = by_name.get(choice.lower())
        if matched:
            return matched
        if re.match(r"^v?\d+$", choice.lower()):
            padded = f"v{int(choice.lower().lstrip('v')):03d}"
            if padded in by_name:
                return by_name[padded]
        print("Macro not found. Try again.")


def resolve_events_file(cli_arg: str | None) -> Path | None:
    macros = discover_macros(RECORDINGS_DIR)

    if cli_arg is None:
        return prompt_for_macro(macros)

    low = cli_arg.strip().lower()
    if low == "latest":
        if macros:
            return macros[0]["path"]
        return LATEST_FILE if LATEST_FILE.exists() else None

    for m in macros:
        if m["name"].lower() == low:
            return m["path"]

    candidate = RECORDINGS_DIR / cli_arg / "recording.json"
    if candidate.exists():
        return candidate

    p = Path(cli_arg)
    if p.is_dir() and (p / "recording.json").exists():
        return p / "recording.json"
    if p.exists():
        return p

    print(f"Could not find macro '{cli_arg}'.")
    return prompt_for_macro(macros)


def load_events(events_file: Path) -> list[dict]:
    try:
        with open(events_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        print(f"Failed to read {events_file}: {exc}")
        return []

    if not isinstance(data, list):
        print(f"{events_file} does not contain a JSON event list.")
        return []

    valid = [ev for ev in data if isinstance(ev, dict) and "type" in ev and "t" in ev]
    return valid


def safe_move(ev: dict):
    if "x" in ev and "y" in ev:
        try:
            pyautogui.moveTo(float(ev["x"]), float(ev["y"]), _pause=False)
        except Exception as exc:
            if DEBUG:
                print(f"[debug] move failed: {exc}")


def main():
    args = [a for a in sys.argv[1:] if a.lower() != "--debug"]
    debug = len(args) != len(sys.argv[1:]) or DEBUG

    cli_arg = args[0] if args else None
    events_file = resolve_events_file(cli_arg)
    if not events_file or not events_file.exists():
        print("No macro selected.")
        return

    events = load_events(events_file)
    if not events:
        print(f"{events_file} has no valid events to play.")
        return

    stop_event = threading.Event()

    def on_key_press(key):
        if key == keyboard.Key.esc:
            print("\nESC pressed — stopping...")
            stop_event.set()
            return False

    listener = keyboard.Listener(on_press=on_key_press)
    listener.start()

    held_buttons: set[str] = set()
    held_keys_by_id: dict[str, str] = {}
    active_keys: set[str] = set()

    try:
        print(f"Loaded {len(events)} events from {events_file}.")
        countdown(START_DELAY_SEC)

        loop_num = 1
        while not stop_event.is_set():
            print(f"--- Loop {loop_num} ---")
            prev_t = float(events[0]["t"])

            for i, ev in enumerate(events):
                if stop_event.is_set():
                    break

                ev_t = float(ev["t"])
                dt = (ev_t - prev_t) / max(SPEED, 0.01)
                if dt > 0 and wait_or_stop(dt, stop_event):
                    break
                prev_t = ev_t

                kind = ev["type"]
                if kind == "move":
                    safe_move(ev)

                elif kind == "click":
                    safe_move(ev)
                    btn = str(ev.get("button", "left")).lower()
                    if btn not in VALID_MOUSE_BUTTONS:
                        if debug:
                            print(f"[debug] skipping unsupported button '{btn}' at event {i}")
                        continue
                    pressed = bool(ev.get("pressed"))
                    try:
                        if pressed:
                            held_buttons.add(btn)
                            pyautogui.mouseDown(button=btn, _pause=False)
                        else:
                            held_buttons.discard(btn)
                            pyautogui.mouseUp(button=btn, _pause=False)
                    except Exception as exc:
                        if debug:
                            print(f"[debug] click failed ({btn}, {pressed}): {exc}")

                elif kind == "scroll":
                    safe_move(ev)
                    try:
                        pyautogui.scroll(int(ev.get("dy", 0)), _pause=False)
                    except Exception as exc:
                        if debug:
                            print(f"[debug] scroll failed: {exc}")

                elif kind == "key":
                    key_name = canonical_key_name(ev.get("key"))
                    if not key_name:
                        if debug:
                            print(f"[debug] skipping unmapped key {ev.get('key')} at event {i}")
                        continue

                    hold_id = str(ev.get("hold_id") or f"key:{key_name}")
                    pressed = bool(ev.get("pressed"))

                    try:
                        if pressed:
                            prev_name = held_keys_by_id.get(hold_id)
                            if prev_name and prev_name != key_name:
                                try:
                                    pyautogui.keyUp(prev_name, _pause=False)
                                except Exception:
                                    pass
                                active_keys.discard(prev_name)
                            held_keys_by_id[hold_id] = key_name
                            active_keys.add(key_name)
                            pyautogui.keyDown(key_name, _pause=False)
                        else:
                            release_name = held_keys_by_id.pop(hold_id, key_name)
                            active_keys.discard(release_name)
                            active_keys.discard(key_name)
                            pyautogui.keyUp(release_name, _pause=False)
                            if release_name != key_name:
                                try:
                                    pyautogui.keyUp(key_name, _pause=False)
                                except Exception:
                                    pass
                    except Exception as exc:
                        held_keys_by_id.pop(hold_id, None)
                        active_keys.discard(key_name)
                        if debug:
                            print(f"[debug] key failed ({key_name}, {pressed}): {exc}")

            release_all(held_buttons, held_keys_by_id, active_keys)

            if stop_event.is_set():
                break

            loop_num += 1
            if LOOP_PAUSE_SEC > 0 and wait_or_stop(LOOP_PAUSE_SEC, stop_event):
                break

    except pyautogui.FailSafeException:
        print("Stopped by PyAutoGUI corner failsafe.")
    except KeyboardInterrupt:
        print("\nStopped by Ctrl+C.")
    finally:
        stop_event.set()
        release_all(held_buttons, held_keys_by_id, active_keys)
        listener.stop()
        print("Done.")


if __name__ == "__main__":
    main()