#!/usr/bin/env python3
"""DuxArt helper: find a high-resolution copy of a low-resolution cover.

Standard library only, so the plugin needs nothing but python3.

    duxart.py search --artist A --title T
"""
import argparse
import json
import locale
import re
import sys
import unicodedata
import urllib.parse
import urllib.request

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
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
