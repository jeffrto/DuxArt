import QtQuick
import qs.Common
import qs.Services
import qs.Modules.Plugins

PluginComponent {
    id: root

    readonly property var log: Log.scoped("DuxArt")

    readonly property int minSide: Number(pluginData.minSide ?? 400)
    readonly property int size: Number(pluginData.size ?? 1200)

    readonly property string _script: Paths.strip(Qt.resolvedUrl("duxart.py"))
    readonly property string _cacheDir: Paths.strip(Paths.cache) + "/duxart"

    // track key + low-res url -> file url of the high-resolution cover
    property var _found: ({})
    // track key -> url DuxArt published, so its own publish is not handled again
    property var _delivered: ({})
    // track key + low-res url already looked up without success, or being looked up
    property var _missed: ({})
    property var _running: ({})
    property var _pending: null
    property int _serial: 0

    onSizeChanged: _found = {}

    Connections {
        target: TrackArtService
        // artworkChanged fires inside TrackArtService._publish, which clears its
        // pending candidate right after; a cover committed from here would be lost.
        function onArtworkChanged() {
            Qt.callLater(root._onArtwork);
        }
    }

    Component.onCompleted: {
        log.info("started");
        _onArtwork();
    }

    function _onArtwork() {
        const art = TrackArtService.artwork;
        if (!art.url || !art.key || _delivered[art.key] === art.url)
            return;
        // Chrome keeps one trackid per tab, so the same title can come back with
        // another cover; the low-res url is part of the key for that reason.
        const attempt = art.key + "\n" + art.url;
        if (_found[attempt]) {
            _deliver(art.key, _found[attempt], art.source);
            return;
        }
        const side = TrackArtService.resolvedArtSide;
        // side is 0 when the shell could not read it (not a png); the script decides then.
        if (side >= minSide || _missed[attempt] || _running[attempt])
            return;
        const player = MprisController.activePlayer;
        if (!player || TrackArtService._trackKey(player) !== art.key)
            return;
        _serial++;
        _pending = {
            serial: _serial,
            attempt: attempt,
            key: art.key,
            url: art.url,
            source: art.source,
            artist: player.trackArtist || "",
            title: player.trackTitle || "",
            album: player.trackAlbum || ""
        };
        _lookupDelay.restart();
    }

    // Skipping through tracks would otherwise start one search per track.
    Timer {
        id: _lookupDelay
        interval: 150
        onTriggered: root._lookup(root._pending)
    }

    function _lookup(req) {
        if (!req || req.serial !== _serial || req.artist === "" || req.title === "")
            return;
        _running[req.attempt] = true;
        const command = ["python3", _script, "lookup", "--thumb", Paths.strip(req.url), "--artist", req.artist, "--title", req.title, "--album", req.album, "--cache", _cacheDir, "--size", String(size), "--min-side", String(minSide)];
        Proc.runCommand(null, command, (output, exitCode) => {
            delete _running[req.attempt];
            let result;
            try {
                result = JSON.parse(output);
            } catch (e) {
                log.warn("lookup failed, exit", exitCode, output);
                return;
            }
            if (result.status === "large")
                return;
            log.info(result.status, req.title, "-", req.artist, JSON.stringify(result.tried ?? result.difference ?? result.reason ?? result.album ?? ""));
            _report(req, result);
            if (result.status !== "found" && result.status !== "cached") {
                if (result.status !== "error")
                    _missed[req.attempt] = true;
                return;
            }
            const url = "file://" + result.path;
            _found[req.attempt] = url;
            if (TrackArtService.artwork.key === req.key)
                _deliver(req.key, url, TrackArtService.artwork.source);
        }, 0, 60000, root);
    }

    function _report(req, result) {
        const labels = {
            found: result.by_name ? I18n.trFor("duxArt", "music video: cover of the song by this name (%1)").arg(result.source) : I18n.trFor("duxArt", "high-resolution cover found (%1)").arg(result.source),
            cached: I18n.trFor("duxArt", "high-resolution cover from cache"),
            miss: I18n.trFor("duxArt", "no matching cover found, kept the original"),
            unsupported: I18n.trFor("duxArt", "the player's cover is not a PNG, kept the original"),
            error: I18n.trFor("duxArt", "lookup failed: %1").arg(result.reason)
        };
        PluginService.setGlobalVar("duxArt", "lastResult", req.title + " — " + (labels[result.status] ?? result.status));
    }

    // _commit is TrackArtService internals, not plugin API: it re-checks that the
    // track is still current and recomputes the cover colors.
    function _deliver(key, url, source) {
        if (typeof TrackArtService._commit !== "function") {
            log.warn("TrackArtService._commit is gone; this DuxShell version is not supported");
            return;
        }
        _delivered[key] = url;
        TrackArtService._commit(url, key, source);
    }
}
