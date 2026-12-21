pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui as Ui
import "I18n.js" as I18n

Ui.Panel {
  id: root
  moduleName: "ubruckhaus.quick-starter"
  manageIpc: false

  property var hostWidget: null
  property var snapshot: ({ store: { seen_welcome: true, active_config_id: "default", autostart_config_id: null, configs: [], custom_workspaces: [] }, workspaces: [] })
  property var apps: []

  property bool settingsOpen: false
  property bool showWelcomeOverlay: false
  property bool openAppsDropdown: false
  property bool queueSortByApp: false
  property string selectedWorkspace: "1"
  property string searchQuery: ""
  property string configMode: "" // "" | "create" | "rename"
  property var undoBackup: null
  property bool launchedFlash: false

  readonly property var store: snapshot.store || ({})
  readonly property var configs: store.configs || []
  readonly property var workspaces: snapshot.workspaces || []
  readonly property var activeConfig: {
    var aid = store.active_config_id
    for (var i = 0; i < configs.length; i++) {
      if (configs[i].id === aid) return configs[i]
    }
    return configs.length > 0 ? configs[0] : ({ id: "default", name: "My Workspace Setup", pairs: [] })
  }
  readonly property var pairs: activeConfig.pairs || []
  readonly property var openApps: snapshot.open_apps || []
  readonly property bool stayOpenOnStart: store.stay_open_on_start !== false
  readonly property bool stayOpenOnClose: store.stay_open_on_close !== false
  readonly property bool skipRunningOnStart: store.skip_running_on_start !== false
  readonly property var sortedPairs: {
    var list = pairs.slice()
    list.sort(function(a, b) {
      if (queueSortByApp) {
        var aa = String(a.app_name || "").toLowerCase()
        var ba = String(b.app_name || "").toLowerCase()
        if (aa < ba) return -1
        if (aa > ba) return 1
      }
      var aws = String(a.workspace || "").trim()
      var bws = String(b.workspace || "").trim()
      var an = parseInt(aws, 10)
      var bn = parseInt(bws, 10)
      var aNum = !isNaN(an) && String(an) === aws
      var bNum = !isNaN(bn) && String(bn) === bws
      if (aNum && bNum && an !== bn) return an - bn
      if (aNum !== bNum) return aNum ? -1 : 1
      var al = aws.toLowerCase()
      var bl = bws.toLowerCase()
      if (al < bl) return -1
      if (al > bl) return 1
      var na = String(a.app_name || "").toLowerCase()
      var nb = String(b.app_name || "").toLowerCase()
      if (na < nb) return -1
      if (na > nb) return 1
      return 0
    })
    return list
  }
  readonly property bool isAutostart: store.autostart_config_id && store.autostart_config_id === activeConfig.id
  readonly property bool showWelcome: (store.seen_welcome === false) || showWelcomeOverlay

  readonly property color fg: Commons.Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property color track: Qt.rgba(fg.r, fg.g, fg.b, 0.12)
  readonly property color fill: Qt.rgba(fg.r, fg.g, fg.b, 0.08)
  readonly property var corners: hostWidget ? hostWidget.corners : ({ card: Style.cornerRadius, control: Style.cornerRadius, small: Style.cornerRadius })
  readonly property string languageSetting: hostWidget ? hostWidget.languageSetting : "auto"
  readonly property string systemLang: hostWidget ? hostWidget.systemLang : "en"

  function t(key, args) { return hostWidget ? hostWidget.t(key, args) : key }
  function send(obj) { if (hostWidget) hostWidget.runCommand(obj) }
  function close() { settingsOpen = false; configMode = ""; showWelcomeOverlay = false; openAppsDropdown = false; visible = false }

  Timer {
    id: undoTimer
    interval: 5000
    repeat: false
    onTriggered: root.undoBackup = null
  }

  Timer {
    id: flashTimer
    interval: 900
    repeat: false
    onTriggered: root.launchedFlash = false
  }

  Timer {
    id: refreshAppsTimer
    interval: 350
    repeat: false
    onTriggered: root.send({ cmd: "refresh_open_apps" })
  }

  readonly property var languageOptions: {
    var opts = [{ value: "auto", label: root.t("systemLanguage", [I18n.languageName(root.systemLang)]) }]
    for (var i = 0; i < I18n.LANGUAGES.length; i++) opts.push(I18n.LANGUAGES[i])
    return opts
  }

  readonly property var cornerOptions: [
    { value: "windows", label: root.t("cornersDesktop") },
    { value: "slight", label: root.t("cornersSlight") },
    { value: "rounded", label: root.t("cornersRounded") },
    { value: "square", label: root.t("cornersSquare") }
  ]

  PopupGlass { inside: keyCatcher; active: root.opened }

  Ui.KeyboardPanel {
    id: kpanel
    panel: root
    contentWidth: fittedContentWidth(Style.space(520))

    Ui.PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: wsInput.activeFocus || searchInput.activeFocus || configInput.activeFocus
      onCloseRequested: {
        if (root.openAppsDropdown && !root.settingsOpen && !root.showWelcome) root.openAppsDropdown = false
        else if (root.configMode !== "") root.configMode = ""
        else if (root.settingsOpen) root.settingsOpen = false
        else root.close()
      }
      onTextKey: function(txt) {
        if (txt === "\b" && root.settingsOpen) root.settingsOpen = false
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Flickable {
        id: flick
        anchors.fill: parent
        clip: true
        contentHeight: column.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentHeight > height

        Column {
          id: column
          width: flick.width
          spacing: Style.space(10)

          Ui.PanelHero {
            width: parent.width
            title: root.t("pluginTitle")
            meta: root.activeConfig.name
            detail: root.pairs.length > 0 ? String(root.pairs.length) : ""
            iconComponent: Text {
              text: "󱓞"
              font.family: root.bar ? root.bar.fontFamily : "sans-serif"
              font.pixelSize: Style.font.display
              color: root.pairs.length > 0 ? Commons.Color.accent : root.dim
              textFormat: Text.PlainText
            }
            trailingControl: Row {
              spacing: Style.space(6)
              visible: !root.settingsOpen
              Ui.Button {
                iconText: "󰋗"
                tooltipText: root.t("welcomeTitle")
                onClicked: {
                  root.openAppsDropdown = false
                  root.showWelcomeOverlay = !root.showWelcomeOverlay
                }
              }
              Ui.Button {
                iconText: "󰒓"
                tooltipText: root.t("settings")
                onClicked: {
                  root.openAppsDropdown = false
                  root.settingsOpen = true
                }
              }
            }
          }

          // SETTINGS PAGE
          Column {
            width: parent.width
            spacing: Style.space(10)
            visible: root.settingsOpen

            Ui.PanelSeparator { width: parent.width }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Ui.Button {
                iconText: "󰁍"
                text: root.t("back") + " · ⌫"
                tooltipText: root.t("backTip")
                onClicked: root.settingsOpen = false
              }
              Text {
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("settings").toUpperCase()
                color: root.fg
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1
                textFormat: Text.PlainText
              }
            }

            Ui.PanelSeparator { width: parent.width }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("language")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                textFormat: Text.PlainText
              }
              CompactDropdown {
                id: langDrop
                options: root.languageOptions
                value: Qt.binding(function() { return root.languageSetting })
                showLabel: false
                fontSize: Style.font.caption
                width: fitWidth
                onChanged: function(picked) {
                  if (root.hostWidget) root.hostWidget.setLanguage(picked)
                  value = Qt.binding(function() { return root.languageSetting })
                }
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("corners")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                textFormat: Text.PlainText
              }
              CompactDropdown {
                options: root.cornerOptions
                value: Qt.binding(function() { return root.hostWidget ? root.hostWidget.cornersSetting : "windows" })
                showLabel: false
                fontSize: Style.font.caption
                width: fitWidth
                onChanged: function(picked) {
                  if (root.hostWidget) root.hostWidget.setCorners(picked)
                }
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.isAutostart ? root.t("autostartOn") : root.t("autostartOff")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
              }
              Ui.ToggleSwitch {
                checked: root.isAutostart
                cursorRing: false
                onToggled: root.send({ cmd: "toggle_autostart" })
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("stayOpenOnStart")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
              }
              Ui.ToggleSwitch {
                checked: root.stayOpenOnStart
                cursorRing: false
                onToggled: root.send({ cmd: "toggle_stay_open_on_start" })
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("stayOpenOnClose")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
              }
              Ui.ToggleSwitch {
                checked: root.stayOpenOnClose
                cursorRing: false
                onToggled: root.send({ cmd: "toggle_stay_open_on_close" })
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(10)
              Text {
                width: Style.space(130)
                anchors.verticalCenter: parent.verticalCenter
                text: root.t("skipRunningOnStart")
                color: root.dim
                font.family: root.bar ? root.bar.fontFamily : "sans-serif"
                font.pixelSize: Style.font.caption
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
              }
              Ui.ToggleSwitch {
                checked: root.skipRunningOnStart
                cursorRing: false
                onToggled: root.send({ cmd: "toggle_skip_running_on_start" })
              }
            }
          }

          // FIRST-START WELCOME VIEW
          Column {
            width: parent.width
            spacing: Style.space(10)
            visible: !root.settingsOpen && root.showWelcome

            Ui.PanelSeparator { width: parent.width }

            Text {
              width: parent.width
              text: root.t("welcomeTitle")
              color: root.fg
              font.family: root.bar ? root.bar.fontFamily : "sans-serif"
              font.pixelSize: Style.font.title
              font.bold: true
              textFormat: Text.PlainText
            }
            Text {
              width: parent.width
              text: root.t("welcomeSub")
              color: root.dim
              font.family: root.bar ? root.bar.fontFamily : "sans-serif"
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
              textFormat: Text.PlainText
            }

            Repeater {
              model: [
                { n: "1", title: root.t("step1Title"), desc: root.t("step1Desc") },
                { n: "2", title: root.t("step2Title"), desc: root.t("step2Desc") },
                { n: "3", title: root.t("step3Title"), desc: root.t("step3Desc") }
              ]
              delegate: Rectangle {
                required property var modelData
                width: parent.width
                height: stepCol.implicitHeight + Style.space(16)
                radius: root.corners.card
                color: root.fill
                border.width: 1
                border.color: root.track

                Row {
                  anchors.fill: parent
                  anchors.margins: Style.space(8)
                  spacing: Style.space(10)
                  Rectangle {
                    width: Style.space(24); height: Style.space(24)
                    radius: width / 2
                    anchors.verticalCenter: parent.verticalCenter
                    color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22)
                    Text {
                      anchors.centerIn: parent
                      text: modelData.n
                      color: Commons.Color.accent
                      font.bold: true
                      font.pixelSize: Style.font.caption
                      textFormat: Text.PlainText
                    }
                  }
                  Column {
                    id: stepCol
                    width: parent.width - Style.space(38)
                    spacing: 2
                    Text { text: modelData.title; color: root.fg; font.pixelSize: Style.font.bodySmall; font.bold: true; textFormat: Text.PlainText }
                    Text { width: parent.width; text: modelData.desc; color: root.dim; font.pixelSize: Style.font.caption; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                  }
                }
              }
            }

            Ui.Button {
              iconText: "󰁔"
              text: root.t("getStarted")
              onClicked: {
                root.showWelcomeOverlay = false
                root.send({ cmd: "dismiss_welcome" })
              }
            }
          }

          // MAIN TWO-COLUMN VIEW
          Column {
            width: parent.width
            spacing: Style.space(10)
            visible: !root.settingsOpen && !root.showWelcome

            Ui.PanelSeparator { width: parent.width }

            // Named Presets Row
            Ui.PanelSectionHeader { text: root.t("presets") }

            Flow {
              width: parent.width
              spacing: Style.space(6)
              visible: root.configMode === ""
              Repeater {
                model: root.configs
                delegate: Ui.Button {
                  required property var modelData
                  text: modelData.name + " (" + (modelData.pairs || []).length + ")"
                  highlighted: modelData.id === root.activeConfig.id
                  onClicked: root.send({ cmd: "select_config", id: modelData.id })
                }
              }
              Ui.Button {
                iconText: "󰐕"
                text: root.t("newPreset")
                onClicked: { configInput.text = ""; root.configMode = "create" }
              }
              Ui.Button {
                iconText: "󰏫"
                tooltipText: root.t("renamePreset")
                onClicked: { configInput.text = root.activeConfig.name; root.configMode = "rename" }
              }
              Ui.Button {
                iconText: "󰆴"
                visible: root.configs.length > 1
                tooltipText: root.t("deletePreset")
                onClicked: root.send({ cmd: "delete_config" })
              }
              Ui.Button {
                iconText: root.isAutostart ? "󰐥" : "󰤆"
                text: root.isAutostart ? root.t("autostartOn") : root.t("autostartOff")
                highlighted: root.isAutostart
                onClicked: root.send({ cmd: "toggle_autostart" })
              }
            }

            Row {
              width: parent.width
              spacing: Style.space(6)
              visible: root.configMode !== ""
              KeyTextField {
                id: configInput
                width: parent.width - Style.space(140)
                placeholderText: root.t("presetNamePlaceholder")
                onAccepted: {
                  if (root.configMode === "create") root.send({ cmd: "create_config", name: text })
                  else if (root.configMode === "rename") root.send({ cmd: "rename_config", name: text })
                  root.configMode = ""
                }
              }
              Ui.Button {
                text: root.t("save")
                onClicked: {
                  if (root.configMode === "create") root.send({ cmd: "create_config", name: configInput.text })
                  else if (root.configMode === "rename") root.send({ cmd: "rename_config", name: configInput.text })
                  root.configMode = ""
                }
              }
              Ui.Button {
                text: root.t("cancel")
                onClicked: root.configMode = ""
              }
            }

            Ui.PanelSeparator { width: parent.width }

            // TWO COLUMNS
            RowLayout {
              width: parent.width
              spacing: Style.space(10)

              // Column 1: Select & Define Workspace
              Rectangle {
                Layout.fillWidth: true
                Layout.preferredWidth: 190
                Layout.preferredHeight: Style.space(230)
                radius: root.corners.card
                color: root.fill
                border.width: 1
                border.color: root.track

                ColumnLayout {
                  anchors.fill: parent
                  anchors.margins: Style.space(8)
                  spacing: Style.space(6)

                  Text { text: root.t("colWorkspace"); color: root.fg; font.pixelSize: Style.font.caption; font.bold: true; textFormat: Text.PlainText }
                  Text { text: root.t("colWorkspaceHint"); color: root.dim; font.pixelSize: Style.font.caption; textFormat: Text.PlainText }

                  ListView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: Style.space(4)
                    model: root.workspaces
                    delegate: Rectangle {
                      required property var modelData
                      readonly property bool sel: modelData.id.toLowerCase() === root.selectedWorkspace.toLowerCase()
                      width: ListView.view.width
                      height: Style.space(30)
                      radius: root.corners.small
                      color: sel ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.25) : "transparent"
                      border.width: sel ? 1 : 0
                      border.color: Commons.Color.accent
                      Behavior on color { ColorAnimation { duration: 180 } }

                      Row {
                        anchors.fill: parent
                        anchors.leftMargin: Style.space(8)
                        spacing: Style.space(8)
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          text: modelData.label
                          color: sel ? Commons.Color.accent : root.fg
                          font.pixelSize: Style.font.bodySmall
                          font.bold: sel
                          textFormat: Text.PlainText
                        }
                      }
                      MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.selectedWorkspace = modelData.id
                      }
                    }
                  }

                  RowLayout {
                    Layout.fillWidth: true
                    spacing: Style.space(4)
                    KeyTextField {
                      id: wsInput
                      Layout.fillWidth: true
                      placeholderText: root.t("defineWorkspace")
                      onAccepted: {
                        if (text.trim().length > 0) {
                          root.send({ cmd: "add_workspace", workspace: text.trim() })
                          root.selectedWorkspace = text.trim()
                          text = ""
                        }
                      }
                    }
                    Ui.Button {
                      iconText: "󰐕"
                      onClicked: {
                        if (wsInput.text.trim().length > 0) {
                          root.send({ cmd: "add_workspace", workspace: wsInput.text.trim() })
                          root.selectedWorkspace = wsInput.text.trim()
                          wsInput.text = ""
                        }
                      }
                    }
                  }
                }
              }

              // Column 2: Pick an App
              Rectangle {
                Layout.fillWidth: true
                Layout.preferredWidth: 290
                Layout.preferredHeight: Style.space(230)
                radius: root.corners.card
                color: root.fill
                border.width: 1
                border.color: root.track

                ColumnLayout {
                  anchors.fill: parent
                  anchors.margins: Style.space(8)
                  spacing: Style.space(6)

                  Text { text: root.t("colApp"); color: root.fg; font.pixelSize: Style.font.caption; font.bold: true; textFormat: Text.PlainText }
                  Text { text: root.t("colAppHint", [root.selectedWorkspace]); color: root.dim; font.pixelSize: Style.font.caption; textFormat: Text.PlainText }

                  KeyTextField {
                    id: searchInput
                    Layout.fillWidth: true
                    placeholderText: root.t("searchApps")
                    onTextChanged: root.searchQuery = text.trim().toLowerCase()
                  }

                  ListView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: Style.space(4)
                    model: {
                      var q = root.searchQuery
                      var out = []
                      for (var i = 0; i < root.apps.length; i++) {
                        if (!q || root.apps[i].name.toLowerCase().indexOf(q) >= 0) out.push(root.apps[i])
                      }
                      return out
                    }
                    delegate: Rectangle {
                      required property var modelData
                      width: ListView.view.width
                      height: Style.space(30)
                      radius: root.corners.small
                      color: appHover.containsMouse ? root.track : "transparent"
                      Behavior on color { ColorAnimation { duration: 120 } }

                      Row {
                        anchors.fill: parent
                        anchors.leftMargin: Style.space(8)
                        anchors.rightMargin: Style.space(8)
                        spacing: Style.space(8)
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          text: modelData.name
                          color: root.fg
                          font.pixelSize: Style.font.bodySmall
                          elide: Text.ElideRight
                          width: parent.width - Style.space(22)
                          textFormat: Text.PlainText
                        }
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          text: "+"
                          color: Commons.Color.accent
                          font.bold: true
                          textFormat: Text.PlainText
                        }
                      }
                      MouseArea {
                        id: appHover
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                          root.undoBackup = null
                          root.send({
                            cmd: "add_pair",
                            workspace: root.selectedWorkspace,
                            app_name: modelData.name,
                            exec: modelData.exec,
                            icon: modelData.icon || ""
                          })
                        }
                      }
                    }
                  }
                }
              }
            }

            // Ready to Start Queue
            RowLayout {
              width: parent.width
              Ui.PanelSectionHeader {
                Layout.fillWidth: true
                text: root.t("readyToStart", [root.pairs.length])
              }
              Ui.Button {
                text: root.queueSortByApp ? root.t("sortByApp") : root.t("sortByWs")
                onClicked: root.queueSortByApp = !root.queueSortByApp
              }
            }

            Text {
              width: parent.width
              visible: root.pairs.length === 0
              text: root.t("emptyQueue")
              color: root.dim
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
              textFormat: Text.PlainText
            }

            Repeater {
              model: root.sortedPairs
              delegate: Rectangle {
                required property var modelData
                width: parent.width
                height: Style.space(32)
                radius: root.corners.small
                color: root.launchedFlash ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22) : root.fill
                border.width: 1
                border.color: root.track
                Behavior on color { ColorAnimation { duration: 250 } }

                Row {
                  anchors.fill: parent
                  anchors.leftMargin: Style.space(8)
                  anchors.rightMargin: Style.space(6)
                  spacing: Style.space(8)
                  Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: wsTag.implicitWidth + Style.space(10)
                    height: Style.space(20)
                    radius: Style.space(5)
                    color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.20)
                    Text {
                      id: wsTag
                      anchors.centerIn: parent
                      text: "WS " + modelData.workspace
                      color: Commons.Color.accent
                      font.pixelSize: Style.font.caption
                      font.bold: true
                      textFormat: Text.PlainText
                    }
                  }
                  Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "→  " + modelData.app_name
                    color: root.fg
                    font.pixelSize: Style.font.bodySmall
                    width: parent.width - wsTag.implicitWidth - Style.space(48)
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                  }
                  Ui.Button {
                    anchors.verticalCenter: parent.verticalCenter
                    iconText: "󰅖"
                    onClicked: root.send({ cmd: "remove_pair", id: modelData.id })
                  }
                }
              }
            }

            // Undo Banner
            Rectangle {
              width: parent.width
              height: Style.space(32)
              radius: root.corners.small
              visible: root.undoBackup !== null
              color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.14)
              Row {
                anchors.fill: parent
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(8)
                spacing: Style.space(8)
                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  text: root.undoBackup ? root.t("clearedMsg", [root.undoBackup.length]) : ""
                  color: root.fg
                  font.pixelSize: Style.font.caption
                  width: parent.width - Style.space(80)
                  textFormat: Text.PlainText
                }
                Ui.Button {
                  anchors.verticalCenter: parent.verticalCenter
                  text: root.t("undo")
                  onClicked: {
                    if (root.undoBackup) {
                      root.send({ cmd: "restore_pairs", pairs: root.undoBackup })
                      root.undoBackup = null
                    }
                  }
                }
              }
            }

            // Open Apps Dropdown
            Rectangle {
              width: parent.width
              height: openAppsCol.implicitHeight + Style.space(16)
              radius: root.corners.small
              visible: root.openAppsDropdown
              color: root.fill
              border.width: 1
              border.color: root.track

              Column {
                id: openAppsCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Style.space(8)
                spacing: Style.space(6)

                RowLayout {
                  width: parent.width
                  Text {
                    Layout.fillWidth: true
                    text: root.t("openAppsCount", [root.openApps.length])
                    color: root.fg
                    font.pixelSize: Style.font.caption
                    font.bold: true
                    textFormat: Text.PlainText
                  }
                  Ui.Button {
                    text: root.t("closeAllCount", [root.openApps.length])
                    enabled: root.openApps.length > 0
                    onClicked: {
                      root.send({ cmd: "close_all_apps" })
                      root.openAppsDropdown = false
                      refreshAppsTimer.restart()
                      if (!root.stayOpenOnClose) root.close()
                    }
                  }
                }

                Text {
                  width: parent.width
                  visible: root.openApps.length === 0
                  text: root.t("noOpenApps")
                  color: root.dim
                  font.pixelSize: Style.font.caption
                  textFormat: Text.PlainText
                }

                Flickable {
                  width: parent.width
                  height: Math.min(openAppsList.implicitHeight, Style.space(140))
                  contentHeight: openAppsList.implicitHeight
                  clip: true
                  visible: root.openApps.length > 0
                  boundsBehavior: Flickable.StopAtBounds

                  Column {
                    id: openAppsList
                    width: parent.width
                    spacing: Style.space(4)
                    Repeater {
                      model: root.openApps
                      delegate: Rectangle {
                        required property var modelData
                        width: parent.width
                        height: Style.space(28)
                        radius: root.corners.small
                        color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
                        Row {
                          anchors.fill: parent
                          anchors.leftMargin: Style.space(6)
                          anchors.rightMargin: Style.space(4)
                          spacing: Style.space(6)
                          Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            visible: (modelData.workspace || "") !== ""
                            width: openWsTag.implicitWidth + Style.space(8)
                            height: Style.space(18)
                            radius: Style.space(4)
                            color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.18)
                            Text {
                              id: openWsTag
                              anchors.centerIn: parent
                              text: "WS " + (modelData.workspace || "")
                              color: Commons.Color.accent
                              font.pixelSize: Style.font.caption
                              font.bold: true
                              textFormat: Text.PlainText
                            }
                          }
                          Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: (modelData.app_name || "") + (modelData.title && modelData.title !== modelData.app_name ? " — " + modelData.title : "")
                            color: root.fg
                            font.pixelSize: Style.font.caption
                            width: parent.width - ((modelData.workspace || "") !== "" ? openWsTag.implicitWidth + Style.space(16) : 0) - Style.space(34)
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                          }
                          Ui.Button {
                            anchors.verticalCenter: parent.verticalCenter
                            iconText: "󰅖"
                            onClicked: {
                              root.send({ cmd: "close_one_app", id: modelData.id })
                              refreshAppsTimer.restart()
                              if (!root.stayOpenOnClose) root.close()
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }

            Ui.PanelSeparator { width: parent.width }

            // Action Row: Clear All, Open Apps Dropdown & Start All
            RowLayout {
              width: parent.width
              spacing: Style.space(8)
              Ui.Button {
                iconText: "󰆴"
                text: root.t("clearAll")
                enabled: root.pairs.length > 0
                onClicked: {
                  root.undoBackup = root.pairs.slice()
                  undoTimer.restart()
                  root.send({ cmd: "clear_all" })
                }
              }
              Item { Layout.fillWidth: true }
              Ui.Button {
                iconText: root.openAppsDropdown ? "󰅃" : "󰅀"
                text: root.t("openAppsCount", [root.openApps.length])
                onClicked: {
                  root.openAppsDropdown = !root.openAppsDropdown
                  if (root.openAppsDropdown) root.send({ cmd: "refresh_open_apps" })
                }
              }
              Ui.Button {
                iconText: "󰐊"
                text: root.pairs.length > 0 ? root.t("startAllCount", [root.pairs.length]) : root.t("startAll")
                highlighted: root.pairs.length > 0
                enabled: root.pairs.length > 0
                onClicked: {
                  root.launchedFlash = true
                  flashTimer.restart()
                  root.send({ cmd: "start_all" })
                  refreshAppsTimer.restart()
                  if (!root.stayOpenOnStart) root.close()
                }
              }
            }
          }
        }
      }
    }
  }
}
