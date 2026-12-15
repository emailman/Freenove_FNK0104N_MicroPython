# Copied to the board as main.py (mpremote connect COM12 cp board_main.py :main.py),
# so the PanelForge UI starts after every reset. Kept under its own name here so a
# PanelForge re-export, which writes its own main.py, doesn't overwrite it.
import run_ui  # noqa: F401  (sets up display/touch and builds the UI on import)
