import CoreImage.CIFilterBuiltins
import EstopCore
import SwiftUI

/// Everything that a person does before a run. It is a screen and not a sheet, and
/// it has its own keys for the address, because a sheet or the keyboard of iOS
/// would lie over Stop.
struct SetupView: View {
    private enum Field { case address, port }

    let controller: EstopController
    let close: () -> Void
    @State private var address: String
    @State private var port: String
    @State private var field: Field?
    @State private var isInDebug = false

    init(controller: EstopController, close: @escaping () -> Void) {
        self.controller = controller
        self.close = close
        let settings = controller.settings
        _address = State(initialValue: settings.address)
        _port = State(initialValue: settings.port == 0 ? "" : "\(settings.port)")
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text(isInDebug ? "DEBUG" : "SETUP").font(.title.weight(.black))
                Spacer()
                Button(isInDebug ? "BACK" : "DONE") {
                    if isInDebug { isInDebug = false } else { close() }
                }
                .buttonStyle(BlockButtonStyle())
                .frame(width: 130)
                .accessibilityIdentifier("done")
            }
            .padding(12)
            .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    if isInDebug {
                        DebugView(controller: controller)
                    } else {
                        bevo
                        display
                        Checklist(controller: controller)
                        PhoneKey(signer: controller.signer)
                        Logs(controller: controller)
                        build
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 24)
            }
            if let field, !isInDebug {
                Keypad(hasDot: field == .address, type: type)
            }
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility3)
    }

    // MARK: - BEVO

    private var bevo: some View {
        Panel("BEVO") {
            entry("ADDRESS", address, .address)
            entry("PORT", port, .port)
            if isChanged {
                Button("USE THIS ADDRESS") {
                    var settings = controller.settings
                    (settings.address, settings.port) = (address, UInt16(port) ?? 0)
                    controller.save(settings)
                    field = nil
                }
                .buttonStyle(BlockButtonStyle())
                .accessibilityIdentifier("save")
            }
            Text("Use the Tailscale address of BEVO. Names do not work.").foregroundStyle(Theme.dim)
        }
    }

    private var isChanged: Bool {
        address != controller.settings.address || UInt16(port) ?? 0 != controller.settings.port
    }

    private func entry(_ name: String, _ text: String, _ target: Field) -> some View {
        Button { field = target } label: {
            VStack(alignment: .leading, spacing: 0) {
                Text(name).font(.footnote.weight(.semibold)).foregroundStyle(Theme.dim)
                Text(text.isEmpty ? "TAP TO ENTER" : text)
                    .font(.title2.weight(.bold).monospacedDigit())
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                    .foregroundStyle(text.isEmpty ? Theme.dim : Theme.ink)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(.rect)
            .overlay(RoundedRectangle(cornerRadius: 10)
                .strokeBorder(field == target ? Theme.orange : Theme.line,
                              lineWidth: field == target ? 4 : 2))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(name)
        .accessibilityValue(text)
        .accessibilityIdentifier(name)
    }

    private func type(_ key: String) {
        func edit(_ text: inout String, limit: Int) {
            text = key == Keypad.delete ? String(text.dropLast()) : String((text + key).prefix(limit))
        }
        if field == .address { edit(&address, limit: 15) } else { edit(&port, limit: 5) }
    }

    // MARK: - The app

    private var display: some View {
        Panel("SCREEN") {
            Button(controller.isLight ? "CHANGE TO BLACK" : "CHANGE TO WHITE, FOR DIRECT SUN") {
                var settings = controller.settings
                settings.isLight.toggle()
                controller.save(settings)
            }
            .buttonStyle(BlockButtonStyle())
            .accessibilityIdentifier("light")
        }
    }

    private var build: some View {
        Panel("THIS BUILD") {
            Row(name: "Version", value: BuildInfo.version)
            if let expiry = BuildInfo.expiry {
                Row(name: expiry.isExact ? "Stops working on" : "Stops working on or after",
                    value: expiry.date.formatted(date: .abbreviated, time: .omitted))
            }
            Text("For tests and demos of Orion only. This is not the competition stop system.")
                .fontWeight(.bold)
            Button("DEBUG") { (isInDebug, field) = (true, nil) }
                .buttonStyle(BlockButtonStyle())
                .accessibilityIdentifier("debug")
        }
    }
}

// MARK: - The parts of the screen

/// The key of this phone, for the person who edits the key list on BEVO.
private struct PhoneKey: View {
    let signer: any PacketSigner

    var body: some View {
        Panel("THIS PHONE") {
            Text("PHONE ID. COMPARE ALL 16 DIGITS").font(.footnote.weight(.semibold))
                .foregroundStyle(Theme.dim)
            Text(groups)
                .font(.title2.weight(.bold).monospaced())
                .minimumScaleFactor(0.5)
                .accessibilityLabel(signer.phoneID.idText.map(String.init).joined(separator: " "))
                .accessibilityIdentifier("phone_id")
            if let code = qrCode {
                Image(uiImage: code)
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
                    .frame(maxWidth: 260)
                    .padding(12)
                    .background(.white)
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel("QR code of the public key")
            }
            Text("PUBLIC KEY").font(.footnote.weight(.semibold)).foregroundStyle(Theme.dim)
            Text(lines)
                .font(.body.monospaced())
                .lineLimit(5)
                .minimumScaleFactor(0.4)
                .accessibilityLabel(signer.publicKey.hex)
                .accessibilityIdentifier("public_key")
            ShareLink(item: signer.publicKey.hex) { Text("SEND THE PUBLIC KEY") }
                .buttonStyle(BlockButtonStyle())
            Text("Key: \(PhoneSigner.keyPlace)").foregroundStyle(Theme.dim)
        }
    }

    /// Two lines of two groups. A person compares them one group at a time.
    private var groups: String {
        let id = Array(signer.phoneID.idText)
        let four = stride(from: 0, to: 16, by: 4).map { String(id[$0..<$0 + 4]) }
        return "\(four[0]) \(four[1])\n\(four[2]) \(four[3])"
    }

    /// Five lines of 26 digits. If iOS breaks the lines, it adds hyphens that are not
    /// in the key.
    private var lines: String {
        let key = Array(signer.publicKey.hex)
        return stride(from: 0, to: key.count, by: 26)
            .map { String(key[$0..<min($0 + 26, key.count)]) }.joined(separator: "\n")
    }

    private var qrCode: UIImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(signer.publicKey.hex.utf8)
        guard let image = filter.outputImage,
              let drawn = CIContext().createCGImage(image, from: image.extent) else { return nil }
        return UIImage(cgImage: drawn)
    }
}

