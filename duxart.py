#!/usr/bin/env python3
"""DuxArt helper: find a high-resolution copy of a low-resolution cover.

Standard library only, so the plugin needs nothing but python3.

    duxart.py search --artist A --title T
    duxart.py compare REFERENCE.png IMAGE.png...
"""
import argparse
import json
import locale
import math
import re
import struct
import sys
import unicodedata
import urllib.parse
import urllib.request
import zlib

USER_AGENT = "DuxArt/0.1 (+https://github.com/jeffrto/DuxArt)"
HTTP_TIMEOUT = 10
MAX_CANDIDATES = 8


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return resp.read()


def http_json(url):
    return json.loads(http_get(url).decode("utf-8"))


def normalize(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", text)
    text = re.sub(r"\s-\s.*\b(remaster\w*|version|live|edit|mix|mono|stereo)\b.*$", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def artist_names(text):
    parts = re.split(r",|&|/|;|\bfeat\b\.?|\bft\b\.?|\bwith\b|\bx\b|\band\b|\be\b", text or "", flags=re.I)
    return [n for n in (normalize(p) for p in parts) if n]


def title_matches(a, b):
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    ta, tb = set(na.split()), set(nb.split())
    return len(ta & tb) / len(ta | tb) >= 0.6


def artist_matches(a, b):
    na, nb = artist_names(a), artist_names(b)
    whole_a, whole_b = " ".join(na), " ".join(nb)
    return any(n in whole_b for n in na) or any(n in whole_a for n in nb)


def storefronts():
    country = (locale.getlocale()[0] or "").partition("_")[2].upper()
    return [c for c in dict.fromkeys([country, "US"]) if len(c) == 2]


# Apple serves any size, and PNG on request, by rewriting the last path segment.
def apple_art(url, size):
    return re.sub(r"/[^/]+$", "/%s" % size, url)


# Deezer does the same with "<w>x<h>-000000-80-0-0.<ext>"; it caps at 1200.
def deezer_art(url, size):
    return re.sub(r"/\d+x\d+-[^/]+$", "/%s" % size, url)


def search_itunes(artist, title):
    main = (artist_names(artist)[:1] or [""])[0]
    term = urllib.parse.quote(main + " " + normalize(title))
    found = []
    for country in storefronts():
        url = "https://itunes.apple.com/search?media=music&entity=song&limit=10&country=%s&term=%s" % (country, term)
        try:
            results = http_json(url).get("results", [])
        except Exception as e:
            print("itunes %s: %s" % (country, e), file=sys.stderr)
            continue
        for r in results:
            art = r.get("artworkUrl100")
            if not art:
                continue
            found.append({
                "source": "itunes",
                "artist": r.get("artistName", ""),
                "title": r.get("trackName", ""),
                "album": r.get("collectionName", ""),
                "small": apple_art(art, "32x32bb.png"),
                "art": art,
            })
        if found:
            break
    return found


def search_deezer(artist, title):
    main = (artist_names(artist)[:1] or [""])[0]
    queries = ['artist:"%s" track:"%s"' % (main, normalize(title)), "%s %s" % (main, normalize(title))]
    for q in queries:
        url = "https://api.deezer.com/search?limit=10&q=" + urllib.parse.quote(q)
        try:
            results = http_json(url).get("data", [])
        except Exception as e:
            print("deezer: %s" % e, file=sys.stderr)
            return []
        found = []
        for r in results:
            art = (r.get("album") or {}).get("cover_xl")
            if not art:
                continue
            found.append({
                "source": "deezer",
                "artist": (r.get("artist") or {}).get("name", ""),
                "title": r.get("title", ""),
                "album": (r.get("album") or {}).get("title", ""),
                "small": deezer_art(art, "32x32-000000-80-0-0.png"),
                "art": art,
            })
        if found:
            return found
    return []


def pick_candidates(results, artist, title):
    """Text only narrows the field; the image comparison decides."""
    seen = set()
    matching, rest = [], []
    for c in results:
        if c["small"] in seen:
            continue
        seen.add(c["small"])
        if title_matches(c["title"], title) and artist_matches(c["artist"], artist):
            matching.append(c)
        else:
            rest.append(c)
    return (matching or rest)[:MAX_CANDIDATES]


class UnsupportedImage(Exception):
    pass


def _unfilter(raw, width, height, bpp, row_bytes):
    rows, prev, pos = [], bytearray(row_bytes), 0
    for _ in range(height):
        ftype, line = raw[pos], bytearray(raw[pos + 1:pos + 1 + row_bytes])
        pos += 1 + row_bytes
        for i in range(row_bytes):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ftype == 1:
                line[i] = (line[i] + a) & 0xFF
            elif ftype == 2:
                line[i] = (line[i] + b) & 0xFF
            elif ftype == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        rows.append(line)
        prev = line
    return rows


def read_png_gray(path):
    """Decode a PNG into (width, height, luma values 0-255)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise UnsupportedImage("not a png")
    pos, idat, palette, header = 8, bytearray(), None, None
    while pos < len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif ctype == b"PLTE":
            palette = [tuple(body[i:i + 3]) for i in range(0, len(body), 3)]
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            break
    if not header:
        raise UnsupportedImage("no header")
    width, height, depth, ctype, _, _, interlace = header
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or interlace or (ctype == 3 and not palette) or depth not in (1, 2, 4, 8, 16):
        raise UnsupportedImage("png type %d depth %d interlace %d" % (ctype, depth, interlace))
    bits = channels * depth
    row_bytes = (width * bits + 7) // 8
    rows = _unfilter(zlib.decompress(bytes(idat)), width, height, max(1, bits // 8), row_bytes)

    luma = []
    for row in rows:
        if depth < 8:
            mask = (1 << depth) - 1
            samples = [(row[(x * depth) // 8] >> (8 - depth - (x * depth) % 8)) & mask for x in range(width)]
        elif depth == 16:
            samples = row[0::2]
        else:
            samples = row
        for x in range(width):
            if ctype == 3:
                r, g, b = palette[samples[x]]
            elif ctype in (0, 4):
                v = samples[x * channels]
                if depth < 8:
                    v = v * 255 // ((1 << depth) - 1)
                r = g = b = v
            else:
                r, g, b = samples[x * channels:x * channels + 3]
            luma.append(0.299 * r + 0.587 * g + 0.114 * b)
    return width, height, luma


def shrink(width, height, luma, side=32):
    """Box-average a luma image down to side x side."""
    sums, counts = [0.0] * (side * side), [0] * (side * side)
    for y in range(height):
        oy = y * side // height
        for x in range(width):
            cell = oy * side + x * side // width
            sums[cell] += luma[y * width + x]
            counts[cell] += 1
    return [s / n if n else 0.0 for s, n in zip(sums, counts)]


def fingerprint(path):
    return shrink(*read_png_gray(path))


def difference(a, b):
    """Root mean square difference of two fingerprints, 0 (same) to 1."""
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a)) / 255


def cmd_compare(args):
    reference = fingerprint(args.reference)
    for path in args.images:
        print("%.4f %s" % (difference(reference, fingerprint(path)), path))


def cmd_search(args):
    for search in (search_itunes, search_deezer):
        candidates = pick_candidates(search(args.artist, args.title), args.artist, args.title)
        for c in candidates:
            print(json.dumps(c, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(prog="duxart.py")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("search")
    p.add_argument("--artist", required=True)
    p.add_argument("--title", required=True)
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("compare", help="difference between a reference png and others")
    p.add_argument("reference")
    p.add_argument("images", nargs="+")
    p.set_defaults(func=cmd_compare)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
