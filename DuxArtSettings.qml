import QtQuick
import qs.Common
import qs.DCommon.Widgets
import qs.Modules.Plugins

PluginSettings {
    id: root
    pluginId: "duxArt"

    StyledText {
        width: parent.width
        text: I18n.trFor("duxArt", "Replaces low-resolution album covers with a high-resolution copy, after checking it is the same image.")
        font.pixelSize: Theme.fontSizeSmall
        color: Theme.surfaceVariantText
        wrapMode: Text.WordWrap
    }
}
