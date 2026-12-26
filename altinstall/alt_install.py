# -*- coding: utf-8 -*-
"""
Food Quest -> iPhone через AltServer (SideLoad .ipa) — автономный установщик.

Сам находит живой значок AltServer в трее (перебирая безымянные иконки в панели
скрытых значков), открывает Sideload .ipa, выбирает iPhone, IPA, вводит Apple ID
из %LOCALAPPDATA%\\AltAutoRenew\\config.json (пароль расшифровывается DPAPI),
ждёт установки и проверяет версию приложения на устройстве.

Запуск:
  python alt_install.py --status
  python alt_install.py --ipa "C:\\...\\FoodQuest.ipa" --expect-version 3.1.0 --expect-build 6
"""
import argparse
import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pyautogui
import win32con
import win32crypt
import win32gui
import win32process
from pywinauto import Desktop
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.usbmux import list_devices

ALTSERVER = r"C:\Program Files (x86)\AltServer\AltServer.exe"
CFG_PATH = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AltAutoRenew" / "config.json"
BUNDLE_SUB = "mrsusanin.foodquest"


def out(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ device helpers

async def _list_usb():
    devs = await list_devices()
    return [d.serial for d in devs if getattr(d, "is_usb", False)]


def usb_devices():
    try:
        return asyncio.run(_list_usb())
    except Exception as e:
        return []


async def _lookup_apps():
    serials = await _list_usb()
    if not serials:
        return None
    lk = await create_using_usbmux(serial=serials[0])
    try:
        async with InstallationProxyService(lockdown=lk) as ip:
            apps = await ip.lookup({"ApplicationType": "User"})
        for bid, info in (apps or {}).items():
            if BUNDLE_SUB in (bid or "").lower():
                return {"bid": bid, "name": info.get("CFBundleDisplayName"), "version": info.get("CFBundleShortVersionString"), "build": info.get("CFBundleVersion")}
        return {}
    finally:
        try:
            await lk.close()
        except Exception:
            pass


def app_on_device():
    try:
        return asyncio.run(_lookup_apps())
    except Exception as e:
        return None


# ------------------------------------------------------------------ windows helpers

class Win:
    __slots__ = ("hwnd", "cls", "title", "rect")

    def __init__(self, hwnd, cls, title, rect):
        self.hwnd = hwnd
        self.cls = cls
        self.title = title
        self.rect = rect

    def __repr__(self):
        return "Win(%s, %r, %s)" % (self.cls, self.title[:40], self.rect)


def visible_windows(pid):
    res = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        if wpid != pid:
            return
        try:
            cls = win32gui.GetClassName(hwnd)
            title = win32gui.GetWindowText(hwnd) or ""
            rect = win32gui.GetWindowRect(hwnd)
        except Exception:
            return
        res.append(Win(hwnd, cls, title, rect))

    win32gui.EnumWindows(cb, None)
    return res


def child_controls(hwnd):
    res = []

    def cb(c, _):
        try:
            res.append({
                "hwnd": c,
                "cls": win32gui.GetClassName(c),
                "text": win32gui.GetWindowText(c) or "",
                "rect": win32gui.GetWindowRect(c),
                "cid": win32gui.GetDlgCtrlID(c),
                "visible": bool(win32gui.IsWindowVisible(c)),
                "enabled": bool(win32gui.IsWindowEnabled(c)),
            })
        except Exception:
            pass

    win32gui.EnumChildWindows(hwnd, cb, None)
    return res


def click_control(hwnd):
    try:
        win32gui.SendMessage(hwnd, win32con.BM_CLICK, 0, 0)
    except Exception:
        pass


def mouse_click_control(hwnd, parent=None):
    """Запасной вариант: клик мышью по центру кнопки (родитель на передний план)."""
    try:
        if parent:
            win32gui.ShowWindow(parent, win32con.SW_SHOW)
            try:
                win32gui.SetForegroundWindow(parent)
            except Exception:
                pass
            time.sleep(0.2)
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        pyautogui.moveTo((l + r) // 2, (t + b) // 2)
        time.sleep(0.1)
        pyautogui.click()
    except Exception:
        pass


# ------------------------------------------------------------------ AltServer helpers

def altserver_pid():
    for p in psutil.process_iter(["name", "pid"]):
        if (p.info.get("name") or "").lower() == "altserver.exe":
            return p.info["pid"]
    return None


def ensure_altserver():
    pid = altserver_pid()
    if pid:
        return pid
    if not os.path.isfile(ALTSERVER):
        return None
    try:
        subprocess.Popen([ALTSERVER], cwd=os.path.dirname(ALTSERVER), close_fds=True, creationflags=0x08000000)
    except Exception as e:
        out("не удалось запустить AltServer:", e)
        return None
    for _ in range(40):
        time.sleep(0.4)
        pid = altserver_pid()
        if pid:
            time.sleep(1.5)
            return pid
    return None


def ensure_overflow_open(timeout=3.5):
    ov = win32gui.FindWindow("NotifyIconOverflowWindow", None)
    if ov and win32gui.IsWindowVisible(ov):
        return True
    pt = None
    try:
        tray = Desktop(backend="uia").window(class_name="Shell_TrayWnd")
        for e in tray.descendants():
            info = e.element_info
            name = info.name or ""
            if info.automation_id == "1502" or "Шеврон" in name or "Chevron" in name:
                r = info.rectangle
                pt = ((r.left + r.right) // 2, (r.top + r.bottom) // 2)
                break
    except Exception as e:
        out("UIA chevron:", e)
    if pt is None:
        tray = win32gui.FindWindow("Shell_TrayWnd", None)
        if not tray:
            return False
        l, t, r, b = win32gui.GetWindowRect(tray)
        pt = (r - 261, b - 20)
    pyautogui.moveTo(pt[0] - 2, pt[1])
    time.sleep(0.12)
    pyautogui.moveTo(pt[0], pt[1])
    time.sleep(0.12)
    pyautogui.click()
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.15)
        ov = win32gui.FindWindow("NotifyIconOverflowWindow", None)
        if ov and win32gui.IsWindowVisible(ov):
            time.sleep(0.25)
            return True
    return False


def overflow_candidates():
    ov = win32gui.FindWindow("NotifyIconOverflowWindow", None)
    res = []
    if not ov:
        return res
    try:
        w = Desktop(backend="uia").window(handle=ov)
        for e in w.descendants():
            info = e.element_info
            if info.control_type == "Button" and not (info.name or "").strip():
                r = info.rectangle
                res.append(((r.left + r.right) // 2, (r.top + r.bottom) // 2))
    except Exception as e:
        out("UIA candidates:", e)
    return res


def wait_menu(pid, timeout=2.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in visible_windows(pid):
            if w.cls == "#32768":
                l, t, r, b = w.rect
                if (r - l) >= 150 and (b - t) >= 70:
                    return w
        time.sleep(0.1)
    return None


def open_sideload_menu(pid):
    tried = set()
    for _round in range(10):
        if not ensure_overflow_open():
            out("панель скрытых значков не открылась")
            return None
        cands = [c for c in overflow_candidates() if c not in tried]
        if not cands:
            out("кандидаты в трее закончились")
            return None
        for (cx, cy) in cands:
            tried.add((cx, cy))
            out("пробую иконку:", (cx, cy))
            pyautogui.keyDown("shift")
            time.sleep(0.12)
            pyautogui.moveTo(cx - 1, cy)
            time.sleep(0.1)
            pyautogui.mouseDown()
            time.sleep(0.06)
            pyautogui.mouseUp()
            time.sleep(0.35)
            pyautogui.keyUp("shift")
            menu = wait_menu(pid)
            if menu:
                out("меню AltServer открылось:", menu.rect)
                return menu
            out("  не живая иконка AltServer (призрак) — пробую следующую")
            time.sleep(0.12)
    return None


def cleanup(pid):
    for _ in range(4):
        ws = visible_windows(pid)
        menus = [w for w in ws if w.cls == "#32768"]
        dlgs = [w for w in ws if w.cls == "#32770"]
        if not menus and not dlgs:
            return
        if menus:
            try:
                pyautogui.press("esc")
            except Exception:
                pass
            time.sleep(0.2)
        for w in dlgs:
            if not win32gui.IsWindowVisible(w.hwnd):
                continue
            kids = child_controls(w.hwnd)
            b = next((k for k in kids if k["cls"] == "Button" and k["visible"] and k["text"].strip().lower().replace("&", "") in ("cancel", "отмена", "ок", "ok", "закрыть", "close")), None)
            if b:
                click_control(b["hwnd"])
            else:
                try:
                    win32gui.PostMessage(w.hwnd, win32con.WM_CLOSE, 0, 0)
                except Exception:
                    pass
            time.sleep(0.35)


# ------------------------------------------------------------------ main flow

def decrypt_password(token):
    raw = base64.b64decode(token)
    _, data = win32crypt.CryptUnprotectData(raw, None, None, None, 0)
    return data.decode("utf-8")


def handle_dialog(pid, w):
    """Читает сообщение диалога, нажимает кнопку. Возвращает (kind, text): kind ok/fail/info."""
    kids = child_controls(w.hwnd)
    statics = [k["text"].strip() for k in kids if k["cls"] == "Static" and k["text"].strip()]
    btns = [k for k in kids if k["cls"] == "Button" and k["visible"]]
    text = (w.title + "\n" + "\n".join(statics)).strip()
    low = text.lower()
    b = None
    for cand in btns:
        t = cand["text"].strip().lower().replace("&", "")
        if t in ("ок", "ok", "да", "yes", "закрыть", "close", "продолжить", "continue"):
            b = cand
            break
    if b is None and btns:
        b = btns[0]
    if b:
        click_control(b["hwnd"])
        time.sleep(0.35)
    if re.search(r"successfully installed|успешно установлен", low):
        return "ok", text
    return "fail", text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ipa", default="")
    ap.add_argument("--expect-version", default="")
    ap.add_argument("--expect-build", default="")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--timeout", type=float, default=300)
    args = ap.parse_args()

    cwd = os.path.dirname(os.path.abspath(__file__))
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    serials = usb_devices()
    out("USB iPhone:", serials)
    app = app_on_device()
    out("Приложение на iPhone:", app if app is not None else "нет связи")
    if args.status or not args.ipa:
        return 0 if serials else 2
    if not serials:
        out("ОШИБКА: iPhone не найден по USB. Подключи кабель, разблокируй iPhone и нажми «Доверять».")
        return 2

    ipa = os.path.abspath(args.ipa)
    if not os.path.isfile(ipa):
        out("ОШИБКА: нет файла IPA:", ipa)
        return 2
    out("IPA:", ipa, os.path.getsize(ipa), "байт")

    try:
        cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
        email = cfg.get("email", "")
        password = decrypt_password(cfg.get("password_enc", ""))
    except Exception as e:
        out("ОШИБКА: не прочитать Apple ID из", CFG_PATH, e)
        return 2
    if not email or not password:
        out("ОШИБКА: в конфиге нет Apple ID / пароля")
        return 2
    out("Apple ID:", email)

    pid = ensure_altserver()
    if not pid:
        out("ОШИБКА: AltServer не найден/не запускается")
        return 1
    out("AltServer pid:", pid)

    cleanup(pid)
    menu = open_sideload_menu(pid)
    if not menu:
        out("ОШИБКА: меню AltServer не открылось")
        cleanup(pid)
        return 1

    x0, y0, _x1, _y1 = menu.rect
    row_y = y0 + 35
    pyautogui.moveTo(x0 + 35, row_y)
    time.sleep(0.18)
    pyautogui.moveTo(x0 + 72, row_y)
    sub = None
    t0 = time.time()
    while time.time() - t0 < 2.5:
        for w in visible_windows(pid):
            if w.cls == "#32768" and w.hwnd != menu.hwnd:
                l, t, r, b = w.rect
                if 30 <= (r - l) <= 240 and 15 <= (b - t) <= 120:
                    sub = w
                    break
        if sub:
            break
        time.sleep(0.08)
    if not sub:
        out("ОШИБКА: подменю устройств не открылось")
        cleanup(pid)
        return 1
    sx0, sy0, sx1, sy1 = sub.rect
    cx, cy = (sx0 + sx1) // 2, (sy0 + sy1) // 2
    pyautogui.moveTo(cx - 6, cy)
    time.sleep(0.12)
    pyautogui.click(cx, cy)
    time.sleep(0.45)
    out("устройство выбрано, жду выбор IPA")

    # --- диалог выбора файла
    dlg = None
    t0 = time.time()
    while time.time() - t0 < 8:
        time.sleep(0.2)
        for w in visible_windows(pid):
            if w.cls == "#32770":
                kids = child_controls(w.hwnd)
                if any(k["cls"] == "Edit" and k["cid"] == 1148 for k in kids):
                    dlg = w.hwnd
                    break
        if dlg:
            break
    if not dlg:
        out("ОШИБКА: диалог выбора IPA не появился")
        cleanup(pid)
        return 1
    ok = False
    for _attempt in range(3):
        kids = child_controls(dlg)
        edits = [k for k in kids if k["cls"] == "Edit" and k["cid"] == 1148]
        btns = [k for k in kids if k["cls"] == "Button" and k["cid"] == 1 and k["visible"]]
        if not edits or not btns:
            break
        try:
            win32gui.SendMessage(edits[0]["hwnd"], win32con.WM_SETTEXT, 0, ipa)
        except Exception as e:
            out("  WM_SETTEXT:", e)
        time.sleep(0.45)
        click_control(btns[0]["hwnd"])
        t0 = time.time()
        while time.time() - t0 < 2.5:
            time.sleep(0.15)
            if not win32gui.IsWindow(dlg) or not win32gui.IsWindowVisible(dlg):
                ok = True
                break
        if ok:
            break
        mouse_click_control(btns[0]["hwnd"], dlg)
        t0 = time.time()
        while time.time() - t0 < 2.5:
            time.sleep(0.15)
            if not win32gui.IsWindow(dlg) or not win32gui.IsWindowVisible(dlg):
                ok = True
                break
        if ok:
            break
    if not ok:
        out("ОШИБКА: не удалось выбрать IPA в диалоге")
        cleanup(pid)
        return 1
    out("IPA выбран, жду окно входа Apple ID")

    # --- окно входа
    login = None
    t0 = time.time()
    while time.time() - t0 < 9:
        for w in visible_windows(pid):
            if w.cls == "#32770" and "apple id and password" in (w.title or "").lower():
                login = w
                break
        if login:
            break
        # возможно уже диалог-сообщение
        for w in visible_windows(pid):
            if w.cls == "#32770" and w.title and "apple id" not in w.title.lower():
                out("неожиданный диалог:", repr(w.title))
                kind, text = handle_dialog(pid, w)
                out(" ", kind, repr(text[:400]))
                cleanup(pid)
                return 1
        time.sleep(0.12)
    if not login:
        out("ОШИБКА: окно входа AltServer не появилось")
        cleanup(pid)
        return 1

    kids = child_controls(login.hwnd)
    edits = sorted([k for k in kids if k["cls"] == "Edit" and k["visible"] and k["enabled"]], key=lambda k: k["rect"][1])
    btns = [k for k in kids if k["cls"] == "Button" and k["visible"]]
    if len(edits) < 2:
        out("ОШИБКА: в окне входа не найдены поля")
        cleanup(pid)
        return 1
    win32gui.SendMessage(edits[0]["hwnd"], win32con.WM_SETTEXT, 0, email)
    win32gui.SendMessage(edits[1]["hwnd"], win32con.WM_SETTEXT, 0, password)
    time.sleep(0.3)
    btn = None
    for b in btns:
        if b["text"].strip().lower().replace("&", "") in ("install", "установить", "sign in", "войти"):
            btn = b
            break
    if btn is None:
        btn = next((b for b in btns if b["cid"] == 1), None)
    if btn is None:
        out("ОШИБКА: не найдена кнопка Install")
        cleanup(pid)
        return 1
    out("вход выполнен, жму", repr(btn["text"]), "и ждём установку…")
    click_control(btn["hwnd"])
    t0 = time.time()
    while time.time() - t0 < 3:
        time.sleep(0.1)
        if not win32gui.IsWindow(login.hwnd) or not win32gui.IsWindowVisible(login.hwnd):
            break
    else:
        mouse_click_control(btn["hwnd"], login.hwnd)
        time.sleep(1.0)

    # --- ожидание установки
    deadline = time.time() + args.timeout
    last_log = 0
    while time.time() < deadline:
        for w in visible_windows(pid):
            if w.cls == "#32770":
                kind, text = handle_dialog(pid, w)
                out("AltServer:", kind, repr(text[:500]))
                if kind == "ok":
                    cleanup(pid)
                    return 0
                if re.search(r"verification code|two-factor|код подтверждения", text, re.I):
                    cleanup(pid)
                    return 3
                cleanup(pid)
                return 1
        app = app_on_device()
        if app and app.get("version"):
            ver_ok = (not args.expect_version) or app.get("version") == args.expect_version
            bld_ok = (not args.expect_build) or str(app.get("build")) == str(args.expect_build)
            if ver_ok and bld_ok:
                out("УСТАНОВЛЕНО:", app)
                time.sleep(1.2)
                cleanup(pid)
                return 0
        if time.time() - last_log > 10:
            last_log = time.time()
            out("  ждём… осталось %d с; на устройстве: %s" % (deadline - time.time(), app))
        time.sleep(1.0)
    out("ОШИБКА: таймаут ожидания установки")
    cleanup(pid)
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
