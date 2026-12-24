"""Speler-proces van ZoomTV DS (wordt door ZoomTV DS zelf gestart, niet met de hand)."""
import sys

import dsengine

if __name__ == "__main__":
    dsengine.host_main(int(sys.argv[1]))
