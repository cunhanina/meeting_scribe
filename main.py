"""
main.py
-------
Entry point for Meeting Scribe.
Bootstraps the CustomTkinter GUI on the main thread.
"""

import sys
import os

# Ensure project root is in the Python path when run directly
sys.path.insert(0, os.path.dirname(__file__))

from ui.app_window import AppWindow


def main() -> None:
    app = AppWindow()
    app.mainloop()


if __name__ == "__main__":
    main()