/// What to check before each run. The app reads most of it itself.
private struct Checklist: View {
    let controller: EstopController

    var body: some View {
        let phone = controller.conditions
        Panel("BEFORE EACH RUN") {
            Check(isOK: nil, good: "Press Stop and look for STOP CONFIRMED", bad: "",
                  help: "Do this on each phone.")
            Check(isOK: nil, good: "Turn on a Focus that blocks calls", bad: "",
                  help: "The app cannot see this.")
            Check(isOK: controller.screen.stopReady, good: "BEVO answers", bad: "BEVO does not answer",
                  help: "Check the address, Tailscale and the key list on BEVO.")
            Check(isOK: phone.hasTailscale, good: "Tailscale is on", bad: "Tailscale is off",
                  help: "Open the Tailscale app and connect.")
            Check(isOK: phone.isGuidedAccess, good: "Guided Access is on",
                  bad: "Guided Access is off",
                  help: "Press the side button three times. It keeps this app in front.")
            Check(isOK: !phone.batteryIsLow, good: "Battery \(phone.batteryText)",
                  bad: "Battery \(phone.batteryText)", help: "Charge the phone above 30%.")
            Check(isOK: !phone.isLowPower, good: "Low Power Mode is off", bad: "Low Power Mode is on",
                  help: "Open Settings, then Battery.")
            Check(isOK: !phone.isHot, good: "Temperature: \(phone.heatText)",
                  bad: "Temperature: \(phone.heatText)",
                  help: "Cool the phone in the shade. iOS can close the app when it is too hot.")
            Check(isOK: !phone.isOnCall, good: "No phone call", bad: "On a phone call",
                  help: "End the call. A call ends the control of the car.")
            Text("The app sets full brightness while it has control.").foregroundStyle(Theme.dim)
        }
    }
}

private struct Check: View {
    /// Nil if the app cannot know it.
    let isOK: Bool?
    let good: String
    let bad: String
    let help: String

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: symbol).font(.title3.weight(.black)).accessibilityLabel(label)
            VStack(alignment: .leading, spacing: 0) {
                Text(isOK == false ? bad : good).font(.body.weight(isOK == true ? .semibold : .heavy))
                if isOK != true { Text(help).foregroundStyle(Theme.dim) }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var symbol: String {
        isOK.map { $0 ? "checkmark" : "exclamationmark.triangle.fill" } ?? "hand.point.right.fill"
    }
    private var label: String { isOK.map { $0 ? "OK" : "Not OK" } ?? "Do this yourself" }
}

/// The phone's half of the #200 log.
private struct Logs: View {
    let controller: EstopController
    @State private var files: [URL] = []

    var body: some View {
        Panel("LOGS") {
            if let newest = files.first {
                ShareLink(item: newest) { Text("SHARE THE NEWEST LOG") }
                    .buttonStyle(BlockButtonStyle())
                    .accessibilityIdentifier("share")
                ShareLink(items: files) { Text("SHARE ALL LOGS (\(files.count))") }
                    .buttonStyle(BlockButtonStyle())
            } else {
                Text("No logs")
            }
        }
        .task {
            controller.flushLog()
            files = LogFile.files(in: LogFile.folder)
        }
    }
}

// MARK: - Small views

/// A heading and what belongs to it.
struct Panel<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.title2.weight(.black)).accessibilityAddTraits(.isHeader)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct Row: View {
    let name: String
    let value: String

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline) { parts }
            VStack(alignment: .leading, spacing: 0) { parts }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var parts: some View {
        Text(name).foregroundStyle(Theme.dim)
        Spacer(minLength: 0)
        Text(value).fontWeight(.bold)
    }
}

/// Digits in the place of the iOS keyboard, which would cover Stop.
private struct Keypad: View {
    static let delete = "delete"
    let hasDot: Bool
    let type: (String) -> Void

    var body: some View {
        Grid(horizontalSpacing: 6, verticalSpacing: 6) {
            GridRow { key("1"); key("2"); key("3"); key(Self.delete) }
            GridRow { key("4"); key("5"); key("6"); key("0") }
            GridRow { key("7"); key("8"); key("9"); key(".").opacity(hasDot ? 1 : 0).disabled(!hasDot) }
        }
        .padding(6)
        .background(Theme.line)
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
    }

    private func key(_ name: String) -> some View {
        Button { type(name) } label: {
            ZStack {
                if name == Self.delete { Image(systemName: "delete.left.fill") } else { Text(name) }
            }
            .font(.title.weight(.bold))
            .frame(maxWidth: .infinity, minHeight: 50)
            .background(Theme.paper, in: .rect(cornerRadius: 8))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(name)
        .accessibilityIdentifier("key \(name)")
    }
}
