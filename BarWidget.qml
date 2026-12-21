pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui as Ui
import "I18n.js" as I18n
import "corners.js" as Corners

Ui.BarWidget {
  id: root
  moduleName: "ubruckhaus.quick-starter"

  property var snapshot: ({ ok: true, store: { seen_welcome: true, active_config_id: "default", autostart_config_id: null, configs: [{ id: "default", name: "My Workspace Setup", pairs: [] }], custom_workspaces: [] }, workspaces: [], apps: [] })
  readonly property string scriptPath: Qt.resolvedUrl("scripts/quick-starter.py").toString().replace(/^file:\/\//, "")
  property var allApps: []
  property var cmdQueue: []
  property bool snapQueued: false

  onSnapshotChanged: {
    if (panelLoader.item) {
      panelLoader.item.snapshot = root.snapshot
      if (root.allApps.length > 0) panelLoader.item.apps = root.allApps
    }
  }
  onAllAppsChanged: if (panelLoader.item) panelLoader.item.apps = root.allApps

  readonly property var activeConfig: {
    var s = snapshot.store || {}
    var cfgs = s.configs || []
    var aid = s.active_config_id
    for (var i = 0; i < cfgs.length; i++) {
      if (cfgs[i].id === aid) return cfgs[i]
    }
    return cfgs.length > 0 ? cfgs[0] : ({ id: "default", name: "Default", pairs: [] })
  }
  readonly property int pairCount: (activeConfig.pairs || []).length

  readonly property string systemLang: I18n.systemLanguage(Quickshell.env("LC_ALL"), Quickshell.env("LC_MESSAGES"), Quickshell.env("LANG"))
  readonly property string languageSetting: String(root.setting("language", "auto"))
  readonly property string lang: I18n.resolve(languageSetting, systemLang)
  function t(key, args) { return I18n.tr(lang, key, args) }
  function tn(key, n, args) { return I18n.trn(lang, key, n, args) }
  function setLanguage(code) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var next = Object.assign({}, root.settings || {})
    if (code === "auto") delete next.language
    else next.language = code
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }

  readonly property string cornersSetting: Corners.choice(String(root.setting("corners", "windows")))
  readonly property var corners: Corners.sizes(cornersSetting, Style.cornerRadius)
  function setCorners(code) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var c = Corners.choice(code)
    var next = Object.assign({}, root.settings || {})
    if (c === "windows") delete next.corners
    else next.corners = c
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }

  function refreshSnapshot() {
    if (cmdProc.running || cmdQueue.length > 0) {
      snapQueued = true
      return
    }
    if (!snapProc.running) snapProc.running = true
  }

  function runCommand(obj) {
    if (cmdProc.running) {
      cmdQueue.push(obj)
      return
    }
    cmdProc.pendingArg = JSON.stringify(obj)
    cmdProc.running = true
  }

  Process {
    id: snapProc
    command: ["python3", root.scriptPath, "--snapshot"]
    running: true
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var data = JSON.parse(text)
          if (data && data.ok) {
            if (Array.isArray(data.apps)) root.allApps = data.apps
            if (!cmdProc.running && root.cmdQueue.length === 0) {
              root.snapshot = Object.assign({}, root.snapshot || {}, data)
            }
          }
        } catch (e) {}
      }
    }
  }

  Process {
    id: cmdProc
    property string pendingArg: "{}"
    command: ["python3", root.scriptPath, "--json", pendingArg]
    running: false
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var data = JSON.parse(text)
          if (data && data.ok) root.snapshot = Object.assign({}, root.snapshot || {}, data)
        } catch (e) {}
      }
    }
    onExited: {
      if (root.cmdQueue.length > 0) {
        var next = root.cmdQueue.shift()
        cmdProc.pendingArg = JSON.stringify(next)
        cmdProc.running = true
      } else if (root.snapQueued) {
        root.snapQueued = false
        if (!snapProc.running) snapProc.running = true
      }
    }
  }

  readonly property bool opened: panelLoader.item ? panelLoader.item.opened : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing : false
  function open() { refreshSnapshot(); if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function toggle() { if (!opened) refreshSnapshot(); if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() { if (panelLoader.item) panelLoader.item.closeForPopoutSwitch() }

  function injectPanel() {
    if (!panelLoader.item) return
    panelLoader.item.bar = root.bar
    panelLoader.item.anchorItem = chip
    panelLoader.item.hostWidget = root
    panelLoader.item.snapshot = root.snapshot
    panelLoader.item.apps = root.allApps
  }

  onBarChanged: injectPanel()

  Loader {
    id: panelLoader
    source: Qt.resolvedUrl("Panel.qml") + "?load=" + Date.now()
    visible: false
    onLoaded: {
      root.injectPanel()
      Qt.callLater(root.injectPanel)
    }
  }

  Ui.WidgetButton {
    id: chip
    bar: root.bar
    iconText: "󱓞"
    text: root.pairCount > 0 ? String(root.pairCount) : ""
    dimmed: root.pairCount === 0
    active: root.opened
    tooltipText: root.opened ? "" : (root.pairCount > 0 ? root.t("tooltipActive", [root.activeConfig.name, root.pairCount]) : root.t("tooltipEmpty"))
    onClicked: root.toggle()
    onRightClicked: if (root.pairCount > 0) root.runCommand({ cmd: "start_all" })
  }
}
