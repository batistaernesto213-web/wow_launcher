"""
Lanzador WoW 3.3.5a - elige servidor (realmlist) y cuenta.
Colócalo en la carpeta de Wow.exe y ejecútalo (python wow_launcher.py)
o compílalo con build.bat (PyInstaller).
Las contraseñas se guardan cifradas con DPAPI (solo tu usuario de Windows puede leerlas).

NOVEDAD: tras pulsar JUGAR el lanzador se queda abierto como panel pequeño.
Cuando el juego esté en la pantalla de login, elige la cuenta en el panel y
se escribe usuario y contraseña en el login (solo si WoW está en primer plano).
"""
import json
import os
import subprocess
import sys
import threading
import time
import base64
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import ctypes
from ctypes import wintypes as W

BASE = os.path.dirname(os.path.abspath(sys.argv[0]))
CFG = os.path.join(BASE, "launcher_config.json")
WOW = os.path.join(BASE, "Wow.exe")


# ---------------------------------------------------------------- DPAPI
class BLOB(ctypes.Structure):
    _fields_ = [("cbData", W.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(b):
    buf = ctypes.create_string_buffer(b, len(b))
    return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _run(fn, data):
    blob_in, _keep = _blob(data)
    out = BLOB()
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI error")
    res = ctypes.string_at(out.pbData, out.cbData)
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return res


def protect(text):
    return base64.b64encode(
        _run(ctypes.windll.crypt32.CryptProtectData, text.encode())).decode()


def unprotect(s):
    return _run(ctypes.windll.crypt32.CryptUnprotectData,
                base64.b64decode(s)).decode()


# ---------------------------------------------------------------- SendInput
ULONG_PTR = ctypes.c_size_t


class MI(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD),
                ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KI(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class IU(ctypes.Union):
    _fields_ = [("mi", MI), ("ki", KI)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", IU)]


def _send(vk=0, sc=0, flags=0):
    i = INPUT(1, IU(ki=KI(vk, sc, flags, 0, 0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def key(vk):
    _send(vk=vk)
    _send(vk=vk, flags=2)
    time.sleep(0.05)


def type_text(t):
    for ch in t:
        _send(sc=ord(ch), flags=4)   # KEYEVENTF_UNICODE
        _send(sc=ord(ch), flags=6)   # UNICODE | KEYUP
        time.sleep(0.03)


def find_wow_window():
    return ctypes.windll.user32.FindWindowW(None, "World of Warcraft")


def auto_login(user, pwd, delay, wait_window=60):
    """Escribe usuario/contraseña en el login de WoW.
    Devuelve None si todo fue bien o un texto con el error."""
    end = time.time() + wait_window
    hwnd = 0
    while time.time() < end and not hwnd:
        hwnd = find_wow_window()
        if not hwnd:
            time.sleep(0.5)
    if not hwnd:
        return "No encuentro la ventana de WoW."
    time.sleep(delay)
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    time.sleep(0.5)
    # Seguridad: nunca escribir la contraseña si WoW no tiene el foco.
    if ctypes.windll.user32.GetForegroundWindow() != hwnd:
        return "WoW no está en primer plano; no escribí nada."
    for _ in range(40):
        key(8)                     # borrar usuario anterior
    type_text(user)
    key(9)                         # Tab
    for _ in range(40):
        key(8)
    type_text(pwd)
    key(13)                        # Enter
    return None


# ---------------------------------------------------------------- config
def load():
    if os.path.exists(CFG):
        with open(CFG, encoding="utf-8") as f:
            return json.load(f)
    return {"delay": 8, "servers": []}


def save(c):
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=2, ensure_ascii=False)


def write_realmlist(ip):
    data = os.path.join(BASE, "Data")
    written = False
    if os.path.isdir(data):
        for d in os.listdir(data):
            p = os.path.join(data, d)
            if not os.path.isdir(p) or len(d) != 4 or not d[:2].islower():
                continue
            with open(os.path.join(p, "realmlist.wtf"), "w") as f:
                f.write(f"set realmlist {ip}\nset patchlist {ip}\n")
            written = True
    if not written:
        raise FileNotFoundError(
            "No encontré Data/<locale>/ (¿está en la carpeta del juego?)")


# ---------------------------------------------------------------- UI
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WoW 3.3.5a Launcher")
        self.geometry("460x360")
        self.cfg = load()
        self.proc = None            # proceso de Wow.exe en ejecución
        self.msg = None             # mensaje desde el hilo de login
        self.logging_in = False

        # ---- vista principal
        self.main = ttk.Frame(self, padding=10)
        self.main.pack(fill="both", expand=True)

        ttk.Label(self.main, text="Servidor").pack(anchor="w")
        row = ttk.Frame(self.main)
        row.pack(fill="x", pady=(0, 8))
        self.cb = ttk.Combobox(row, state="readonly")
        self.cb.pack(side="left", fill="x", expand=True)
        self.cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_acc())
        ttk.Button(row, text="+", width=3, command=self.add_server).pack(side="left", padx=2)
        ttk.Button(row, text="Borrar", command=self.del_server).pack(side="left")

        ttk.Label(self.main, text="Cuentas").pack(anchor="w")
        self.lb = tk.Listbox(self.main, exportselection=False, height=6)
        self.lb.pack(fill="both", expand=True)
        row2 = ttk.Frame(self.main)
        row2.pack(fill="x", pady=4)
        ttk.Button(row2, text="+ Cuenta", command=self.add_acc).pack(side="left")
        ttk.Button(row2, text="Borrar", command=self.del_acc).pack(side="left", padx=4)

        self.auto = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.main, text="Login automático (con la cuenta seleccionada)",
                        variable=self.auto).pack(anchor="w")
        ttk.Button(self.main, text="JUGAR", command=self.play).pack(fill="x", pady=(8, 0))

        # ---- vista de login (se muestra mientras el juego está abierto)
        self.panel = ttk.Frame(self, padding=10)
        self.panel_title = ttk.Label(self.panel, text="", font=("Segoe UI", 10, "bold"))
        self.panel_title.pack(anchor="w")
        ttk.Label(self.panel, justify="left", foreground="#a00",
                  text="Úsalo SOLO en la pantalla de login del juego.\n"
                       "Elige la cuenta y pulsa el botón.").pack(anchor="w", pady=(2, 6))
        self.lb2 = tk.Listbox(self.panel, exportselection=False, height=6)
        self.lb2.pack(fill="both", expand=True)
        self.lb2.bind("<Double-Button-1>", lambda e: self.login_selected())
        self.btn_login = ttk.Button(self.panel, text="Escribir cuenta en el login",
                                    command=self.login_selected)
        self.btn_login.pack(fill="x", pady=(8, 2))
        ttk.Button(self.panel, text="Cerrar WoW y cambiar de servidor",
                   command=self.close_game).pack(fill="x")

        self.refresh_srv()
        self.after(500, self._tick)

    # ---------- datos
    def cur_srv(self):
        i = self.cb.current()
        return self.cfg["servers"][i] if 0 <= i < len(self.cfg["servers"]) else None

    def refresh_srv(self):
        self.cb["values"] = [f'{s["name"]} ({s["ip"]})' for s in self.cfg["servers"]]
        if self.cfg["servers"]:
            if self.cb.current() < 0:
                self.cb.current(0)
        else:
            self.cb.set("")
        self.refresh_acc()

    def refresh_acc(self):
        self.lb.delete(0, "end")
        s = self.cur_srv()
        if s:
            for a in s.get("accounts", []):
                self.lb.insert("end", a["user"])

    def add_server(self):
        n = simpledialog.askstring("Servidor", "Nombre:", parent=self)
        ip = n and simpledialog.askstring("Servidor", "IP o dominio (realmlist):", parent=self)
        if n and ip:
            self.cfg["servers"].append({"name": n.strip(), "ip": ip.strip(), "accounts": []})
            save(self.cfg)
            self.cb["values"] = [f'{s["name"]} ({s["ip"]})' for s in self.cfg["servers"]]
            self.cb.current(len(self.cfg["servers"]) - 1)
            self.refresh_acc()

    def del_server(self):
        s = self.cur_srv()
        if s and messagebox.askyesno("Servidor", f'¿Borrar "{s["name"]}"?'):
            self.cfg["servers"].remove(s)
            save(self.cfg)
            self.cb.set("")
            self.refresh_srv()

    def add_acc(self):
        s = self.cur_srv()
        if not s:
            return
        u = simpledialog.askstring("Cuenta", "Usuario:", parent=self)
        p = u and simpledialog.askstring("Cuenta", "Contraseña:", show="*", parent=self)
        if u and p:
            s.setdefault("accounts", []).append({"user": u.strip(), "pass": protect(p)})
            save(self.cfg)
            self.refresh_acc()

    def del_acc(self):
        s, sel = self.cur_srv(), self.lb.curselection()
        if s and sel:
            del s["accounts"][sel[0]]
            save(self.cfg)
            self.refresh_acc()

    # ---------- jugar
    def play(self):
        s = self.cur_srv()
        if not s:
            messagebox.showwarning("Falta", "Añade un servidor primero.")
            return
        if not os.path.exists(WOW):
            messagebox.showerror("Error", "No encuentro Wow.exe junto al lanzador.")
            return
        try:
            write_realmlist(s["ip"])
            self.proc = subprocess.Popen([WOW], cwd=BASE)
        except Exception as e:
            messagebox.showerror("Error", str(e))
            return
        sel = self.lb.curselection()
        if self.auto.get() and sel:
            self.start_login(s["accounts"][sel[0]], self.cfg.get("delay", 8))
        self.show_panel(s)

    def show_panel(self, s):
        self.main.pack_forget()
        self.panel_title.config(text=f'Juego abierto: {s["name"]}')
        self.lb2.delete(0, "end")
        for a in s.get("accounts", []):
            self.lb2.insert("end", a["user"])
        self.panel.pack(fill="both", expand=True)
        self.geometry("320x300")
        self.attributes("-topmost", True)

    def show_main(self):
        self.panel.pack_forget()
        self.main.pack(fill="both", expand=True)
        self.geometry("460x360")
        self.attributes("-topmost", False)
        self.proc = None

    def close_game(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno("WoW", "¿Cerrar el juego?"):
                return
            self.proc.terminate()
        self.show_main()

    # ---------- login en el juego
    def login_selected(self):
        s, sel = self.cur_srv(), self.lb2.curselection()
        if not s or not sel:
            messagebox.showinfo("Cuenta", "Elige una cuenta de la lista.")
            return
        self.start_login(s["accounts"][sel[0]], 0.5)

    def start_login(self, acc, delay):
        if self.logging_in:
            return
        try:
            user, pwd = acc["user"], unprotect(acc["pass"])
        except Exception as e:
            messagebox.showerror("Error", f"No pude leer la contraseña: {e}")
            return
        self.logging_in = True
        self.btn_login.state(["disabled"])

        def work():
            try:
                self.msg = auto_login(user, pwd, delay) or ""
            except Exception as e:      # noqa
                self.msg = str(e)
        threading.Thread(target=work, daemon=True).start()

    def _tick(self):
        if self.msg is not None:
            m, self.msg = self.msg, None
            self.logging_in = False
            self.btn_login.state(["!disabled"])
            if m:
                messagebox.showwarning("Login", m)
        if self.proc is not None and self.proc.poll() is not None:
            self.show_main()           # el juego se cerró
        self.after(500, self._tick)


if __name__ == "__main__":
    App().mainloop()
