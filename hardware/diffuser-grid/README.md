# Light grid for the P2.5 128x64 panel

A grid with one cell per LED, to put between the panel (320 x 160 mm) and a
diffuser sheet. It stops a pixel's light from bleeding into its neighbours.

```sh
python3 make_grid.py        # writes the STL files to stl/
```

| File | Size (mm) | Use |
| --- | --- | --- |
| `coupon-64x8.stl` | 160.5 x 20.5 | Print first: checks the fit and the shrinkage |
| `half-left-64x64.stl` | 160.5 x 160.5 | Left half |
| `half-right-64x64.stl` | 160.0 x 160.5 | Right half, its open edge butts against the left one |
| `full-128x64.stl` | 320.5 x 160.5 | One piece, for a large printer |

## Printing

- 0.4 mm nozzle, matte black PLA or PETG, 0.2 mm layers.
- The walls are 0.45 mm, one line wide. Turn on "Arachne" or "detect thin
  walls", and check in the slicer preview that no wall is missing.
- No supports, no brim. Let the plate cool before taking the part off.
- Compensate "elephant foot" so the side facing the LEDs is not widened.

## Fit

Lay the coupon on the panel. Cell 1 and cell 64 must both be centred on their
LEDs. If the print is short by `d` mm over its 160 mm, make it again with
`--scale-x` set to `1 + d / 160` (same for `--scale-y`).

The walls are wider than the 0.4 mm gap between two 2121 LEDs, so the grid
rests on the LED packages rather than between them. Nothing screws it down:
use thin double-sided tape along the edge, or an outer frame.

## Diffuser

Lay it flat on the grid. Try, in this order: white paper or tracing paper (to
see the effect), one 0.2 mm layer of white or natural filament, opal acrylic
of about 1 mm. Deeper cells (`--depth`) give a more even square and lose some
light and viewing angle.
