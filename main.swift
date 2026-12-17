import AppKit

struct ProxyState: Decodable {
    let names: [String]
    let selected: Int?
    let times: [Int?]?
    let enabled: Bool
    let ready: Bool
}

struct ProxyError: Error, Decodable {
    let error: String
}

func request(_ action: String, input: String? = nil) throws -> ProxyState {
    let task = Process()
    let output = Pipe()
    let source = Pipe()
    task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    task.arguments = ["-I", "-B", Bundle.main.url(forResource: "proxy", withExtension: "py")!.path, action]
    task.standardOutput = output
    task.standardInput = source
    task.standardError = FileHandle.nullDevice
    try task.run()
    if let input {
        try source.fileHandleForWriting.write(contentsOf: Data(input.utf8))
    }
    try source.fileHandleForWriting.close()
    let data = output.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    let decoder = JSONDecoder()
    if let failure = try? decoder.decode(ProxyError.self, from: data) {
        throw failure
    }
    return try decoder.decode(ProxyState.self, from: data)
}

final class MenuController: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let menu = NSMenu()
    private let worker = DispatchQueue(label: "local.codex-xray.menu")
    private var state: ProxyState?
    private var times: [Int?]?
    private var progress: String?
    private var refreshing = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        menu.autoenablesItems = false
        menu.delegate = self
        item.menu = menu
        item.button?.title = " Xray"
        item.button?.imagePosition = .imageLeading
        perform("start", message: "Проверка прокси…")
    }

    func menuWillOpen(_ menu: NSMenu) {
        if progress == nil && !refreshing {
            perform("status")
        }
    }

    private func add(_ title: String, _ symbol: String, action: Selector) {
        let entry = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
        entry.target = self
        entry.isEnabled = progress == nil
        entry.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
    }

    private func render() {
        let enabled = state?.enabled == true
        let working = enabled && state?.ready == true
        let status = working ? "Прокси включён" : (enabled ? "Прокси недоступен" : "Прокси выключен")
        let heading = progress ?? (state == nil ? "Состояние неизвестно" : status)
        let symbol = working ? "checkmark.shield.fill" : (enabled ? "exclamationmark.triangle" : "pause.circle")
        item.button?.image = NSImage(systemSymbolName: progress == nil ? symbol : "ellipsis.circle",
                                     accessibilityDescription: heading)
        if let state, let index = state.selected, state.names.indices.contains(index) {
            item.button?.toolTip = heading + " · " + state.names[index]
        } else {
            item.button?.toolTip = heading
        }
        menu.removeAllItems()
        menu.addItem(.sectionHeader(title: heading + " · Wi-Fi"))
        if let state {
            add(enabled ? "Выключить прокси" : "Включить прокси", "power", action: #selector(toggle))
            if enabled && !working {
                add("Восстановить подключение", "arrow.clockwise", action: #selector(recover))
            }
            menu.addItem(.separator())
            let header = state.selected == nil ? "Текущий сервер вне подписки" : "Серверы"
            menu.addItem(.sectionHeader(title: header))
            for (index, name) in state.names.enumerated() {
                var title = name
                if let times, times.indices.contains(index) {
                    title += "    " + (times[index].map { "\($0) мс" } ?? "Недоступен")
                }
                let entry = menu.addItem(withTitle: title, action: #selector(selectServer(_:)), keyEquivalent: "")
                entry.target = self
                entry.tag = index
                entry.state = state.selected == index ? .on : .off
                entry.isEnabled = progress == nil
            }
            menu.addItem(.separator())
            if !state.names.isEmpty {
                add("Проверить задержку", "gauge.with.dots.needle.67percent", action: #selector(check))
            }
        }
        add("Обновить подписку из буфера", "arrow.triangle.2.circlepath", action: #selector(update))
        menu.addItem(.separator())
        add("Выйти из приложения", "xmark.circle", action: #selector(quit))
        menu.items.last?.toolTip = "Закрыть меню и сохранить текущее состояние прокси"
    }

    private func perform(_ action: String, message: String? = nil, input: String? = nil) {
        if let message {
            progress = message
            render()
        } else {
            refreshing = true
        }
        worker.async {
            let result = Result { try request(action, input: input) }
            DispatchQueue.main.async {
                if action == "status" {
                    self.refreshing = false
                    if self.progress != nil { return }
                } else {
                    self.progress = nil
                }
                switch result {
                case .success(let newState):
                    let old = self.state
                    self.state = newState
                    if action == "status" && old?.enabled == newState.enabled && old?.ready == newState.ready
                        && old?.names == newState.names && old?.selected == newState.selected { return }
                    if old?.names != newState.names || action == "import" { self.times = nil }
                    if let times = newState.times { self.times = times }
                    self.render()
                case .failure(let error):
                    if action == "status" { self.state = nil }
                    self.render()
                    if action != "status" {
                        self.alert((error as? ProxyError)?.error ?? "Не удалось запустить управление Xray.")
                        self.perform("status")
                    }
                }
            }
        }
    }

    private func alert(_ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let dialog = NSAlert()
        dialog.messageText = "Codex Xray"
        dialog.informativeText = text
        dialog.runModal()
    }

    @objc private func toggle() {
        guard let state else { return }
        perform(state.enabled ? "off" : "on", message: state.enabled ? "Выключение…" : "Подключение…")
    }

    @objc private func recover() { perform("on", message: "Восстановление…") }
    @objc private func check() { perform("check", message: "Проверка серверов…") }
    @objc private func quit() { NSApp.terminate(nil) }

    @objc private func selectServer(_ sender: NSMenuItem) {
        guard let state, sender.tag != state.selected else { return }
        perform("select:\(sender.tag)", message: "Проверка нового сервера…")
    }

    @objc private func update() {
        guard let source = NSPasteboard.general.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines),
              source.hasPrefix("https://"), source.utf8.count <= 8192 else {
            alert("Скопируйте HTTPS-ссылку подписки и повторите обновление.")
            return
        }
        perform("import", message: "Обновление подписки…", input: source)
    }
}

let app = NSApplication.shared
let controller = MenuController()
app.setActivationPolicy(.accessory)
app.delegate = controller
app.run()
