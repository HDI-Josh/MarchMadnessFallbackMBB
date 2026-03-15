"""
NCAA Player Availability Report Image Generator
------------------------------------------------
Reads a CSV and generates one PNG per game, plus an index.html.
Coordinates matched to the official SVG template.

CSV columns:
  ReportType, teamImage1, teamName1, teamImage2, teamName2,
  outPlayersTeam1, questionablePlayersTeam1,
  outPlayersTeam2, questionablePlayersTeam2,
  location, date, time, networkImage

Array columns use pipe-separated values:
  e.g.  #23 LeBron James|#6 Anthony Davis

Usage:
  1. Run:  python generate_reports.py games.csv
  2. Output PNGs + index.html appear in ./output/
  3. Optionally place Legacy-Regular.ttf in same folder for exact font match
     (convert from woff2:  fonttools convert Legacy-Regular.woff2 Legacy-Regular.ttf)
"""

import csv
import sys
import os
import io
import textwrap
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

# Resolve all local file paths relative to this script's directory
SCRIPT_DIR = Path(__file__).parent.resolve()

# ── DIMENSIONS ────────────────────────────────────────────────────────────────
IMG_W = 1080
IMG_H = 1350

# ── COLORS (from SVG) ─────────────────────────────────────────────────────────
NCAA_BLUE  = (0,   119, 200)   # #0077c8
NCAA_GRAY  = (122, 134, 140)   # #7a868c
NCAA_PINK  = (234,  10, 140)   # #ea0a8c
WHITE      = (255, 255, 255)
BLACK      = (0,   0,   0)

# ── LAYOUT (from SVG coordinates) ─────────────────────────────────────────────
# Bands
TOP_BLUE_Y1        = 0
TOP_BLUE_Y2        = 292
TEAM1_WHITE_Y1     = 292
TEAM1_WHITE_Y2     = 675
MID_BLUE_Y1        = 675
MID_BLUE_Y2        = 739
TEAM2_WHITE_Y1     = 739
TEAM2_WHITE_Y2     = 1122
BOT_BLUE_Y1        = 1122
BOT_BLUE_Y2        = 1350

# Team logos — same position/size as SVG pink circles
# SVG: cx=150.85 cy=483.96 r=81.63  and  cx=150.85 cy=931.23 r=81.63
# diameter = 81.63*2 = 163px
LOGO_SIZE    = (163, 163)
LOGO1_CENTER = (151, 484)
LOGO2_CENTER = (151, 931)

# Team names
# SVG: translate(147, 277) and translate(147.4, 724.2)
# We position so the text baseline lands near those y values
TEAM1_NAME_X = 147
TEAM1_NAME_Y = 235      # leaves baseline ~277
TEAM2_NAME_X = 147
TEAM2_NAME_Y = 682      # leaves baseline ~724

# Header text — centered on space right of MM logo
# MM logo: x=41, w=300 -> right edge=341. Remaining: 341 to 1080, center=710
# SVG: translate(700, 104.2) textAnchor=middle, line2 at y+79.3
HEADER_CENTER_X = 710   # center of space right of logo (341 + (1080-341)/2)
HEADER_LINE1_Y  = 55    # baseline ~104
HEADER_LINE2_Y  = 125   # baseline ~183

# March Madness logo — SVG: translate(40.69, 39.64) scale(0.2) on 1500x750 = 300x150px
MM_LOGO_PATH = str(SCRIPT_DIR / "MarchMadnessLogo.png")
MM_LOGO_X    = 41
MM_LOGO_Y    = 40
MM_LOGO_W    = 300
MM_LOGO_H    = 150

# Player columns — from JSX foreignObject positions
# Team1 Out:          x=310.2  y=314  w=375  center=497
# Team1 Questionable: x=689.8  y=314  w=375  center=877
# Team2 Out:          x=307.9  y=760.5 w=375 center=495
# Team2 Questionable: x=687.5  y=760.5 w=375 center=875
COL_W = 375   # all columns same width from JSX

T1_OUT_CX  = 310 + COL_W // 2   # 497
T1_OUT_Y   = 330
T1_QUES_CX = 690 + COL_W // 2   # 877
T1_QUES_Y  = 330
T2_OUT_CX  = 308 + COL_W // 2   # 495
T2_OUT_Y   = 778
T2_QUES_CX = 688 + COL_W // 2   # 875
T2_QUES_Y  = 778

# Footer — SVG: translate(187.4, dynamicHeight-143.3)
FOOTER_X = 187
FOOTER_Y = IMG_H - 143

# Network logo rect — SVG: x=443.54 y=1258.08 w=194.28 h=59.88
NET_X = 444
NET_Y = 1258
NET_W = 194
NET_H = 60

