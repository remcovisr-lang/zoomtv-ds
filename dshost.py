"""Speler-proces van ZoomTV DS (wordt door ZoomTV DS zelf gestart, niet met de hand)."""
import sys

import dsengine

if __name__ == "__main__":
    import os
    try:
        dsengine.host_main(int(sys.argv[1]))
    finally:
        sys.stdout.flush()
        os._exit(0)        # niet wachten op de lees-thread (gaf 'Fatal Python error' bij afsluiten)
