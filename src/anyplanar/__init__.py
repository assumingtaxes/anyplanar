"""anyplanar: arbitrary 3MF -> non-planar G-code for Bambu Lab printers.

See README.md and docs/ for the design. Package layout:

    io/         3MF read/write, G-code parse/emit, Bambu .gcode.3mf packaging
    geometry/   height fields, toolhead clearance morphology
    layers/     layer fields (the warp between real z and slicer z')
    toolpath/   mesh warp, G-code unwarp, ZAA (planned)
    planning/   feed-rate / Z-speed / volumetric limiting
    sim/        surface-error metrics, deposition simulation (planned)
"""

__version__ = "0.1.11"