# Output
OUTPUT_DIR = Path("output")


# ── FONTS ─────────────────────────────────────────────────────────────────────
def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Try Legacy-Regular first, then common system fonts."""
    candidates = [
        str(SCRIPT_DIR / "Legacy-Regular.ttf"),
        str(SCRIPT_DIR / "legacy-regular.ttf"),
        "Legacy-Regular.ttf",
        "legacy-regular.ttf",
    ]
    if bold:
        candidates += [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    else:
        candidates += [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


# ── IMAGE LOADING ─────────────────────────────────────────────────────────────
def _svg_to_image(data: bytes, size: tuple) -> Image.Image | None:
    """Convert SVG bytes to PIL Image using svglib (pure Python, no cairo needed).
    Install with: pip install svglib reportlab"""
    try:
        from svglib.svglib import svg2rlg
        from reportlab.graphics import renderPM
        import tempfile, os
        # svglib needs a file path, write to temp file
        with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        try:
            drawing = svg2rlg(tmp_path)
            if drawing is None:
                return None
            # Scale drawing to target size
            sx = size[0] / drawing.width
            sy = size[1] / drawing.height
            drawing.width  = size[0]
            drawing.height = size[1]
            drawing.transform = (sx, 0, 0, sy, 0, 0)
            png_bytes = renderPM.drawToString(drawing, fmt="PNG")
            return Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        finally:
            os.unlink(tmp_path)
    except Exception as e:
        print(f"  [warn] SVG conversion failed: {e}")
        return None


def load_image(src: str, size: tuple) -> Image.Image | None:
    """Load image from URL or local path. Handles PNG, JPG, SVG."""
    if not src or src.strip() == "":
        return None
    try:
        is_svg = src.lower().endswith(".svg")

        if src.startswith("http://") or src.startswith("https://"):
            resp = requests.get(src, timeout=10)
            resp.raise_for_status()
            raw = resp.content
            content_type = resp.headers.get("Content-Type", "")
            if is_svg or "svg" in content_type:
                img = _svg_to_image(raw, size)
                return img  # already sized
            else:
                img = Image.open(io.BytesIO(raw)).convert("RGBA")
        else:
            if is_svg:
                with open(src, "rb") as f:
                    raw = f.read()
                img = _svg_to_image(raw, size)
                return img  # already sized
            else:
                img = Image.open(src).convert("RGBA")

        img = img.resize(size, Image.LANCZOS)
        return img
    except Exception as e:
        print(f"  [warn] Could not load image '{src}': {e}")
        return None


# ── HELPERS ───────────────────────────────────────────────────────────────────
def parse_array(cell: str) -> list[str]:
    if not cell or cell.strip() == "":
        return []
    return [p.strip() for p in cell.split("|") if p.strip()]


def draw_text_centered(draw, text, cx, y, font, fill=WHITE):
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    draw.text((cx - w // 2, y), text, font=font, fill=fill)


def paste_image(base: Image.Image, img: Image.Image, x: int, y: int):
    """Paste an RGBA image onto an RGB base using alpha compositing."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.paste(img, (x, y))
    base_rgba = base.convert("RGBA")
    composited = Image.alpha_composite(base_rgba, layer)
    base.paste(composited.convert("RGB"))


def draw_player_column(draw, players, status_label, cx, y, font_hdr, font_player):
    """Draw a player column centered around cx (matching JSX textAlign:center)."""
    if not players:
        return
    # Center the header
    hdr_w = draw.textbbox((0, 0), status_label, font=font_hdr)[2]
    hx = cx - hdr_w // 2
    bbox = draw.textbbox((hx, y), status_label, font=font_hdr)
    draw.text((hx, y), status_label, font=font_hdr, fill=BLACK)
    draw.line([(bbox[0], bbox[3] + 2), (bbox[2], bbox[3] + 2)], fill=BLACK, width=2)
    y += (bbox[3] - bbox[1]) + 10
    # Center each player name
    for name in players:
        nw = draw.textbbox((0, 0), name, font=font_player)[2]
        nx = cx - nw // 2
        draw.text((nx, y), name, font=font_player, fill=BLACK)
        b = draw.textbbox((nx, y), name, font=font_player)
        y += (b[3] - b[1]) + 6


# ── BACKGROUND ────────────────────────────────────────────────────────────────
def _draw_stripes_top(draw):
    """White stripes for top blue band. Exact y coords from SVG polygon points:
       top=228, bottom=295.7. Each stripe: bottom-left x values from SVG,
       width=8.3, top shifts 15.1px right vs bottom."""
    bottom_xs = [
        626, 650, 674, 698, 722, 746, 770, 794, 818, 841,
        865, 889, 913, 937, 961, 985, 1009, 1033, 1056
    ]
    Y_TOP = 228
    Y_BOT = 296
    W     = 8.3
    SH    = 15.1
    for bx in bottom_xs:
        draw.polygon([
            (bx,        Y_BOT), (bx + W,      Y_BOT),
            (bx + W + SH, Y_TOP), (bx + SH,   Y_TOP),
        ], fill=WHITE)


