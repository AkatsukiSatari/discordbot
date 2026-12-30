import getpass
import os
import re
import sys
import warnings
from pathlib import Path

from dotenv import load_dotenv, set_key


ENV_FILE = Path(__file__).with_name(".env")
load_dotenv(ENV_FILE)


def clean_token(raw: str) -> str:
    token = re.sub(r"^Bot\s+", "", raw.strip(), flags=re.I).strip()
    if not token:
        raise ValueError("Ô token đang trống. Nhấn Ctrl+V để dán.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token):
        raise ValueError("Kiểm tra lại bản sao từ mục Bot → Token. Không dùng ID, Public Key hay Client Secret.")
    return token


def _console_token() -> str:
    if not sys.stdin.isatty():
        raise SystemExit("Thiếu DISCORD_TOKEN. Mở start.bat để nhập token trên máy.")
    print("Dán token MỚI lấy từ trang Bot của Discord rồi nhấn Enter.")
    print("Ký tự sẽ được ẩn. Sau khi đăng nhập thành công, token sẽ được lưu vào .env trên máy.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            token = getpass.getpass("Discord Bot Token > ").strip()
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            raise SystemExit("Đã hủy nhập token.") from None
    try:
        return clean_token(token)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def prompt_token(*, rejected=False) -> str:
    if os.name != "nt":
        return _console_token()
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        return _console_token()
    try:
        window = tk.Tk()
    except tk.TclError:
        return _console_token()

    window.title("Discord Music Bot — Đăng nhập")
    window.resizable(False, False)
    frame = ttk.Frame(window, padding=22)
    frame.grid()
    ttk.Label(frame, text="Đăng nhập bot Discord", font=("Segoe UI", 15, "bold")).grid(sticky="w")
    ttk.Label(frame, text="Dán token từ Discord Developer Portal → Bot → Token bằng Ctrl+V.",
              wraplength=440).grid(sticky="w", pady=(10, 8))
    field = ttk.Entry(frame, show="●", width=58, exportselection=False)
    field.grid(sticky="ew", ipady=5)
    warning = ttk.Label(frame, foreground="#a32020", wraplength=440)
    warning.grid(sticky="w", pady=6)
    if rejected:
        warning.configure(text="Discord từ chối token vừa nhập. Hãy sao chép lại token mới nhất từ mục Bot.")
    ttk.Label(frame, text="Token chỉ được lưu vào .env trên máy sau khi Discord xác thực.",
              wraplength=440).grid(sticky="w")
    result = None

    def submit(event=None):
        nonlocal result
        try:
            result = clean_token(field.get())
        except ValueError as exc:
            warning.configure(text=str(exc))
            field.selection_range(0, "end")
            field.focus_set()
            return
        window.destroy()

    ttk.Button(frame, text="Đăng nhập", command=submit).grid(sticky="e", pady=(16, 0), ipadx=10)
    window.bind("<Return>", submit)
    window.bind("<Escape>", lambda event: window.destroy())
    window.after(100, field.focus_force)
    window.mainloop()
    if result is None:
        raise SystemExit(0)
    return result


def save_token(token: str) -> None:
    set_key(str(ENV_FILE), "DISCORD_TOKEN", token, quote_mode="never")


def optional_id(key: str) -> int | None:
    value = os.getenv(key, "").strip()
    if not value:
        return None
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise SystemExit(f"{key} trong .env phải là ID dạng số hoặc để trống.")
    return int(value)


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
WELCOME_CHANNEL_ID = optional_id("WELCOME_CHANNEL_ID")
TEST_GUILD_ID = optional_id("TEST_GUILD_ID")
