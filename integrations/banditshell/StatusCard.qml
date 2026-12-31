import QtQuick
import qs.config
import qs.components

Item {
    id: root

    property var row: null

    readonly property var props: root.row?.props ?? ({})
    readonly property bool selected: root.row?.selected ?? false
    readonly property string phase: root.props.phase ?? "offline"
    readonly property var playing: root.props.playing ?? []
    readonly property bool live: root.phase === "listening"

    function tone(action: string): color {
        if (action === "pause")
            return Appearance.colour.accent;
        if (action === "dim")
            return Appearance.colour.warning;
        if (action === "mute")
            return Appearance.colour.alarm;
        return Appearance.colour.textFaint;
    }

    SquircleRect {
        id: badge

        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Appearance.sizes.launcherIcon * 2
        height: width
        pill: "object"
        color: root.live ? Appearance.colour.alarmFill : root.phase === "offline" ? Appearance.colour.fill : Appearance.colour.accentFill

        Icon {
            anchors.centerIn: parent
            size: Appearance.sizes.launcherIcon
            name: root.phase === "offline" ? "mic_off" : "mic"
            fill: root.live ? 1 : 0
            color: root.live ? Appearance.colour.alarm : root.phase === "offline" ? Appearance.colour.textFaint : Appearance.colour.accent

            SequentialAnimation on scale {
                running: root.live
                loops: Animation.Infinite
                NumberAnimation { to: 1.15; duration: 500; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1; duration: 500; easing.type: Easing.InOutSine }
            }
        }
    }

    Column {
        anchors.left: badge.right
        anchors.leftMargin: Appearance.padding.large
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Appearance.padding.small / 2

        StyledText {
            width: parent.width
            text: root.row?.item?.title ?? ""
            font.pixelSize: Appearance.font.size.large
            color: root.selected ? Appearance.colour.text : Appearance.colour.textDim
            elide: Text.ElideRight
        }

        Row {
            width: parent.width
            spacing: Appearance.padding.large
            visible: root.playing.length > 0

            Repeater {
                model: root.playing

                delegate: Row {
                    required property var modelData

                    spacing: Appearance.padding.small

                    SquircleRect {
                        anchors.verticalCenter: parent.verticalCenter
                        width: Appearance.font.size.small / 1.6
                        height: width
                        pill: "object"
                        color: root.tone(modelData.action)
                    }

                    StyledText {
                        text: `${modelData.name} ${modelData.effect.toLowerCase()}`
                        font.pixelSize: Appearance.font.size.small
                        color: Appearance.colour.textDim
                    }
                }
            }
        }

        StyledText {
            width: parent.width
            visible: root.playing.length === 0
            text: root.row?.item?.subtitle ?? ""
            font.pixelSize: Appearance.font.size.small
            color: Appearance.colour.textFaint
            elide: Text.ElideRight
        }
    }
}
