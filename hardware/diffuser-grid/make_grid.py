#!/usr/bin/env python3
"""Make the STL files of a light grid that sits on a HUB75 LED panel.

The grid has one square cell per LED. Its walls rest on the LED packages and
stop a pixel's light from reaching its neighbours; the diffuser lies on top.

    python3 make_grid.py                  # coupon, two halves and full plate
    python3 make_grid.py --depth 3        # deeper cells
    python3 make_grid.py --scale-x 1.002  # make up for a print that shrinks
"""

import argparse
import struct
from pathlib import Path

COLUMNS, ROWS = 128, 64


def wall_lines(first, last, pitch, wall):
    """The (start, end) of each wall from cell border `first` to `last`."""
    return [(i * pitch - wall / 2, i * pitch + wall / 2) for i in range(first, last + 1)]


def axis(walls, low, high):
    """Cut low..high at every wall face; say which pieces are inside a wall."""
    cuts = sorted({low, high, *(v for w in walls for v in w if low < v < high)})
    inside = [any(a <= (p + q) / 2 <= b for a, b in walls) for p, q in zip(cuts, cuts[1:])]
    return cuts, inside


def triangles(xs, x_wall, ys, y_wall, depth):
    """A closed surface around every rectangle that belongs to a wall."""
    columns, rows = len(x_wall), len(y_wall)

    def solid(i, j):
        return 0 <= i < columns and 0 <= j < rows and (x_wall[i] or y_wall[j])

    def quad(a, b, c, d):
        yield a, b, c
        yield a, c, d

    for i in range(columns):
        for j in range(rows):
            if not solid(i, j):
                continue
            x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            low = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)]
            top = [(x, y, depth) for x, y, _ in low]
            yield from quad(*top)
            yield from quad(*reversed(low))
            neighbours = [(i, j - 1), (i + 1, j), (i, j + 1), (i - 1, j)]
            for side, neighbour in enumerate(neighbours):
                if not solid(*neighbour):
                    a, b = side, (side + 1) % 4
                    yield from quad(low[a], low[b], top[b], top[a])


def grid(columns, rows, args, open_left=False):
    """The grid over `columns` x `rows` LEDs, its corner at the origin.

    With `open_left` the first wall is left out: that edge butts against the
    last wall of the neighbouring tile, so the pitch carries on across the seam.
    """
    pitch, wall = args.pitch, args.wall
    half = wall / 2
    x_walls = wall_lines(int(open_left), columns, pitch, wall)
    y_walls = wall_lines(0, rows, pitch, wall)
    low_x = half if open_left else -half
    xs, x_wall = axis(x_walls, low_x, columns * pitch + half)
    ys, y_wall = axis(y_walls, -half, rows * pitch + half)
    xs = [(x - low_x) * args.scale_x for x in xs]
    ys = [(y + half) * args.scale_y for y in ys]
    return triangles(xs, x_wall, ys, y_wall, args.depth)


def write_stl(path, faces):
    faces = list(faces)
    with path.open("wb") as out:
        out.write(b"LED light grid".ljust(80, b" "))
        out.write(struct.pack("<I", len(faces)))
        for a, b, c in faces:
            # Slicers work out the normal from the order of the corners.
            out.write(struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0))
    print(f"{path.name}: {len(faces)} triangles")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pitch", type=float, default=2.5, help="LED spacing, mm")
    parser.add_argument("--wall", type=float, default=0.45, help="wall width, mm")
    parser.add_argument("--depth", type=float, default=2.0, help="grid height, mm")
    parser.add_argument("--scale-x", type=float, default=1.0)
    parser.add_argument("--scale-y", type=float, default=1.0)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "stl")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    half = COLUMNS // 2
    parts = {
        "coupon-64x8": grid(half, 8, args),
        "half-left-64x64": grid(half, ROWS, args),
        "half-right-64x64": grid(half, ROWS, args, open_left=True),
        "full-128x64": grid(COLUMNS, ROWS, args),
    }
    for name, faces in parts.items():
        write_stl(args.out / f"{name}.stl", faces)


if __name__ == "__main__":
    main()
