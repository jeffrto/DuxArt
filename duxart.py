#!/usr/bin/env python3
"""DuxArt helper: find a high-resolution copy of a low-resolution cover.

Standard library only, so the plugin needs nothing but python3.

    duxart.py lookup --thumb PNG --artist A --title T [--album B] --cache DIR [--size N]
    duxart.py search --artist A --title T [--album B]
    duxart.py compare REFERENCE.png IMAGE.png...

lookup prints one JSON object: status is "found" or "cached" (with "path"),
"large", "miss", "unsupported" or "error".
"""
import argparse
import glob
import hashlib
import json
import locale
import math
import os
import re
import struct
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

USER_AGENT = "DuxArt/0.4 (+https://github.com/jeffrto/DuxArt)"
HTTP_TIMEOUT = 10
MAX_CANDIDATES = 16
DEEZER_MAX = 1200
# Measured on 10 tracks: same cover 0.05-0.13, other covers >= 0.16.
THRESHOLD = 0.14
MISS_TTL = 7 * 86400
# Bumped when the search improves, so tracks that missed before are tried again.
SEARCH_VERSION = 4
PRUNE_AGE = 30 * 86400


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
# Candidates are fetched at 64 px and shrunk here, the same way as the player's
# thumbnail; comparing against the server's own 32 px scaling adds noise.
def apple_art(url, size):
    return re.sub(r"/[^/]+$", "/%s" % size, url)


# Deezer does the same with "<w>x<h>-000000-80-0-0.<ext>"; its largest is 1200,
# and asking for much more fails instead of being capped.
def deezer_art(url, size):
    return re.sub(r"/\d+x\d+-[^/]+$", "/%s" % size, url)


def _itunes(entity, term):
    for country in storefronts():
        url = "https://itunes.apple.com/search?media=music&entity=%s&limit=10&country=%s&term=%s" % (
            entity, country, urllib.parse.quote(term))
        try:
            results = http_json(url).get("results", [])
        except Exception as e:
            print("itunes %s %s: %s" % (entity, country, e), file=sys.stderr)
            continue
        found = [{
            "source": "itunes",
            "artist": r.get("artistName", ""),
            "title": r.get("trackName", ""),
            "album": r.get("collectionName", ""),
            "small": apple_art(r["artworkUrl100"], "64x64bb.png"),
            "art": r["artworkUrl100"],
        } for r in results if r.get("artworkUrl100")]
        if found:
            return found
    return []


def _deezer(endpoint, query):
    url = "https://api.deezer.com/%s?limit=10&q=%s" % (endpoint, urllib.parse.quote(query))
    try:
        results = http_json(url).get("data", [])
    except Exception as e:
        print("deezer %s: %s" % (endpoint, e), file=sys.stderr)
        return []
    found = []
    for r in results:
        album = r if endpoint == "search/album" else (r.get("album") or {})
        art = album.get("cover_xl")
        if not art:
            continue
        found.append({
            "source": "deezer",
            "artist": (r.get("artist") or {}).get("name", ""),
            "title": r.get("title", "") if album is not r else "",
            "album": album.get("title", ""),
            "small": deezer_art(art, "64x64-000000-80-0-0.png"),
            "art": art,
        })
    return found


# YouTube Music has no public API. This is the request its own web page sends;
# it may stop working at any time, so it is only tried after iTunes and Deezer.
YTMUSIC_SEARCH = "https://music.youtube.com/youtubei/v1/search?prettyPrint=false"
YTMUSIC_CLIENT = {"clientName": "WEB_REMIX", "clientVersion": "1.20241211.01.00", "hl": "en"}
YTMUSIC_SONGS = "EgWKAQIIAWoMEA4QChADEAQQCRAF"


# Google image URLs end in "=<options>": any size (capped at the original), and
# PNG with "-rp".
def ytmusic_art(url, options):
    return url.split("=")[0] + "=" + options


def _ytmusic_items(node, found):
    if isinstance(node, dict):
        thumbs = (((node.get("thumbnail") or {}).get("musicThumbnailRenderer") or {})
                  .get("thumbnail") or {}).get("thumbnails")
        if thumbs and "googleusercontent.com/" in thumbs[-1]["url"]:
            columns = [c.get("musicResponsiveListItemFlexColumnRenderer", {}).get("text", {})
                       for c in node.get("flexColumns", [])] or [node.get("title", {})]
            texts = ["".join(r.get("text", "") for r in c.get("runs", [])) for c in columns]
            found.append({
                "source": "ytmusic",
                "artist": "",
                "title": texts[0],
                "album": " ".join(texts[1:2]),
                "small": ytmusic_art(thumbs[-1]["url"], "w64-h64-l90-rp"),
                "art": thumbs[-1]["url"],
            })
        for value in node.values():
            _ytmusic_items(value, found)
    elif isinstance(node, list):
        for value in node:
            _ytmusic_items(value, found)
    return found


