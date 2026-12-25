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
        GeometryReader { proxy in
            let top = proxy.safeAreaInsets.top
            let k = Theme.scale(CGSize(width: proxy.size.width,
                                       height: proxy.size.height + top + proxy.safeAreaInsets.bottom))
            VStack(spacing: 0) {
                header(k)
                    .padding(.top, Theme.headerTop * k - top)
                    .padding(.bottom, 10 * k)
                    .background(Theme.blueShade)
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if isInDebug {
                            DebugView(controller: controller)
                        } else {
                            bevo
                            Checklist(controller: controller)
                            PhoneKey(signer: controller.signer)
                            Logs(controller: controller)
                            build
                        }
                    }
                    .font(Face.text.scaled(19))
                    .padding(16)
                    .dynamicTypeSize(...DynamicTypeSize.accessibility3)
                }
                .id(isInDebug)  // Debug begins at its top.
                if let field, !isInDebug {
                    Keypad(hasDot: field == .address, type: type)
                }
            }
            .environment(\.scale, k)
        }
        .background(Theme.mist)
    }

    /// At the same height as the buttons of the main screen.
    private func header(_ k: CGFloat) -> some View {
        HStack {
            Text(title: isInDebug ? "Debug" : "Setup", 34 * k, -0.04)
                .foregroundStyle(.white)
                .accessibilityAddTraits(.isHeader)
            Spacer()
            Button(isInDebug ? "Back" : "Done") {
                if isInDebug { isInDebug = false } else { close() }
            }
            .buttonStyle(PillStyle(paper: Theme.paper, ink: Theme.blue, height: Theme.headerHeight * k,
                                   font: Face.title.fixed(19 * k)))
            .fixedSize()
            .accessibilityIdentifier("done")
        }
        .padding(.horizontal, Theme.margin * k)
    }

    // MARK: - BEVO

    private var bevo: some View {
        Panel("BEVO") {
            entry("Address", address, .address).accessibilityIdentifier("address")
            entry("Port", port, .port).accessibilityIdentifier("port")
            if isChanged {
                Button("Use this address") {
                    controller.save(Settings(address: address, port: UInt16(port) ?? 0))
                    field = nil
                }
                .buttonStyle(PillStyle())
                .accessibilityIdentifier("save")
            }
            Hint("BEVO is the computer on Orion that stops the car. Use its Tailscale address. Names do not work.")
        }
    }

    private var isChanged: Bool {
        address != controller.settings.address || UInt16(port) ?? 0 != controller.settings.port
    }

    private func entry(_ name: String, _ text: String, _ target: Field) -> some View {
        Button { field = target } label: {
            VStack(alignment: .leading, spacing: 2) {
                Hint(name)
                Text(text.isEmpty ? "Tap to enter" : text)
                    .font(Face.title.scaled(22, .title2))
                    .tracking(-0.6)
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                    .foregroundStyle(text.isEmpty ? Theme.soft : Theme.ink)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 11)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(field == target ? Theme.paper : Theme.mist, in: .rect(cornerRadius: 14))
            .overlay {
                if field == target {
                    RoundedRectangle(cornerRadius: 14).strokeBorder(Theme.blue, lineWidth: 2.5)
                }
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(name)
        .accessibilityValue(text)
    }

    private func type(_ key: String) {
        func edit(_ text: inout String, limit: Int) {
            text = key == Keypad.delete ? String(text.dropLast()) : String((text + key).prefix(limit))
        }
        if field == .address { edit(&address, limit: 15) } else { edit(&port, limit: 5) }
    }

    // MARK: - The app

    private var build: some View {
        Panel("This build") {
            Row(name: "Version", value: BuildInfo.version)
            if let expiry = BuildInfo.expiry {
                Row(name: expiry.isExact ? "Ends on" : "Ends on or after",
                    value: expiry.date.formatted(date: .abbreviated, time: .omitted))
            }
            Hint("For tests and demos of Orion only. This is not the competition stop system.")
            Button("Debug") { (isInDebug, field) = (true, nil) }
                .buttonStyle(PillStyle.quiet)
                .accessibilityIdentifier("debug")
        }
    }
}

// MARK: - The parts of the screen

/// The key of this phone, for the person who edits the key list on BEVO.
private struct PhoneKey: View {
    let signer: any PacketSigner

    var body: some View {
        Panel("This phone") {
            Hint("Phone ID. Compare all 16 characters with the ID that BEVO shows for this phone.")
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
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel("QR code of the public key")
            }
            Hint("Public key")
            Text(lines)
                .font(.body.monospaced())
                .lineLimit(5)
                .minimumScaleFactor(0.4)
                .accessibilityLabel(signer.publicKey.hex)
                .accessibilityIdentifier("public_key")
            ShareButton(title: "Send the public key", items: [signer.publicKey.hex])
                .buttonStyle(PillStyle())
            Hint("Key: \(PhoneSigner.keyPlace)")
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
        Panel("Before each run") {
            Text("Do these yourself:")
            Check(isOK: nil, good: "Press STOP and look for “Stop received”", bad: "",
                  help: "Do this on each phone.")
            Check(isOK: nil, good: "Turn on a Focus that blocks calls", bad: "",
                  help: "The app cannot see this.")
            Text("The app checks these:").padding(.top, 6)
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
            Hint("The app sets full brightness while it has control.")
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
        HStack(alignment: .firstTextBaseline, spacing: 11) {
            Image(systemName: symbol)
                .font(.title3.weight(.semibold))
                .foregroundStyle(isOK.map { $0 ? Theme.blue : Theme.warning } ?? Theme.ink)
                .accessibilityLabel(label)
            VStack(alignment: .leading, spacing: 0) {
                Text(isOK == false ? bad : good).font(Face.strong.scaled(19))
                if isOK != true { Hint(help) }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var symbol: String {
        isOK.map { $0 ? "checkmark.circle.fill" : "exclamationmark.triangle.fill" }
            ?? "hand.point.right.fill"
    }
    private var label: String { isOK.map { $0 ? "OK" : "Not OK" } ?? "Do this yourself" }
}

/// The phone's half of the #200 log.
private struct Logs: View {
    let controller: EstopController
    @State private var files: [URL] = []

    var body: some View {
        Panel("Logs") {
            if let newest = files.first {
                ShareButton(title: "Share the newest log", items: [newest])
                    .buttonStyle(PillStyle())
                    .accessibilityIdentifier("share")
                ShareButton(title: "Share all logs (\(files.count))", items: files)
                    .buttonStyle(PillStyle.quiet)
            } else {
                Hint("No logs")
            }
        }
        .task {
            controller.flushLog()
            files = LogFile.files(in: LogFile.folder)
        }
    }
}

/// Opens the share sheet of iOS at full height. `ShareLink` opens it at half height, and
/// there STOP hides AirDrop, all the other ways to send and the button to close it.
private struct ShareButton: View {
    let title: String
    let items: [Any]
    @State private var presses = 0
    @Environment(\.scale) private var k

    var body: some View {
        Button(title) { presses += 1 }
            .background { SharePresenter(items: items, presses: presses, stopHeight: Theme.stopHeight * k) }
    }
}

/// An empty view that presents the sheet at each press.
private struct SharePresenter: UIViewControllerRepresentable {
    final class Coordinator {
        var presses = 0
        weak var sheet: UIViewController?
    }

    let items: [Any]
    let presses: Int
    let stopHeight: CGFloat

    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeUIViewController(context: Context) -> UIViewController { UIViewController() }

    func updateUIViewController(_ empty: UIViewController, context: Context) {
        guard context.coordinator.presses != presses else { return }
        context.coordinator.presses = presses
        let sheet = ShareSheet(items: items, stopHeight: stopHeight)
        context.coordinator.sheet = sheet
        empty.present(sheet, animated: true)
    }

    /// Setup closes after a Stop, and the sheet must not stay over the answer.
    static func dismantleUIViewController(_ empty: UIViewController, coordinator: Coordinator) {
        coordinator.sheet?.presentingViewController?.dismiss(animated: false)
    }
}

/// iOS does not let an app set the height of its share sheet. So the sheet is inside this
/// one, and all of it is above STOP.
private final class ShareSheet: UIViewController {
    private let content: UIActivityViewController
    private let stopHeight: CGFloat

    init(items: [Any], stopHeight: CGFloat) {
        content = UIActivityViewController(activityItems: items, applicationActivities: nil)
        self.stopHeight = stopHeight
        super.init(nibName: nil, bundle: nil)
        sheetPresentationController?.detents = [.large()]
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .secondarySystemBackground
        addChild(content)
        view.addSubview(content.view)
        content.didMove(toParent: self)
        content.completionWithItemsHandler = { [weak self] _, _, _, _ in
            self?.presentingViewController?.dismiss(animated: true)
        }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        content.view.frame = CGRect(x: 0, y: 0, width: view.bounds.width,
                                    height: view.bounds.height - stopHeight)
    }
}

// MARK: - Small views

/// A white card with a heading and what belongs to it.
struct Panel<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title)
                .font(Face.title.scaled(23, .title2))
                .tracking(-0.8)
                .accessibilityAddTraits(.isHeader)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(18)
        .background(Theme.paper, in: .rect(cornerRadius: 22))
    }
}

/// Text that helps, below or above what matters more.
struct Hint: View {
    let text: String

    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(Face.text.scaled(18))
            .foregroundStyle(Theme.soft)
            .fixedSize(horizontal: false, vertical: true)
    }
}

struct Row: View {
    let name: String
    let value: String

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline, spacing: 0) {
                Text(name)
                Spacer(minLength: 20)
                number
            }
            VStack(alignment: .leading, spacing: 0) {
                Text(name)
                number
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var number: some View { Text(value).font(Face.strong.scaled(19)) }
}

/// A button as wide as its place, for a finger in a glove.
struct PillStyle: ButtonStyle {
    static let quiet = PillStyle(paper: Theme.paleBlue, ink: Theme.deepBlue)

    var paper = Theme.blue
    var ink = Color.white
    var height: CGFloat = 54
    var font = Face.title.scaled(19)
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(font)
            .tracking(-0.5)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 24)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: height)
            .foregroundStyle(ink)
            .background(paper, in: .rect(cornerRadius: height / 2, style: .circular))
            .opacity(configuration.isPressed ? 0.7 : isEnabled ? 1 : 0.4)
            .contentShape(.rect)
    }
}

/// Digits in the place of the iOS keyboard, which would cover Stop.
private struct Keypad: View {
    static let delete = "delete"
    let hasDot: Bool
    let type: (String) -> Void

    var body: some View {
        Grid(horizontalSpacing: 7, verticalSpacing: 7) {
            GridRow { key("1"); key("2"); key("3"); key(Self.delete) }
            GridRow { key("4"); key("5"); key("6"); key("0") }
            GridRow { key("7"); key("8"); key("9"); key(".").opacity(hasDot ? 1 : 0).disabled(!hasDot) }
        }
        .padding(.vertical, 8)
        .padding(.horizontal, 16)
        .background(Theme.keys)
    }

    private func key(_ name: String) -> some View {
        Button { type(name) } label: {
            ZStack {
                if name == Self.delete { Image(systemName: "delete.left.fill") } else { Text(name) }
            }
            .font(Face.title.fixed(25))
            .frame(maxWidth: .infinity)
            .frame(height: 52)
            .background(Theme.paper, in: .rect(cornerRadius: 12))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(name)
        .accessibilityIdentifier("key \(name)")
    }
}