def _draw_stripes_middle(draw):
    """White stripes for middle blue strip. Exact y coords from SVG polygon points:
       top=670, bottom=743. Same width/shift as top band."""
    bottom_xs = [
        626, 650, 674, 698, 722, 746, 770, 794, 818, 841,
        865, 889, 913, 937, 961, 985, 1009, 1033, 1056
    ]
    Y_TOP = 670
    Y_BOT = 743
    W     = 8.3
    SH    = 15.1
    for bx in bottom_xs:
        draw.polygon([
            (bx,        Y_BOT), (bx + W,      Y_BOT),
            (bx + W + SH, Y_TOP), (bx + SH,   Y_TOP),
        ], fill=WHITE)


def make_background() -> Image.Image:
    img  = Image.new("RGB", (IMG_W, IMG_H), NCAA_BLUE)
    draw = ImageDraw.Draw(img)

    # White bands
    draw.rectangle([0, TEAM1_WHITE_Y1, IMG_W, TEAM1_WHITE_Y2], fill=WHITE)
    draw.rectangle([0, TEAM2_WHITE_Y1, IMG_W, TEAM2_WHITE_Y2], fill=WHITE)

    # Gray divider line at bottom of team-2 white band (10px thick)
    draw.rectangle([0, TEAM2_WHITE_Y2, IMG_W, TEAM2_WHITE_Y2 + 10], fill=NCAA_GRAY)

    # Gray vertical dividers inside white bands
    # From SVG transform math:
    #   Team 1 band: x=282 to x=292, y=289 to y=677
    #   Team 2 band: x=282 to x=292, y=736 to y=1125
    draw.rectangle([282, 289, 292, 677],  fill=NCAA_GRAY)
    draw.rectangle([282, 736, 292, 1125], fill=NCAA_GRAY)

    # Diagonal stripes — exact y coords from SVG polygon points
    _draw_stripes_top(draw)
    _draw_stripes_middle(draw)

    # Gray trapezoid on left of top blue band
    # SVG: points="0 291.83 610.9 291.83 626.21 227.88 .24 227.88 0 291.83"
    draw.polygon([(0, 292), (611, 292), (626, 228), (0, 228)], fill=NCAA_GRAY)

    # Gray trapezoid on left of middle blue strip
    # SVG: points=".36 739.01 611.26 739.01 626.57 675.06 .6 675.06 .36 739.01"
    draw.polygon([(0, 739), (611, 739), (627, 675), (0, 675)], fill=NCAA_GRAY)

    return img


