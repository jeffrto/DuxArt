import QtQuick
import qs.Common
import qs.Services
import qs.Modules.Plugins

PluginComponent {
    id: root

    readonly property var log: Log.scoped("DuxArt")

    Component.onCompleted: log.info("started")
}
