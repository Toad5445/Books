"""Creates the "Background Remover" shortcuts (desktop and Start menu) and
changes their icon. Windows only.

The shortcuts and the running window share one AppUserModelID, so a shortcut
pinned to the taskbar lights up when the app is open instead of showing a
second, generic Python button.
"""

from __future__ import annotations

import os
import sys

NAME = "Background Remover"
APP_ID = "Toad5445.BackgroundRemover"
HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = ("wand", "cutout", "photo")


def icon_path(icon: str) -> str:
    return os.path.join(HERE, "icons", f"{icon if icon in ICONS else ICONS[0]}.ico")


def _pythonw() -> str:
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return exe if os.path.exists(exe) else sys.executable


def _folders() -> dict[str, str]:
    appdata = os.environ.get("APPDATA", "")
    from win32com.shell import shell, shellcon

    desktop = shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0)
    return {
        "desktop": desktop,
        "start": os.path.join(appdata, r"Microsoft\Windows\Start Menu\Programs"),
        "pinned": os.path.join(appdata, r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"),
    }


def _write(path: str, icon: str) -> None:
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    link.SetPath(_pythonw())
    link.SetArguments(f'"{os.path.join(HERE, "app.py")}"')
    link.SetWorkingDirectory(HERE)
    link.SetIconLocation(icon_path(icon), 0)
    link.SetDescription("Remove the background from a picture")
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
    store.Commit()
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(path, 0)


def install(icon: str) -> None:
    """Create or refresh the desktop and Start menu shortcuts, and refresh a
    taskbar pin if there is one."""
    folders = _folders()
    for key in ("desktop", "start"):
        os.makedirs(folders[key], exist_ok=True)
        _write(os.path.join(folders[key], NAME + ".lnk"), icon)
    pinned = os.path.join(folders["pinned"], NAME + ".lnk")
    if os.path.exists(pinned):
        _write(pinned, icon)
    try:  # ask Explorer to redraw icons
        from win32com.shell import shell, shellcon

        shell.SHChangeNotify(shellcon.SHCNE_ASSOCCHANGED, shellcon.SHCNF_IDLIST, None, None)
    except Exception:
        pass


if __name__ == "__main__":
    import settings

    install(settings.load()["icon"])
    print(f'  Created "{NAME}" on your desktop and in the Start menu.')
