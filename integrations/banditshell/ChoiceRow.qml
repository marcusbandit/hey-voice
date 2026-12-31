import QtQuick
import qs.config
import qs.components

Item {
    id: root

    property var row: null

    readonly property var props: root.row?.props ?? ({})
    readonly property var options: root.props.options ?? []
    readonly property bool selected: root.row?.selected ?? false
    readonly property bool hasLevel: root.props.level !== undefined && root.props.level !== null
    property int picked: Math.max(0, root.options.findIndex(o => o.id === root.props.current))
    property int level: root.props.level ?? 0

    onPropsChanged: {
        root.picked = Math.max(0, root.options.findIndex(o => o.id === root.props.current));
        root.level = root.props.level ?? 0;
    }

    function pick(index: int): void {
        if (index < 0 || index >= root.options.length || index === root.picked)
            return;
        root.picked = index;
        root.row?.act(`set:${root.props.target}:${root.options[index].id}`);
    }

    function nudge(steps: int): void {
        root.level = Math.max(0, Math.min(90, root.level + steps * 5));
        send.restart();
    }

    function claimKey(event: var): bool {
        const ctrl = event.modifiers & Qt.ControlModifier;
        if (event.key === Qt.Key_Left || event.key === Qt.Key_Right) {
            const step = event.key === Qt.Key_Left ? -1 : 1;
            if (root.hasLevel && (ctrl || root.options.length < 2))
                root.nudge(step);
            else
                root.pick(root.picked + step);
            return true;
        }
        return false;
    }

    Timer {
        id: send

        interval: 300
        onTriggered: root.row?.act(`level:${root.props.target}:${root.level}`)
    }

    function tone(id: string): color {
        if (id === "pause")
            return Appearance.colour.accent;
        if (id === "dim")
            return Appearance.colour.warning;
        if (id === "mute")
            return Appearance.colour.alarm;
        return Appearance.colour.textFaint;
    }

    Icon {
        id: mark

        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        size: Appearance.sizes.launcherIcon
        name: root.props.icon ?? "graphic_eq"
        fill: root.props.playing ? 1 : 0
        color: root.props.playing ? root.tone(root.options[root.picked]?.id ?? "") : root.selected ? Appearance.colour.text : Appearance.colour.textDim
    }

    StyledText {
        id: title

        anchors.left: mark.right
        anchors.leftMargin: Appearance.padding.normal
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(implicitWidth, controls.x - x - Appearance.padding.large)
        text: root.row?.item?.title ?? ""
        font.pixelSize: Appearance.font.size.normal
        color: root.selected ? Appearance.colour.text : Appearance.colour.textDim
        elide: Text.ElideRight
    }

    StyledText {
        anchors.left: title.right
        anchors.leftMargin: Appearance.padding.large
        anchors.right: controls.left
        anchors.rightMargin: Appearance.padding.large
        anchors.baseline: title.baseline
        text: !root.selected ? root.row?.item?.subtitle ?? "" : root.options.length < 2 ? "Left and Right change it" : root.hasLevel && root.options[root.picked]?.id === "dim" ? "Left, Right, and Ctrl for the level" : "Left and Right choose"
        font.pixelSize: Appearance.font.size.small
        color: Appearance.colour.textFaint
        elide: Text.ElideRight
    }

    Row {
        id: controls

        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Appearance.padding.large

        Row {
            anchors.verticalCenter: parent.verticalCenter
            spacing: Appearance.padding.normal
            visible: root.hasLevel && (root.options.length < 2 || root.options[root.picked]?.id === "dim")

            Slider {
                anchors.verticalCenter: parent.verticalCenter
                width: Appearance.font.size.normal * 8
                from: 0
                to: 90
                step: 5
                value: root.level
                litOverride: Appearance.colour.warning
                warnAbove: -1
                onMoved: v => {
                    root.level = Math.round(v / 5) * 5;
                    send.restart();
                }
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                width: Appearance.font.size.small * 3
                text: `${root.level}%`
                font.pixelSize: Appearance.font.size.small
                color: Appearance.colour.warning
            }
        }

        Segments {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.options.length > 1
            fit: true
            zoom: 0.9
            options: root.options.map(o => o.label)
            current: root.picked
            onPicked: index => root.pick(index)
        }
    }
}
