"""Puts a backup back. Stop the app first, then run:

python -m app.restore /data/backups/ladle-2026-01-31.zip
"""

import sys
from pathlib import Path

from . import manage

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    lost = manage.restore_backup(Path(sys.argv[1]))
    print("Restored. Start the app again.")
    if lost:
        print(
            f"This backup has no pictures, and {lost} of them aren't on this machine. Settings, Tools, "
            "“Get missing data from the original websites” gets those of recipes from the web."
        )
