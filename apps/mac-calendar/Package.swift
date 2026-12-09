// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "MediaIntelCalendar", platforms: [.macOS(.v13)], products: [
    .executable(name: "MediaIntelCalendar", targets: ["MediaIntelCalendar"])
], targets: [.executableTarget(name: "MediaIntelCalendar")])
