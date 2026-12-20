# DuxArt

High-resolution album artwork for DuxShell media players.

Some players hand the shell a tiny cover. Chrome is the usual one: YouTube Music
in Chrome publishes a 120–150 px thumbnail over MPRIS, and the Bento player,
the dash overview card, the bar and the media OSD all scale it up. DuxArt looks up the
same cover at 1200 × 1200 (or larger) and gives that to the shell instead.

| Before | After |
| --- | --- |
| ![Chrome's 120 px cover](assets/before.png) | ![The same cover from iTunes at 1200 px](assets/after.png) |

## How it works

1. When the shell publishes a cover smaller than 400 px, DuxArt searches iTunes
   and Deezer by artist and title, and by album when the player sends one.
   If neither has the cover, it searches YouTube Music itself, which has the
   reissues and label uploads the other two lack.
2. Each result's cover is compared, pixel by pixel at 32 × 32, with the
   thumbnail the player sent. It only counts as a match if they are nearly the
   same image, so a different recording or edition with the same title is
   rejected.
3. The matching cover is downloaded, cached, and handed to the shell, which
   also recomputes its media colors from it.

If nothing matches, the original cover stays.

Music videos are the exception: their thumbnail is wide and no cover looks like
it, so DuxArt shows the cover of the song YouTube Music lists under the same
title and artist. That cover is chosen by name, not checked against the image.

## Requirements

- DuxShell 2.2 or newer
- `python3` (standard library only)

## Install

From the plugin browser in Settings, or:

```sh
dms plugins install duxArt
```

## Settings

- **Cover resolution:** 1200 × 1200, 3000 × 3000, or the largest available
  (up to 4000 × 4000 on iTunes; Deezer stops at 1200 × 1200; YouTube Music
  gives what it has, often 1200 to 1500).
- **Replace covers smaller than:** players that already send a larger cover are
  left alone.

The settings page also shows what happened with the last track.

## Cache

Covers are kept in `~/.cache/dms/duxart/` and removed after 30 days without
use. Tracks with no match are not searched again for 7 days.

## Limitations

- The comparison needs the player's cover as a PNG, which is what Chrome sends.
  Small covers in other formats are left as they are.
- YouTube Music has no public API. DuxArt sends the same search request as its
  web page; if YouTube changes it, that source stops finding covers and iTunes
  and Deezer keep working.
- DuxArt hands the cover to the shell through an internal function of
  `TrackArtService`, since there is no plugin API for it yet. If a DuxShell
  update changes it, DuxArt stops replacing covers and logs a warning; nothing
  else breaks.

## Troubleshooting

`duxart.py` can be run by hand:

```sh
python3 duxart.py search --artist "Daft Punk" --title "Get Lucky"
python3 duxart.py compare thumbnail.png candidate.png
```

## License

MIT
