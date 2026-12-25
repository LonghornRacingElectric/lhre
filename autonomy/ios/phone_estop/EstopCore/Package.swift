// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "EstopCore",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "EstopCore", targets: ["EstopCore"]),
        // For the tests only. The app must not link it.
        .library(name: "EstopTesting", targets: ["EstopTesting"]),
    ],
    targets: [
        .target(name: "EstopCore"),
        .target(name: "EstopTesting", dependencies: ["EstopCore"]),
        .testTarget(name: "EstopCoreTests", dependencies: ["EstopCore", "EstopTesting"]),
    ]
)
