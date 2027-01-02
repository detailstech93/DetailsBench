"""Entry point for DetailsBench."""

import sys
import os

# Add the project root to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# an update cut off half-way is put right first (app/update/unfinished.py); not by the helpers below
if __name__ == "__main__" and len(sys.argv) == 1 and not os.environ.pop("DETAILSBENCH_REPAIRED", None):
    from app.update import unfinished
    _said = unfinished.finish()
    if _said == "busy":
        sys.exit(0)
    if _said == "again":
        import subprocess
        sys.exit(subprocess.call([sys.executable, os.path.abspath(__file__)],
                                 env={**os.environ, "DETAILSBENCH_REPAIRED": "1"}))      # once a start, never a circle

# Linux: programs a distrobox install put in ~/.local/bin and the libraries it copied (app/install/distrobox.py),
# for this app and every program it starts, also when the desktop's menu started it with a short PATH
if sys.platform.startswith("linux"):
    from app.install.distrobox import BIN_DIR, library_path_with_ours
    if str(BIN_DIR) not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = os.pathsep.join([str(BIN_DIR), os.environ.get("PATH", "")])
    _libs = library_path_with_ours(os.environ.get("LD_LIBRARY_PATH"))
    if _libs:
        os.environ["LD_LIBRARY_PATH"] = _libs
    # KDE's "Always allow" for input is kept by program name: run as "detailsbench", not "python" (app/linux_name.py)
    from app.linux_name import own_name
    own_name(sys.argv)

# the administrator helper of a run of tests (app/frames/admin_helper.py): no window, no database
if len(sys.argv) > 1 and sys.argv[1] == "--admin-helper":
    from app.frames.admin_helper import helper_main
    sys.exit(helper_main(sys.argv[2:]))

# a command whose text goes only into its console (app/automation/console_capture.py): no window, no database
if len(sys.argv) > 1 and sys.argv[1] == "--console-capture":
    from app.automation.console_capture import helper_main
    sys.exit(helper_main(sys.argv[2:]))

# the password window sudo starts for an install on Linux without pkexec (app/install/linux_admin.py)
if len(sys.argv) > 1 and sys.argv[1] == "--askpass":
    from app.install.linux_admin import askpass_main
    sys.exit(askpass_main(sys.argv[2:]))


def main():
    """Main entry point."""
    import logging
    import time
    began = time.monotonic()
    from app.quiet_children import hide_console_windows
    hide_console_windows()          # no black windows from the scan's commands (app/quiet_children.py)
    from app.system_certs import use_system_certificates
    use_system_certificates()       # downloads check certificates the way Windows does (app/system_certs.py)
    # Import system information first to populate global data
    from app.system_info import get_system_summary
    
    # Get system info
    system_info = get_system_summary()
    
    # Initialize database (per-user data folder, see app/paths.py)
    from app.database import Database
    from app.paths import resolve_database_path

    db_path, db_notes = resolve_database_path()
    db = Database(str(db_path))
    # the app's log file and errors nobody caught, for problem reports (app/app_log.py)
    from app import app_log
    errors = []                         # the window is not there yet: it is told through its signal later
    app_log.setup(db_path.resolve().parent, on_error=lambda text: errors[0](text) if errors else None)

    from app import __version__
    print(f"DetailsBench v{__version__}")
    print("=" * 50)
    print(f"Database: {db_path}")
    for note in db_notes:
        print(f"  {note}")
    print(f"CPU: {system_info.get('cpu_brand', 'Unknown')}")
    print(f"Cores: {system_info.get('core_count', 'N/A')}")
    print(f"RAM: {system_info.get('ram_size_gb', 'N/A')} GB")
    print(f"GPU: {system_info.get('gpu_name', 'N/A')}")
    print("=" * 50)
    
    # Create and show main window
    from app.ui.main_window import MainWindow
    from PySide6.QtWidgets import QApplication
    
    try:
        qt_app = QApplication.instance()
        if qt_app is None:
            qt_app = QApplication(sys.argv)
        import locale
        # on Linux Qt takes the system's language: the reports said "2 ian 2027" (GEEKOM on CachyOS, 2027-01-02)
        locale.setlocale(locale.LC_TIME, "C")
            
        from app.ui import theme
        theme.apply(theme.saved())          # Light / Dark / System, as last chosen
        window = MainWindow(db, system_info)
        errors.append(window.error_seen.emit)       # queued to the window's thread, from any thread
        window.show()           # on every system (it was Windows only: Linux ran with no window)
        logging.getLogger("app").info("Window shown %.1f s after the start", time.monotonic() - began)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(8000, window.update_flow.at_start)   # a newer version? (at most once a day, can be off)

        qt_app.exec()
        left = time.monotonic()         # what still runs after the window (threads, helpers): its time in the log
        import atexit
        atexit.register(lambda: logging.getLogger("app").info("Closing: Python ended %.1f s after the window",
                                                             time.monotonic() - left))
    except Exception as e:
        print(f"Error starting application: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
