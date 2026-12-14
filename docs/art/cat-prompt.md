# Watch cat art: Gemini prompt

This uses one Gemini image holding a 3×3 grid of
the same cat in 9 poses on solid green, which is then cut into 9 transparent frames.

Optional: attach a photo of a cat you like (your own cat works well) and keep the
"Take the fur colour…" sentence. Without a photo, delete that sentence.

```
Create ONE square 1:1 image: a 3×3 grid of 9 equal square cells, each showing the same cartoon cat. Every cell has the same framing: the cat seen from the front, head and front paws, the head at the same height and size in every cell, with the same space above it.

The cat: a chubby, cute house cat with soft orange-and-white tabby fur, big round green eyes, pink nose, white chest and white paws, long whiskers. Take the fur colour and markings from the attached photo.

Style: 3D animated-movie render (Pixar-like), soft studio lighting, soft fluffy fur, large expressive eyes, full colour. The same cat in all 9 cells.

Background: solid flat bright green (#00FF00) everywhere. No borders, no gaps, no lines between cells, no labels, no text, no shadows, no props except where a pose names one. Every cat stays fully inside its own cell; nothing (ears, whiskers, tail, paws) crosses into a neighbouring cell or touches the cell's top, left or right edge.

The 9 poses, left to right, top to bottom:
1. calm and watchful, looking slightly to the left, gentle curious expression
2. same as 1 but eyes closed (blinking)
3. ears up, eyes wide, surprised, looking straight at the viewer
4. angry warning: ears flat, mouth open hissing, one front paw raised with claws out
5. same as 4 but the paw pointing straight at the viewer
6. holding a small old-fashioned camera up to one eye with both paws, cheeky grin
7. smug satisfied smile, eyes half closed
8. waving goodbye with the right paw raised, friendly smile
9. ducking down, only the eyes and ears showing above the bottom of the cell, playful
```

Save the result as `art/cat-sheet.png` (git-ignored), then cut it into frames:

    scripts/import-cat.py art/cat-sheet.png

This keys out the green and writes the 9 frames to `nopaws/art/` (needs Pillow).
Each cell keeps its own framing, so the ducking pose stays low:

| Cell | Frame | Used when |
|---|---|---|
| 1 | `watch.webp` | peeking while frozen |
| 2 | `blink.webp` | peeking, blinks now and then |
| 3 | `alert.webp` | the first moment of a touch |
| 4 | `hiss.webp` | jumped out, warning |
| 5 | `point.webp` | jumped out, alternates with hiss |
| 6 | `camera.webp` | "Smile, you're on camera" |
| 7 | `smug.webp` | back to peeking after a touch |
| 8 | `bye.webp` | unfrozen, before ducking away |
| 9 | `duck.webp` | ducking away |
