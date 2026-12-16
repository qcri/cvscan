"""The demo's screencast frames as a GIF: `python demo-gif.py <frames-dir> <out.gif>`.

Each frame is a lossless PNG named by the time (ms) it was drawn, written only when the screen
changed; a `<ms>.end` file marks the end. A frame lasts until the next one. Frames closer together
than MIN_MS (an animation at 60 a second) are thinned, keeping the latest. One shared palette, no
dithering: the UI's flat colours stay flat, and the GIF stores only what changed.
"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

MIN_MS = 80
COLOURS = 128
HOLD_LAST_MS = 1500


def main(frames_dir: str, out: str) -> None:
    folder = Path(frames_dir)
    shots = sorted((int(path.stem), path) for path in folder.glob("*.png"))
    end = max(int(path.stem) for path in folder.glob("*.end"))
    thinned: list[tuple[int, Path]] = []
    for at, path in shots:
        if thinned and at - thinned[-1][0] < MIN_MS:
            thinned[-1] = (thinned[-1][0], path)  # same slot, the later picture
        else:
            thinned.append((at, path))

    frames: list[np.ndarray] = []
    durations: list[int] = []
    for index, (at, path) in enumerate(thinned):
        until = thinned[index + 1][0] if index + 1 < len(thinned) else end + HOLD_LAST_MS
        frame = np.asarray(Image.open(path).convert("RGB"))
        if frames and np.array_equal(frame, frames[-1]):
            durations[-1] += until - at
            continue
        frames.append(frame)
        durations.append(until - at)

    sample = np.concatenate(frames[:: max(1, len(frames) // 12)], axis=0)
    palette = Image.fromarray(sample).quantize(COLOURS, method=Image.Quantize.MEDIANCUT)
    images = [Image.fromarray(f).quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    images[0].save(out, save_all=True, append_images=images[1:], duration=durations, loop=0)
    print(f"{out}: {len(images)} frames, {sum(durations) / 1000:.1f} s")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
