import QtQuick
import qs.Common
import qs.Services
import qs.Modules.Plugins

PluginComponent {
    id: root

    readonly property var log: Log.scoped("DuxArt")

    readonly property int minSide: pluginData.minSide ?? 400

    // track key -> file url of the cover DuxArt published for it
    property var _delivered: ({})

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
        if (!art.url || !art.key)
            return;
        if (_delivered[art.key] === art.url)
            return;
        const side = TrackArtService.resolvedArtSide;
        if (side >= minSide) {
            log.debug("skip", art.key, "side=" + side);
            return;
        }
        log.info("eligible", art.key, "side=" + side);
    }
}