def ytmusic_candidates(artist, title, album, params=None):
    body = {"context": {"client": YTMUSIC_CLIENT}, "query": " ".join(filter(None, (title, artist, album)))}
    if params:
        body["params"] = params
    req = urllib.request.Request(YTMUSIC_SEARCH, data=json.dumps(body).encode(), headers={
        "User-Agent": USER_AGENT, "Content-Type": "application/json", "Origin": "https://music.youtube.com"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            found = _ytmusic_items(json.loads(resp.read().decode("utf-8")), [])
    except Exception as e:
        print("ytmusic: %s" % e, file=sys.stderr)
        return []
    unique = {}
    for c in found:
        unique.setdefault(c["small"], c)
    return list(unique.values())[:MAX_CANDIDATES]


def ytmusic_song(artist, title):
    """The first song YouTube Music lists under this title and artist, or None.

    Used for music videos, whose thumbnail is a frame no cover can match: YouTube
    Music ranks the song the video belongs to first.
    """
    # Uploads by fans put the real names in the title: "Artist - Title", with the
    # channel as the artist.
    names = [(artist, title)]
    if " - " in title:
        names.insert(0, tuple(title.split(" - ", 1)))
    songs = ytmusic_candidates(names[0][0], normalize(names[0][1]), "", YTMUSIC_SONGS)
    for a, t in names:
        for c in songs:
            # Song rows read "<artist> • <album> • <duration>".
            parts = c["album"].split(" • ")
            if title_matches(c["title"], t) and artist_matches(parts[0], a):
                c["album"] = parts[1] if len(parts) > 2 else ""
                return c
    return None


def find_candidates(artist, title, album):
    """Search by song and, when the player names it, by album; all at once.

    Text only narrows the field; the image comparison decides. Album results are
    not filtered by artist: compilations list "Various Artists".
    """
    main = (artist_names(artist)[:1] or [""])[0]
    song = normalize(title)
    searches = {
        "itunes song": lambda: _itunes("song", main + " " + song),
        "deezer song": lambda: (_deezer("search", 'artist:"%s" track:"%s"' % (main, song))
                                or _deezer("search", main + " " + song)),
    }
    if normalize(album):
        searches["itunes album"] = lambda: _itunes("album", main + " " + normalize(album))
        searches["deezer album"] = lambda: _deezer("search/album", normalize(album))
    with ThreadPoolExecutor(len(searches)) as pool:
        results = dict(zip(searches, pool.map(lambda f: f(), searches.values())))

    matching, rest, seen = [], [], set()
    for kind, found in results.items():
        for c in found:
            if c["small"] in seen:
                continue
            seen.add(c["small"])
            if kind.endswith("album"):
                ok = title_matches(c["album"], album)
            else:
                ok = title_matches(c["title"], title) and artist_matches(c["artist"], artist)
            (matching if ok else rest).append(c)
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


def full_size_url(candidate, size):
    if candidate["source"] == "ytmusic":
        return ytmusic_art(candidate["art"], "w%d-h%d-l90-rj" % (size, size))
    if candidate["source"] == "itunes":
        return apple_art(candidate["art"], "%dx%dbb.jpg" % (size, size))
    size = min(size, DEEZER_MAX)
    return deezer_art(candidate["art"], "%dx%d-000000-80-0-0.jpg" % (size, size))


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def prune(cache):
    cutoff = time.time() - PRUNE_AGE
    for entry in os.scandir(cache):
        if entry.is_file() and entry.stat().st_mtime < cutoff:
            os.unlink(entry.path)


def _score(thumb, candidate):
    try:
        small = http_get(candidate["small"])
        fd, tmp = tempfile.mkstemp(suffix=".png")
        with os.fdopen(fd, "wb") as f:
            f.write(small)
        try:
            candidate["difference"] = round(difference(thumb, fingerprint(tmp)), 4)
        finally:
            os.unlink(tmp)
        candidate["small_png"] = small
    except (OSError, UnsupportedImage, zlib.error) as e:
        print("candidate %s: %s" % (candidate["small"], e), file=sys.stderr)
    return candidate


def best_match(thumb, candidates):
    with ThreadPoolExecutor(8) as pool:
        scored = [c for c in pool.map(lambda c: _score(thumb, c), candidates) if "difference" in c]
    return min(scored, key=lambda c: c["difference"], default=None)


def png_size(path):
    with open(path, "rb") as f:
        data = f.read(24)
    return struct.unpack(">II", data[16:24]) if data[:8] == b"\x89PNG\r\n\x1a\n" else (0, 0)


def image_side(path):
    """Largest side of a png or jpeg, from its header; 0 if unknown."""
    with open(path, "rb") as f:
        data = f.read(65536)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return max(struct.unpack(">II", data[16:24]))
    pos = 2
    while data[:2] == b"\xff\xd8" and pos + 9 < len(data):
        if data[pos] != 0xFF:
            break
        marker, length = data[pos + 1], struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return max(struct.unpack(">HH", data[pos + 5:pos + 9]))
        pos += 2 + length
    return 0


def lookup(args):
    try:
        if image_side(args.thumb) >= args.min_side:
            return {"status": "large"}
        with open(args.thumb, "rb") as f:
            thumb_png = f.read()
        thumb_sha = hashlib.sha1(thumb_png).hexdigest()[:12]
        thumb = fingerprint(args.thumb)
        width, height = png_size(args.thumb)
    except (OSError, UnsupportedImage, zlib.error) as e:
        return {"status": "unsupported", "reason": str(e)}

    os.makedirs(args.cache, exist_ok=True)
    # One track name can have several covers (album, deluxe, single), so files are
    # named by cover: <cover>-<size>.jpg, and <track>-<cover>.png is the small
    # cover that matched, re-checked against the thumbnail before reuse.
    key = hashlib.sha1(("%s\n%s" % (normalize(args.artist), normalize(args.title))).encode()).hexdigest()[:16]
    miss_path = os.path.join(args.cache, "%s-%s.v%d.miss" % (key, thumb_sha, SEARCH_VERSION))

    cached = []
    for ref in glob.glob(os.path.join(args.cache, "%s-*.png" % key)):
        art = os.path.join(args.cache, "%s-%d.jpg" % (ref[:-4].rsplit("-", 1)[1], args.size))
        if os.path.exists(art):
            try:
                cached.append((difference(thumb, fingerprint(ref)), ref, art))
            except (OSError, UnsupportedImage, zlib.error):
                pass
    if cached and min(cached)[0] < args.threshold:
        d, ref, art = min(cached)
        os.utime(art)
        os.utime(ref)
        return {"status": "cached", "path": art, "difference": round(d, 4)}
    if os.path.exists(miss_path) and time.time() - os.path.getmtime(miss_path) < MISS_TTL:
        return {"status": "miss", "cached": True}

    # A wide thumbnail is a video frame (a music video): no cover looks like it, so
    # the cover is taken by name instead, and the frame itself is kept as the
    # reference that brings this cover back from the cache.
    if width > height * 1.2:
        song = ytmusic_song(args.artist, args.title)
        if song:
            cover = hashlib.sha1(song["art"].encode()).hexdigest()[:16]
            art_path = os.path.join(args.cache, "%s-%d.jpg" % (cover, args.size))
            write_atomic(art_path, http_get(full_size_url(song, args.size)))
            write_atomic(os.path.join(args.cache, "%s-%s.png" % (key, cover)), thumb_png)
            prune(args.cache)
            return {"status": "found", "path": art_path, "source": song["source"],
                    "album": song["album"], "by_name": True}
        open(miss_path, "w").close()
        prune(args.cache)
        return {"status": "miss", "reason": "music video, no song by this name"}

    candidates = find_candidates(args.artist, args.title, args.album)
    best = best_match(thumb, candidates)
    if not best or best["difference"] >= args.threshold:
        extra = ytmusic_candidates(args.artist, args.title, args.album)
        best = min(filter(None, (best, best_match(thumb, extra))), key=lambda c: c["difference"], default=None)
        candidates += extra
    tried = [{k: c.get(k) for k in ("source", "album", "difference")} for c in candidates]
    if best and best["difference"] < args.threshold:
        cover = hashlib.sha1(best["art"].encode()).hexdigest()[:16]
        art_path = os.path.join(args.cache, "%s-%d.jpg" % (cover, args.size))
        write_atomic(art_path, http_get(full_size_url(best, args.size)))
        write_atomic(os.path.join(args.cache, "%s-%s.png" % (key, cover)), best["small_png"])
        prune(args.cache)
        return {"status": "found", "path": art_path, "source": best["source"],
                "album": best["album"], "difference": best["difference"], "tried": tried}

    open(miss_path, "w").close()
    prune(args.cache)
    return {"status": "miss", "tried": tried}


def cmd_lookup(args):
    try:
        result = lookup(args)
    except Exception as e:
        result = {"status": "error", "reason": "%s: %s" % (type(e).__name__, e)}
    print(json.dumps(result, ensure_ascii=False))


def cmd_compare(args):
    reference = fingerprint(args.reference)
    for path in args.images:
        print("%.4f %s" % (difference(reference, fingerprint(path)), path))


def cmd_search(args):
    for c in find_candidates(args.artist, args.title, args.album) + ytmusic_candidates(args.artist, args.title, args.album):
        print(json.dumps(c, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(prog="duxart.py")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("lookup")
    p.add_argument("--thumb", required=True, help="the cover the player published (png)")
    p.add_argument("--artist", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--album", default="")
    p.add_argument("--cache", required=True)
    p.add_argument("--size", type=int, default=1200)
    p.add_argument("--min-side", type=int, default=400, help="leave covers at least this large alone")
    p.add_argument("--threshold", type=float, default=THRESHOLD)
    p.set_defaults(func=cmd_lookup)
    p = sub.add_parser("search")
    p.add_argument("--artist", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--album", default="")
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("compare", help="difference between a reference png and others")
    p.add_argument("reference")
    p.add_argument("images", nargs="+")
    p.set_defaults(func=cmd_compare)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
