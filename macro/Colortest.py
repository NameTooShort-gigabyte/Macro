
import pyautogui
from pynput import keyboard

def on_press(key):
    if key == keyboard.Key.esc:
        x, y = pyautogui.position()
        r, g, b = pyautogui.screenshot().getpixel((x, y))[:3]

        hex_color = f"#{r:02X}{g:02X}{b:02X}"

        print(f"Cursor position: ({x}, {y})")
        print(f"Cursor color: {hex_color}")
        print("-" * 30)

print("Press ESC to detect the HEX color under your cursor!")

with keyboard.Listener(on_press=on_press) as listener:
    listener.join()
