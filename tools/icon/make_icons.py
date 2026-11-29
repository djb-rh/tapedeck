"""Usage: python3 tools/icon/make_icons.py web   (needs Pillow; writes favicon.svg,
favicon.png, apple-touch-icon.png and favicon-sheet.png, a size preview to delete)

TapeDeck icon: a strip of label tape with a T on it, on the editor's blue.
One geometry (32-unit grid) -> SVG + PNGs."""
import sys
from PIL import Image, ImageDraw

BLUE, TAPE, INK = "#1f6feb", "#ffffff", "#1c2127"
# (kind, x0, y0, x1, y1, radius, colour) on a 32 x 32 grid
SHAPES = [
    ("rect", 0, 0, 32, 32, 7, BLUE),
    ("rect", 3, 9, 29, 23, 2, TAPE),
    ("rect", 9.5, 12, 22.5, 15, 0.6, INK),   # T bar
    ("rect", 14.5, 12, 17.5, 20.5, 0.6, INK), # T stem
]
CUTS = [(29, 9), (29, 23)]  # notch on the cut end

def svg():
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">']
    for _, x0, y0, x1, y1, r, c in SHAPES:
        out.append('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x0, y0, x1 - x0, y1 - y0, r, c))
    out.append('<path d="M29 9v14l-3-3.5V12.5z" fill="%s"/>' % BLUE)
    out.append("</svg>")
    return "".join(out)

def png(size, rounded=True):
    k = size * 8 / 32
    img = Image.new("RGBA", (size * 8, size * 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, (_, x0, y0, x1, y1, r, c) in enumerate(SHAPES):
        if i == 0 and not rounded:
            r = 0  # iOS rounds the corners itself
        d.rounded_rectangle((x0 * k, y0 * k, x1 * k - 1, y1 * k - 1), radius=r * k, fill=c)
    d.polygon([(29 * k, 9 * k), (29 * k, 23 * k), (26 * k, 19.5 * k), (26 * k, 12.5 * k)], fill=BLUE)
    return img.resize((size, size), Image.LANCZOS)

if __name__ == "__main__":
    out = sys.argv[1]
    open(out + "/favicon.svg", "w").write(svg() + "\n")
    png(32).save(out + "/favicon.png", optimize=True)
    png(180, rounded=False).save(out + "/apple-touch-icon.png", optimize=True)
    # preview sheet: 16, 32, 64 on light and dark tab colours
    sheet = Image.new("RGB", (330, 120), "#dfe3e8")
    dark = Image.new("RGB", (330, 60), "#202124"); sheet.paste(dark, (0, 60))
    for row in (0, 60):
        x = 10
        for s in (16, 32, 48):
            im = png(s)
            sheet.paste(im, (x, row + (60 - s) // 2), im); x += s + 14
    sheet.paste(png(96), (220, 12), png(96))
    sheet.resize((660, 240), Image.NEAREST).save(out + "/favicon-sheet.png")
