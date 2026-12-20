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

    // track key -> file url of the high-resolution cover
    property var _found: ({})
    // track key -> url DuxArt published, so its own publish is not handled again
    property var _delivered: ({})
    // track key + low-res url already looked up without success
    property var _missed: ({})
    property var _pending: null
    property int _serial: 0

    Connections {
        target: TrackArtService
        function onArtworkChanged() {
            root._onArtwork();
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
        if (_found[art.key]) {
            _deliver(art.key, _found[art.key], art.source);
            return;
        }
        const side = TrackArtService.resolvedArtSide;
        // side is 0 when the shell could not read it (not a png); the script decides then.
        if (side >= minSide || _missed[art.key + "\n" + art.url])
            return;
        const player = MprisController.activePlayer;
        if (!player || TrackArtService._trackKey(player) !== art.key)
            return;
        _serial++;
        _pending = {
            serial: _serial,
            key: art.key,
            url: art.url,
            source: art.source,
            artist: player.trackArtist || "",
            title: player.trackTitle || ""
        };
        _lookupDelay.restart();
    }

    // Skipping through tracks would otherwise start one search per track.
    Timer {
        id: _lookupDelay
        interval: 400
        onTriggered: root._lookup(root._pending)
    }

    function _lookup(req) {
        if (!req || req.serial !== _serial || req.artist === "" || req.title === "")
            return;
        const command = ["python3", _script, "lookup", "--thumb", Paths.strip(req.url), "--artist", req.artist, "--title", req.title, "--cache", _cacheDir, "--size", String(size)];
        Proc.runCommand(null, command, (output, exitCode) => {
            let result;
            try {
                result = JSON.parse(output);
            } catch (e) {
                log.warn("lookup failed, exit", exitCode, output);
                return;
            }
            log.info(result.status, req.title, "-", req.artist, JSON.stringify(result.tried ?? result.difference ?? result.reason ?? ""));
            if (result.status !== "found" && result.status !== "cached") {
                if (result.status !== "error")
                    _missed[req.key + "\n" + req.url] = true;
                return;
            }
            const url = "file://" + result.path;
            _found[req.key] = url;
            if (TrackArtService.artwork.key === req.key)
                _deliver(req.key, url, TrackArtService.artwork.source);
        }, 0, 60000, root);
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