# ── MAIN GENERATOR ────────────────────────────────────────────────────────────
def generate_image(row: dict, index: int) -> Path:
    OUTPUT_DIR.mkdir(exist_ok=True)

    base = make_background()
    draw = ImageDraw.Draw(base)

    # Fonts (sizes from SVG)
    fn_header = load_font(83)        # st3: 82.7px
    fn_team   = load_font(54)        # st2: 54.2px
    fn_status = load_font(40, True)  # foreignObject bold header
    fn_player = load_font(34)        # foreignObject player name
    fn_footer = load_font(40)        # st6: ~52.8px (scaled down slightly for fit)

    # March Madness logo — top left, 300x150px
    mm_logo = load_image(MM_LOGO_PATH, (MM_LOGO_W, MM_LOGO_H))
    if mm_logo:
        paste_image(base, mm_logo, MM_LOGO_X, MM_LOGO_Y)
        draw = ImageDraw.Draw(base)

    # Header text — centered on space to the right of the MM logo
    report_type = row.get("ReportType", "").upper()
    label = "FINAL" if "GAMEDAY" in report_type else report_type.replace("REPORT", "").strip()
    draw_text_centered(draw, f"{label} PLAYER",      HEADER_CENTER_X, HEADER_LINE1_Y, fn_header)
    draw_text_centered(draw, "AVAILABILITY REPORT",  HEADER_CENTER_X, HEADER_LINE2_Y, fn_header)

    # Team logos
    for src, center in [
        (row.get("teamImage1", ""), LOGO1_CENTER),
        (row.get("teamImage2", ""), LOGO2_CENTER),
    ]:
        logo = load_image(src, LOGO_SIZE)
        if logo:
            lx = center[0] - LOGO_SIZE[0] // 2
            ly = center[1] - LOGO_SIZE[1] // 2
            paste_image(base, logo, lx, ly)
            draw = ImageDraw.Draw(base)  # refresh draw after paste

    # Team names
    draw.text((TEAM1_NAME_X, TEAM1_NAME_Y), row.get("teamName1", ""), font=fn_team, fill=WHITE)
    draw.text((TEAM2_NAME_X, TEAM2_NAME_Y), row.get("teamName2", ""), font=fn_team, fill=WHITE)

    # Players
    draw_player_column(draw, parse_array(row.get("outPlayersTeam1",           "")), "OUT",          T1_OUT_CX,  T1_OUT_Y,  fn_status, fn_player)
    draw_player_column(draw, parse_array(row.get("questionablePlayersTeam1",  "")), "QUESTIONABLE", T1_QUES_CX, T1_QUES_Y, fn_status, fn_player)
    draw_player_column(draw, parse_array(row.get("outPlayersTeam2",           "")), "OUT",          T2_OUT_CX,  T2_OUT_Y,  fn_status, fn_player)
    draw_player_column(draw, parse_array(row.get("questionablePlayersTeam2",  "")), "QUESTIONABLE", T2_QUES_CX, T2_QUES_Y, fn_status, fn_player)

    # Footer — drawn segment by segment so the bullet uses a system font
    # (Legacy Regular may not include the bullet glyph U+2022)
    # Change FOOTER_SEP to " | " or " - " if bullet still doesn't render
    FOOTER_SEP = "  •  "

    location = row.get('location', '')
    date     = row.get('date', '')
    time_str = row.get('time', '')

    # Try to load a system font that has the bullet glyph
    bullet_font_paths = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    fn_bullet = fn_footer  # fallback: same font as rest of footer
    for bp in bullet_font_paths:
        if os.path.exists(bp):
            try:
                fn_bullet = ImageFont.truetype(bp, 40)
            except Exception:
                pass
            break

    # Draw each piece advancing x
    x = FOOTER_X
    y = FOOTER_Y
    for i, segment in enumerate([location, date, time_str]):
        if i > 0:
            draw.text((x, y), FOOTER_SEP, font=fn_bullet, fill=WHITE)
            x += draw.textbbox((0, 0), FOOTER_SEP, font=fn_bullet)[2]
        draw.text((x, y), segment, font=fn_footer, fill=WHITE)
        x += draw.textbbox((0, 0), segment, font=fn_footer)[2]

    # Network logo — composite over background; pink rect fallback if no logo
    net_img = load_image(row.get("networkImage", ""), (NET_W, NET_H))
    if net_img:
        paste_image(base, net_img, NET_X, NET_Y)
        draw = ImageDraw.Draw(base)  # refresh draw after paste
    else:
        draw.rectangle([NET_X, NET_Y, NET_X + NET_W, NET_Y + NET_H], fill=NCAA_PINK)

    out_path = OUTPUT_DIR / f"game_{index:03d}.png"
    base.save(out_path, "PNG", dpi=(144, 144))
    print(f"  ✓ {out_path}")
    return out_path


# ── HTML ──────────────────────────────────────────────────────────────────────
def generate_html(image_paths: list[Path]):
    html = textwrap.dedent("""
    <!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="UTF-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
      <title>NCAA Player Availability Reports</title>
      <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
          background: #111;
          display: flex;
          flex-direction: column;
          align-items: center;
          padding: 20px 0;
          gap: 20px;
        }
        img {
          width: 100%;
          max-width: 404px;
          display: block;
          border-left: 3px solid #0077c8;
          border-right: 3px solid #0077c8;
        }
      </style>
    </head>
    <body>
    """).strip()

    for path in image_paths:
        html += f'\n  <img src="{path.name}" alt="Game report" />'

    html += "\n</body>\n</html>\n"

    out = OUTPUT_DIR / "index.html"
    out.write_text(html)
    print(f"\n  ✓ {out}")


# ── ENTRY POINT ───────────────────────────────────────────────────────────────
def main():
    csv_path = sys.argv[1] if len(sys.argv) > 1 else "games.csv"
    if not os.path.exists(csv_path):
        print(f"Error: CSV file '{csv_path}' not found.")
        print("Usage: python generate_reports.py games.csv")
        sys.exit(1)

    print(f"\nReading {csv_path} ...")
    paths = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader, start=1):
            print(f"\nGame {i}: {row.get('teamName1','?')} vs {row.get('teamName2','?')}")
            paths.append(generate_image(row, i))

    print("\nGenerating index.html ...")
    generate_html(paths)
    print(f"\nDone! Open  output/index.html  in a browser.\n")


if __name__ == "__main__":
    main()