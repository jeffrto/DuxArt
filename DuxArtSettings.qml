import QtQuick
import qs.Common
import qs.DCommon.Widgets
import qs.Services
import qs.Modules.Plugins

PluginSettings {
    id: root
    pluginId: "duxArt"

    property string lastResult: PluginService.getGlobalVar("duxArt", "lastResult", "")

    Connections {
        target: PluginService
        function onGlobalVarChanged(changedPluginId, varName) {
            if (changedPluginId === "duxArt" && varName === "lastResult")
                root.lastResult = PluginService.getGlobalVar("duxArt", "lastResult", "");
        }
    }

    StyledText {
        width: parent.width
        text: I18n.trFor("duxArt", "Replaces low-resolution album covers with a high-resolution copy, after checking it is the same image.")
        font.pixelSize: Theme.fontSizeSmall
        color: Theme.surfaceVariantText
        wrapMode: Text.WordWrap
    }

    SelectionSetting {
        settingKey: "size"
        label: I18n.trFor("duxArt", "Cover resolution")
        description: I18n.trFor("duxArt", "Larger covers take more disk space and memory. Deezer covers stop at 1200 × 1200.")
        defaultValue: "1200"
        options: [
            {
                label: "1200 × 1200",
                value: "1200"
            },
            {
                label: "3000 × 3000",
                value: "3000"
            },
            {
                label: I18n.trFor("duxArt", "Largest available"),
                value: "10000"
            }
        ]
    }

    SliderSetting {
        settingKey: "minSide"
        label: I18n.trFor("duxArt", "Replace covers smaller than")
        description: I18n.trFor("duxArt", "Players that already send a cover at least this large are left alone.")
        defaultValue: 400
        minimum: 100
        maximum: 1000
        unit: "px"
    }

    StyledText {
        width: parent.width
        visible: root.lastResult !== ""
        text: I18n.trFor("duxArt", "Last track: %1").arg(root.lastResult)
        font.pixelSize: Theme.fontSizeSmall
        color: Theme.surfaceVariantText
        wrapMode: Text.WordWrap
    }
}
