import AppKit
import EventKit
import Security
import CryptoKit

struct RemoteEvent: Codable {
    let id: String
    let title: String
    let start: String
    let end: String
    let allDay: Bool
    let address: String
    let sourceUrl: String
    let cancelled: Bool
    let revision: String
}
struct Snapshot: Codable { let entries: [RemoteEvent] }
struct PairResponse: Codable { let token: String }
struct SyncResult: Codable { let id: String; let revision: String; let status: String; let externalId: String; var overlap: Bool? = nil }
struct LocalMapping: Codable {
    var identifier: String
    var appliedHash: String
    var suppressed: Bool
    var revision: String
    var detached: Bool? = nil
}

@MainActor
final class Companion: NSObject, NSApplicationDelegate {
    let store = EKEventStore()
    var statusItem: NSStatusItem!
    var timer: Timer?
    var syncing = false
    var targetID = UserDefaults.standard.string(forKey: "targetCalendar")
    var selectedBusy: Set<String> = Set(UserDefaults.standard.stringArray(forKey: "busyCalendars") ?? [])
    var mappings: [String: LocalMapping] = [:]
    var pendingConflicts: [String: String] = [:]
    let statusLine = NSMenuItem(title: "Не подключён", action: nil, keyEquivalent: "")
    let cacheURL: URL = {
        let root = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("MediaIntelCalendar", isDirectory: true)
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return root.appendingPathComponent("mappings.json")
    }()

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let data = try? Data(contentsOf: cacheURL), let saved = try? JSONDecoder().decode([String: LocalMapping].self, from: data) { mappings = saved }
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "MI"
        let menu = NSMenu()
        menu.addItem(statusLine)
        menu.addItem(.separator())
        for (title, action) in [("Подключить сервис…", #selector(connect)), ("Выбрать календарь и занятость…", #selector(selectCalendars)), ("Синхронизировать", #selector(syncNow)), ("Разобрать конфликты…", #selector(resolveConflicts)), ("Открыть сервис", #selector(openService)), ("Отключить", #selector(disconnect)), ("Завершить", #selector(quit))] {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
            item.target = self; menu.addItem(item)
        }
        statusItem.menu = menu
        timer = Timer.scheduledTimer(timeInterval: 60, target: self, selector: #selector(syncNow), userInfo: nil, repeats: true)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(syncNow), name: NSWorkspace.didWakeNotification, object: nil)
        if token() != nil { statusLine.title = "Подключён · ожидает синхронизации" }
    }

    func token() -> String? {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "MediaIntelCalendar", kSecAttrAccount as String: "device", kSecReturnData as String: true]
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func saveToken(_ token: String?) throws {
        let key: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "MediaIntelCalendar", kSecAttrAccount as String: "device"]
        SecItemDelete(key as CFDictionary)
        if let token {
            var item = key; item[kSecValueData as String] = Data(token.utf8)
            item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw Failure.message("Не удалось сохранить подключение в Keychain") }
        }
    }

    enum Failure: Error { case message(String) }
    func show(_ title: String, _ detail: String) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert(); alert.messageText = title; alert.informativeText = detail; alert.runModal()
    }
    func saveMappings() throws {
        let data = try JSONEncoder().encode(mappings)
        try data.write(to: cacheURL, options: [.atomic])
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: cacheURL.path)
    }
    func validOrigin(_ value: String) -> URL? {
        guard let url = URL(string: value), let host = url.host, url.user == nil, url.password == nil, url.query == nil, url.fragment == nil, url.path.isEmpty || url.path == "/" else { return nil }
        guard url.scheme == "https" || (url.scheme == "http" && ["127.0.0.1", "localhost"].contains(host)) else { return nil }
        return url
    }
    func request(_ path: String, body: Data? = nil, authorization: String? = nil) async throws -> Data {
        guard let value = UserDefaults.standard.string(forKey: "server"), let root = validOrigin(value) else { throw Failure.message("Укажите HTTPS-адрес сервиса") }
        var request = URLRequest(url: root.appendingPathComponent("api/" + path), timeoutInterval: 20)
        request.httpMethod = body == nil ? "GET" : "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let access = authorization ?? token() { request.setValue("Bearer " + access, forHTTPHeaderField: "Authorization") }
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw Failure.message("Сервер не ответил") }
        if http.statusCode == 401 { throw Failure.message("Устройство отключено. Получите новый код подключения в сервисе.") }
        guard (200..<300).contains(http.statusCode) else { throw Failure.message("Сервис вернул ошибку \(http.statusCode)") }
        return data
    }

    @objc func connect() {
        let alert = NSAlert(); alert.messageText = "Подключение Media Intel"
        alert.informativeText = "Введите адрес сервиса и одноразовый код из настроек. Секрет подключения будет сохранён в Keychain."
        alert.addButton(withTitle: "Подключить"); alert.addButton(withTitle: "Отмена")
        let fields = NSStackView(); fields.orientation = .vertical; fields.spacing = 10
        let server = NSTextField(string: UserDefaults.standard.string(forKey: "server") ?? "https://")
        server.placeholderString = "https://адрес-сервиса"
        let code = NSSecureTextField(); code.placeholderString = "Код подключения"
        fields.addArrangedSubview(server); fields.addArrangedSubview(code); fields.frame = NSRect(x: 0, y: 0, width: 360, height: 65)
        alert.accessoryView = fields
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn, validOrigin(server.stringValue) != nil else { return }
        let previous = UserDefaults.standard.string(forKey: "server")
        UserDefaults.standard.set(server.stringValue.trimmingCharacters(in: CharacterSet(charactersIn: "/")), forKey: "server")
        Task {
            do {
                let body = try JSONSerialization.data(withJSONObject: ["token": code.stringValue, "name": Host.current().localizedName ?? "Mac"])
                let data = try await request("device/pair", body: body)
                let paired = try JSONDecoder().decode(PairResponse.self, from: data)
                try saveToken(paired.token)
                // A new connection must explicitly choose its target before writing.
                targetID = nil; UserDefaults.standard.removeObject(forKey: "targetCalendar")
                mappings = [:]; try saveMappings()
                statusLine.title = "Подключён · выберите календарь"
                selectCalendars()
            } catch {
                if let previous { UserDefaults.standard.set(previous, forKey: "server") }
                show("Подключение не выполнено", "Проверьте адрес, срок кода и доступность сервера.")
            }
        }
    }

    func access() async throws {
        let granted: Bool
        if #available(macOS 14.0, *) {
            granted = try await store.requestFullAccessToEvents()
        } else {
            granted = try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Bool, Error>) in
                store.requestAccess(to: .event) { value, error in
                    if let error { continuation.resume(throwing: error) } else { continuation.resume(returning: value) }
                }
            }
        }
        if !granted { throw Failure.message("Разрешите доступ к календарям в настройках конфиденциальности macOS") }
    }

    @objc func selectCalendars() {
        Task {
            do {
                try await access()
                let calendars = store.calendars(for: .event)
                let writable = calendars.filter { $0.allowsContentModifications }
                guard !writable.isEmpty else { throw Failure.message("Нет календаря с правом записи. Создайте отдельный календарь Media Intel в приложении Календарь.") }
                let alert = NSAlert(); alert.messageText = "Календари Media Intel"
                alert.informativeText = "Выберите отдельный календарь только для событий сервиса. Ниже отметьте календари для локальной проверки занятости: их названия встреч не отправляются на сервер."
                alert.addButton(withTitle: "Сохранить"); alert.addButton(withTitle: "Отмена")
                let stack = NSStackView(); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 6
                let target = NSPopUpButton(); target.addItem(withTitle: "Создать отдельный календарь Media Intel")
                target.addItems(withTitles: writable.map { "\($0.title) · \($0.source.title)" })
                if let index = writable.firstIndex(where: { $0.calendarIdentifier == targetID }) { target.selectItem(at: index + 1) }
                stack.addArrangedSubview(target)
                var checks: [(NSButton, String)] = []
                for calendar in calendars {
                    let check = NSButton(checkboxWithTitle: calendar.title, target: nil, action: nil)
                    check.state = selectedBusy.contains(calendar.calendarIdentifier) ? .on : .off
                    checks.append((check, calendar.calendarIdentifier)); stack.addArrangedSubview(check)
                }
                stack.frame = NSRect(x: 0, y: 0, width: 420, height: min(500, 60 + calendars.count * 24))
                alert.accessoryView = stack; NSApp.activate(ignoringOtherApps: true)
                guard alert.runModal() == .alertFirstButtonReturn else { return }
                let chosen: String
                if target.indexOfSelectedItem == 0 {
                    let calendar = EKCalendar(for: .event, eventStore: store)
                    calendar.title = "Media Intel"
                    calendar.source = store.defaultCalendarForNewEvents?.source ?? writable[0].source
                    try store.saveCalendar(calendar, commit: true)
                    chosen = calendar.calendarIdentifier
                } else {
                    chosen = writable[target.indexOfSelectedItem - 1].calendarIdentifier
                }
                if let previous = targetID, chosen != previous, !mappings.isEmpty {
                    show("Сначала отключите прежний календарь", "Смена цели с существующими событиями требует сверки. Удалите или сохраните прежние записи вручную, затем переподключите помощник.")
                    return
                }
                targetID = chosen
                selectedBusy = Set(checks.filter { $0.0.state == .on }.map { $0.1 }).subtracting([chosen])
                UserDefaults.standard.set(chosen, forKey: "targetCalendar")
                UserDefaults.standard.set(Array(selectedBusy), forKey: "busyCalendars")
                await sync()
            } catch { show("Календарь не подключён", "Проверьте разрешения и наличие календаря с правом записи.") }
        }
    }

    func date(_ value: String) -> Date? {
        let formatter = ISO8601DateFormatter(); formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: value) ?? ISO8601DateFormatter().date(from: value)
    }
    func calendarDate(_ value: String, allDay: Bool) -> Date? {
        if !allDay { return date(value) }
        let parts = value.prefix(10).split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return Calendar.current.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    }
    func fingerprint(_ event: EKEvent) -> String {
        let text = "\(event.title ?? "")|\(event.startDate.timeIntervalSince1970)|\(event.endDate.timeIntervalSince1970)|\(event.location ?? "")|\(event.isAllDay)|\(event.calendar.calendarIdentifier)|\(event.url?.absoluteString ?? "")"
        return SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    func overlaps(_ start: Date, _ end: Date) -> Bool {
        let calendars = store.calendars(for: .event).filter { selectedBusy.contains($0.calendarIdentifier) }
        if calendars.isEmpty { return false }
        let predicate = store.predicateForEvents(withStart: start, end: end, calendars: calendars)
        return store.events(matching: predicate).contains { $0.availability != .free && $0.status != .canceled && $0.startDate < end && $0.endDate > start }
    }
    func marker(_ id: String) -> String { "[MediaIntel:" + id + "]" }

    @objc func syncNow() { Task { await sync() } }
    func sync() async {
        guard !syncing, token() != nil else { return }
        guard let targetID else { statusLine.title = "Выберите целевой календарь"; return }
        syncing = true; defer { syncing = false }
        do {
            try await access()
            guard let target = store.calendar(withIdentifier: targetID), target.allowsContentModifications else { throw Failure.message("Целевой календарь удалён или недоступен для записи") }
            let data = try await request("device/snapshot")
            let snapshot = try JSONDecoder().decode(Snapshot.self, from: data)
            var results: [SyncResult] = []; var conflicts = 0
            for remote in snapshot.entries {
                guard let start = calendarDate(remote.start, allDay: remote.allDay), let end = calendarDate(remote.end, allDay: remote.allDay), end > start else { continue }
                var mapped = mappings[remote.id]
                var local: EKEvent? = mapped.flatMap { store.event(withIdentifier: $0.identifier) }
                if local == nil {
                    let predicate = store.predicateForEvents(withStart: start.addingTimeInterval(-370 * 86400), end: end.addingTimeInterval(370 * 86400), calendars: [target])
                    let candidates = store.events(matching: predicate).filter { ($0.notes ?? "").contains(marker(remote.id)) }
                    if candidates.count > 1 { conflicts += 1; results.append(SyncResult(id: remote.id, revision: remote.revision, status: "conflict", externalId: "")); continue }
                    local = candidates.first
                }
                if let saved = mapped, local == nil, !saved.suppressed {
                    mapped?.suppressed = true; mappings[remote.id] = mapped
                }
                if mapped?.detached == true { results.append(SyncResult(id: remote.id, revision: remote.revision, status: "conflict", externalId: "")); continue }
                if mapped?.suppressed == true && !remote.cancelled { pendingConflicts[remote.id] = remote.title; conflicts += 1; results.append(SyncResult(id: remote.id, revision: remote.revision, status: "conflict", externalId: "")); continue }
                if let local, (local.hasRecurrenceRules || !(local.notes ?? "").contains(marker(remote.id)) || (mapped != nil && fingerprint(local) != mapped!.appliedHash)) {
                    pendingConflicts[remote.id] = remote.title
                    conflicts += 1; results.append(SyncResult(id: remote.id, revision: remote.revision, status: "conflict", externalId: local.eventIdentifier ?? "")); continue
                }
                if let local, let mapped, mapped.revision == remote.revision && !remote.cancelled {
                    let overlap = overlaps(start, end)
                    if overlap { conflicts += 1 }
                    var ack = SyncResult(id: remote.id, revision: remote.revision, status: "applied", externalId: local.eventIdentifier ?? "")
                    ack.overlap = overlap; results.append(ack)
                    continue
                }
                pendingConflicts.removeValue(forKey: remote.id)
                // Validate the active device immediately before any write.
                let latestData = try await request("device/snapshot")
                let latest = try JSONDecoder().decode(Snapshot.self, from: latestData)
                guard latest.entries.contains(where: { $0.id == remote.id && $0.revision == remote.revision }) else { continue }
                if remote.cancelled {
                    if let local { try store.remove(local, span: .thisEvent, commit: true) }
                    mappings[remote.id] = LocalMapping(identifier: "", appliedHash: "", suppressed: true, revision: remote.revision)
                    try saveMappings()
                    results.append(SyncResult(id: remote.id, revision: remote.revision, status: "removed", externalId: "")); continue
                }
                let event = local ?? EKEvent(eventStore: store)
                event.calendar = target; event.title = remote.title; event.startDate = start; event.endDate = end
                event.isAllDay = remote.allDay; event.location = remote.address; event.timeZone = remote.allDay ? nil : TimeZone(identifier: "Europe/Moscow")
                if local == nil { event.notes = marker(remote.id) + "\nПервоисточник: " + remote.sourceUrl }
                event.url = URL(string: remote.sourceUrl)
                // Existing alarms are intentionally retained.
                try store.save(event, span: .thisEvent, commit: true)
                guard let key = event.eventIdentifier, let saved = store.event(withIdentifier: key) else { throw Failure.message("Не удалось подтвердить запись") }
                mappings[remote.id] = LocalMapping(identifier: key, appliedHash: fingerprint(saved), suppressed: false, revision: remote.revision)
                try saveMappings()
                let overlap = overlaps(start, end)
                if overlap { conflicts += 1 }
                var ack = SyncResult(id: remote.id, revision: remote.revision, status: "applied", externalId: key)
                ack.overlap = overlap; results.append(ack)
            }
            let body = try JSONEncoder().encode(["results": results])
            _ = try await request("device/ack", body: body)
            statusLine.title = conflicts > 0 ? "Проверено · конфликтов: \(conflicts)" : "Обновлено: " + DateFormatter.localizedString(from: Date(), dateStyle: .none, timeStyle: .short)
        } catch { statusLine.title = "Нет синхронизации · проверьте подключение и права" }
    }

    @objc func resolveConflicts() {
        guard !pendingConflicts.isEmpty else { show("Нет конфликтов изменений", "Пересечения с личными встречами проверяйте в календаре. Личные встречи сервис не переносит."); return }
        let values = pendingConflicts.sorted { $0.value < $1.value }
        let alert = NSAlert(); alert.messageText = "Локальные изменения календаря"
        alert.informativeText = "Можно принять официальные поля события или оставить локальную версию и отвязать её. Личные напоминания и заметки сохраняются. Повторяющуюся серию помощник не изменяет: сначала уберите повторение вручную."
        alert.addButton(withTitle: "Принять данные сервиса"); alert.addButton(withTitle: "Оставить локальную версию"); alert.addButton(withTitle: "Отмена")
        let choice = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 420, height: 28)); choice.addItems(withTitles: values.map { $0.value })
        alert.accessoryView = choice; NSApp.activate(ignoringOtherApps: true)
        let result = alert.runModal()
        guard result != .alertThirdButtonReturn else { return }
        let id = values[choice.indexOfSelectedItem].key
        if result == .alertSecondButtonReturn {
            var value = mappings[id] ?? LocalMapping(identifier: "", appliedHash: "", suppressed: true, revision: "")
            value.detached = true; mappings[id] = value
        } else if let value = mappings[id], let local = store.event(withIdentifier: value.identifier) {
            guard !local.hasRecurrenceRules else { show("Повторяющаяся запись", "Уберите повторение у записи сервиса вручную либо оставьте локальную версию."); return }
            if !(local.notes ?? "").contains(marker(id)) { local.notes = (local.notes ?? "") + "\n" + marker(id); try? store.save(local, span: .thisEvent, commit: true) }
            mappings[id] = LocalMapping(identifier: value.identifier, appliedHash: fingerprint(local), suppressed: false, revision: value.revision)
        } else { mappings.removeValue(forKey: id) }
        do { try saveMappings(); pendingConflicts.removeValue(forKey: id); syncNow() }
        catch { show("Не удалось сохранить выбор", "Повторите действие.") }
    }

    @objc func openService() {
        if let value = UserDefaults.standard.string(forKey: "server"), let url = validOrigin(value) { NSWorkspace.shared.open(url) }
    }
    @objc func disconnect() {
        do { try saveToken(nil); statusLine.title = "Отключён · календарные записи сохранены" }
        catch { show("Не удалось отключить", "Проверьте доступ к Keychain") }
    }
    @objc func quit() { NSApp.terminate(nil) }
}

@main
struct Launcher {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = Companion()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) { app.run() }
    }
}
