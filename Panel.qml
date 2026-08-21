import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

Panel {
  id: root
  moduleName: "io.github.brandonwhitfield.codex-account-switch"
  ipcTarget: "io.github.brandonwhitfield.codex-account-switch"
  manageIpc: false

  readonly property string helper: Quickshell.env("HOME") + "/.config/omarchy/plugins/io.github.brandonwhitfield.codex-account-switch/bin/codex-account-switcher"
  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color urgent: bar ? bar.urgent : Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  property var accounts: []
  property string activeLabel: "Loading…"
  property string statusText: ""
  property string pendingAccountId: ""
  property string pendingAccountLabel: ""
  property string listCommandOutput: ""
  property string commandOutput: ""
  property int selectedIndex: 0
  property bool cursorActive: false

  component PlainAccountButton: BorderSurface {
    id: accountButton

    property string text: ""
    property bool selected: false
    property bool hasCursor: false
    property bool bordered: false
    property color foreground: Color.foreground
    property color accent: Color.accent
    property string fontFamily: Style.font.family
    property real fontSize: Style.font.body

    signal clicked()
    signal hovered(bool isHovered)

    readonly property bool hot: mouseArea.containsMouse || hasCursor
    readonly property color selectedColor: Style.selectedStateColor(foreground, accent)

    implicitHeight: accountLabel.implicitHeight + Style.spacing.controlPaddingY * 2 + 2
    color: hot
      ? Style.hoverFillFor(foreground, accent)
      : selected
        ? Style.selectedFillFor(foreground, accent)
        : "transparent"
    borderSpec: bordered
      ? Border.controlSpec(hot ? "hover-cursor" : "normal", foreground, accent)
      : Border.none()
    radius: Style.cornerRadius

    Text {
      id: accountLabel
      anchors.centerIn: parent
      width: Math.max(0, parent.width - Style.spacing.controlPaddingX * 2)
      text: accountButton.text
      textFormat: Text.PlainText
      color: accountButton.selected ? accountButton.selectedColor : accountButton.foreground
      font.family: accountButton.fontFamily
      font.pixelSize: accountButton.fontSize
      font.bold: accountButton.selected
      elide: Text.ElideRight
      horizontalAlignment: Text.AlignHCenter
    }

    MouseArea {
      id: mouseArea
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: accountButton.clicked()
    }

    HoverHandler {
      onHoveredChanged: accountButton.hovered(hovered)
    }
  }

  function parsePayload(raw) {
    try { return JSON.parse(String(raw || "").trim()) }
    catch (error) { return { status: "error", message: "Account helper returned invalid data" } }
  }

  function applySnapshot(payload) {
    if (!payload || payload.status !== "ok") {
      statusText = payload && payload.message ? String(payload.message) : "Could not read Codex accounts"
      return
    }
    accounts = payload.accounts || []
    activeLabel = String(payload.activeLabel || "Unknown account")
    if (selectedIndex >= accounts.length) selectedIndex = Math.max(0, accounts.length - 1)
  }

  function refresh() {
    if (!listProcess.running) {
      listCommandOutput = ""
      listProcess.running = true
    }
  }

  function requestSwitch(account) {
    if (!account || account.active || switchProcess.running) return
    statusText = "Switching…"
    pendingAccountId = ""
    pendingAccountLabel = ""
    commandOutput = ""
    switchProcess.command = [helper, "switch", "--id", String(account.id), "--relaunch"]
    switchProcess.running = true
  }

  function confirmSwitch() {
    if (pendingAccountId === "" || switchProcess.running) return
    statusText = "Closing Codex and switching…"
    commandOutput = ""
    switchProcess.command = [helper, "switch", "--id", pendingAccountId, "--terminate", "--relaunch"]
    switchProcess.running = true
  }

  function cancelPending() {
    pendingAccountId = ""
    pendingAccountLabel = ""
    statusText = "Switch cancelled"
  }

  function saveCurrent() {
    if (saveProcess.running) return
    statusText = "Waiting for account name…"
    commandOutput = ""
    saveProcess.running = true
  }

  function addAnotherAccount() {
    if (addProcess.running) return
    statusText = "Opening isolated account login…"
    addProcess.running = true
  }

  function finishSwitch(exitCode) {
    var payload = parsePayload(commandOutput)
    if (payload.status === "codex_running") {
      var account = accounts[selectedIndex]
      pendingAccountId = account ? String(account.id) : ""
      pendingAccountLabel = account ? String(account.label) : "selected account"
    } else {
      pendingAccountId = ""
      pendingAccountLabel = ""
    }
    statusText = String(payload.message || (exitCode === 0 ? "Account switched" : "Switch failed"))
    refresh()
  }

  function finishSave(exitCode) {
    var payload = parsePayload(commandOutput)
    statusText = String(payload.message || (exitCode === 0 ? "Account saved" : "Save failed"))
    refresh()
  }

  visible: true
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Component.onCompleted: {
    console.log("codex-account widget ready")
    refresh()
  }
  onOpenedChanged: if (opened) {
    cursorActive = false
    pendingAccountId = ""
    pendingAccountLabel = ""
    statusText = ""
    refresh()
    Qt.callLater(function() { keyCatcher.forceActiveFocus() })
  }

  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { root.refresh(); return "ok" }
  }

  Process {
    id: listProcess
    command: [root.helper, "list"]
    stdout: SplitParser { onRead: function(data) { root.listCommandOutput += String(data) } }
    stderr: SplitParser { onRead: function(data) {} }
    onExited: function(exitCode) {
      if (exitCode === 0) root.applySnapshot(root.parsePayload(root.listCommandOutput))
      else root.statusText = "Could not run account helper"
    }
  }

  Process {
    id: addProcess
    command: ["omarchy-launch-floating-terminal-with-presentation", root.helper, "add-account"]
    onExited: function(exitCode) {
      root.statusText = exitCode === 0
        ? "Account login opened in a terminal. This list refreshes automatically."
        : "Could not open the account login terminal"
    }
  }

  Timer {
    interval: 3000
    running: root.opened
    repeat: true
    onTriggered: root.refresh()
  }

  Process {
    id: switchProcess
    command: []
    stdout: SplitParser { onRead: function(data) { root.commandOutput += String(data) } }
    stderr: SplitParser { onRead: function(data) {} }
    onExited: function(exitCode) { root.finishSwitch(exitCode) }
  }

  Process {
    id: saveProcess
    command: [root.helper, "save-current-ui"]
    stdout: SplitParser { onRead: function(data) { root.commandOutput += String(data) } }
    stderr: SplitParser { onRead: function(data) {} }
    onExited: function(exitCode) { root.finishSave(exitCode) }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "󰊿"
    active: root.pendingAccountId !== ""
    tooltipText: "Switch Codex account"
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) root.saveCurrent()
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(560))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        if (root.accounts.length === 0 || dy === 0) return
        root.cursorActive = true
        root.selectedIndex = Math.max(0, Math.min(root.accounts.length - 1, root.selectedIndex + dy))
      }
      onActivateRequested: {
        if (root.pendingAccountId !== "") root.confirmSwitch()
        else if (root.accounts.length > 0) root.requestSwitch(root.accounts[root.selectedIndex])
      }
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text) {
        if (text === "r" || text === "R") root.refresh()
        else if (text === "a" || text === "A") root.addAnotherAccount()
        else if (text === "u" || text === "U") root.saveCurrent()
      }

      Flickable {
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: parent.width
          spacing: Style.space(12)

          PanelHero {
            width: parent.width
            title: "Codex account"
            foreground: root.foreground
            fontFamily: root.fontFamily
            iconComponent: Component {
              Text {
                text: button.text
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.display
              }
            }
          }

          Text {
            width: parent.width
            text: root.activeLabel
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
            font.letterSpacing: 1.2
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignHCenter
          }

          PanelSectionHeader {
            width: parent.width
            text: "SAVED ACCOUNTS"
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          Text {
            visible: root.accounts.length === 0
            width: parent.width
            text: "No accounts saved yet. Save the active account once, then use Add another account. Do not log out between accounts."
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            wrapMode: Text.WordWrap
          }

          Column {
            id: accountColumn
            width: parent.width
            spacing: Style.spacing.sm

            Repeater {
              model: root.accounts

              PlainAccountButton {
                required property var modelData
                required property int index
                width: accountColumn.width
                text: (modelData.active ? "✓  " : "") + String(modelData.label)
                selected: modelData.active
                hasCursor: root.cursorActive && index === root.selectedIndex
                bordered: true
                foreground: root.foreground
                fontFamily: root.fontFamily
                fontSize: Style.font.body
                onClicked: {
                  root.cursorActive = true
                  root.selectedIndex = index
                  root.requestSwitch(modelData)
                }
                onHovered: function(hovered) {
                  if (hovered) { root.cursorActive = true; root.selectedIndex = index }
                }
              }
            }
          }

          BorderSurface {
            visible: root.pendingAccountId !== ""
            width: parent.width
            implicitHeight: confirmColumn.implicitHeight + Style.spacing.lg * 2
            color: Qt.rgba(root.urgent.r, root.urgent.g, root.urgent.b, 0.10)
            borderSpec: Border.flat(Qt.rgba(root.urgent.r, root.urgent.g, root.urgent.b, 0.35), 1)
            radius: Style.cornerRadius

            Column {
              id: confirmColumn
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.margins: Style.spacing.lg
              spacing: Style.spacing.sm

              Text {
                width: parent.width
                text: "Close Codex, switch to “" + root.pendingAccountLabel + "”, and reopen it?"
                textFormat: Text.PlainText
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                wrapMode: Text.WordWrap
              }

              Row {
                spacing: Style.spacing.sm
                Button {
                  text: "Switch & reopen"
                  bordered: true
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  onClicked: root.confirmSwitch()
                }
                Button {
                  text: "Cancel"
                  bordered: true
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  onClicked: root.cancelPending()
                }
              }
            }
          }

          Text {
            visible: root.statusText !== ""
            width: parent.width
            text: root.statusText
            textFormat: Text.PlainText
            color: root.pendingAccountId !== "" ? root.urgent : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          PanelSeparator { width: parent.width; foreground: root.foreground }

          Button {
            width: parent.width
            text: "Add another account"
            bordered: true
            foreground: root.foreground
            fontFamily: root.fontFamily
            onClicked: root.addAnotherAccount()
          }

          Button {
            width: parent.width
            text: "Update active account"
            bordered: true
            foreground: root.foreground
            fontFamily: root.fontFamily
            onClicked: root.saveCurrent()
          }

          Text {
            width: parent.width
            text: "Add another account uses an isolated login, so the active account is never logged out or revoked. Right-click updates the active account snapshot."
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignHCenter
          }
        }
      }
    }
  }
}
