import EstopCore
import SwiftUI

struct RootView: View {
    let controller: EstopController
    @State private var isInSetup = false

    var body: some View {
        Group {
            if isInSetup {
                SetupView(controller: controller) { isInSetup = false }
            } else {
                MainView(controller: controller) { isInSetup = true }
            }
        }
        .foregroundStyle(Theme.ink)
        .background(Theme.paper)
        // After a Stop, the operator must see if BEVO confirms it.
        .onChange(of: controller.stopPresses) { isInSetup = false }
        .onChange(of: controller.canOpenSetup) { _, canOpen in if !canOpen { isInSetup = false } }
        .onChange(of: controller.screen.look) { _, look in if look == .stopping { isInSetup = false } }
    }
}

/// The screen for a run: the state of the car, then the one thing to do next.
/// Stop is not here. It has its own window (see `SceneDelegate`).
struct MainView: View {
    let controller: EstopController
    let openSetup: () -> Void

    var body: some View {
        GeometryReader { proxy in
            VStack(spacing: 8) {
                PhoneBar(conditions: controller.conditions,
                         openSetup: controller.canOpenSetup ? openSetup : nil)
                // Always the largest text that fits, at each text size of iOS. Nothing
                // here scrolls.
                ViewThatFits(in: .vertical) {
                    content().dynamicTypeSize(.accessibility2)
                    content().dynamicTypeSize(.xxxLarge)
                    content().dynamicTypeSize(.large)
                    content(hasLinkRow: false).dynamicTypeSize(.large)
                    content(hasLinkRow: false).dynamicTypeSize(.xSmall)
                }
                .frame(maxHeight: .infinity)
                ActionView(action: controller.screen.action, controller: controller)
            }
            .padding(.horizontal, 12)
            // About 6 mm on a small phone and 11 mm on a tall one. A finger that misses
            // Stop must not land on Go.
            .padding(.bottom, proxy.size.height < 550 ? 40 : 68)
        }
    }

    private func content(hasLinkRow: Bool = true) -> some View {
        let screen = controller.screen
        return VStack(spacing: 8) {
            StatePanel(screen: screen)
            ValueGrid(values: screen.values, hasLinkRow: hasLinkRow)
                .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
            Spacer(minLength: 0)
            if let message = screen.message { MessageView(message: message) }
        }
    }
}

/// What the phone reports about itself.
private struct PhoneBar: View {
    let conditions: Conditions
    let openSetup: (() -> Void)?

    var body: some View {
        ViewThatFits(in: .horizontal) {
            row(isTall: false).dynamicTypeSize(.xxLarge)
            row(isTall: false).dynamicTypeSize(.medium)
            row(isTall: true).dynamicTypeSize(.medium)
        }
        .frame(minHeight: 44)
    }

    private func row(isTall: Bool) -> some View {
        HStack(spacing: 6) {
            // Without this word, the numbers look like the battery and heat of the car.
            Text("PHONE").font(.subheadline.weight(.heavy)).foregroundStyle(Theme.dim).fixedSize()
            if isTall {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) { batteryAndHeat }
                    lowPower
                }
            } else {
                batteryAndHeat
                lowPower
            }
            Spacer(minLength: 0)
            if let openSetup {
                Button("SETUP", action: openSetup)
                    .font(.headline.weight(.heavy))
                    .fixedSize()
                    .foregroundStyle(.white)
                    .padding(.horizontal, 14)
                    .frame(minHeight: 44)
                    .background(Theme.blue, in: .rect(cornerRadius: 10))
                    .accessibilityIdentifier("setup")
            }
        }
    }

    @ViewBuilder private var batteryAndHeat: some View {
        Chip(text: conditions.batteryText, symbol: conditions.batterySymbol,
             isBad: conditions.batteryIsLow)
            .accessibilityLabel("Battery \(conditions.batteryText)")
        Chip(text: conditions.heatText, symbol: "thermometer.medium", isBad: conditions.isHot)
    }

    @ViewBuilder private var lowPower: some View {
        if conditions.isLowPower {
            Chip(text: "LOW POWER", symbol: "exclamationmark.triangle.fill", isBad: true)
        }
    }
}

private struct Chip: View {
    let text: String
    let symbol: String
    let isBad: Bool

    var body: some View {
        HStack(spacing: 4) {
            Image(systemName: symbol)
            Text(text)
        }
        .font(.subheadline.weight(.bold))
        .fixedSize()
        .padding(.horizontal, isBad ? 8 : 2)
        .padding(.vertical, 6)
        .foregroundStyle(isBad ? Theme.paper : Theme.ink)
        .background(isBad ? Theme.ink : .clear, in: .rect(cornerRadius: 8))
        .accessibilityElement(children: .combine)
    }
}

private struct StatePanel: View {
    let screen: Screen

    var body: some View {
        VStack(spacing: 6) {
            HStack(spacing: 12) {
                Image(systemName: symbol).accessibilityHidden(true)
                Text(screen.title)
                    .multilineTextAlignment(.leading)
                    .lineLimit(2)
                    .minimumScaleFactor(0.5)
                    .accessibilityIdentifier("state")
            }
            .font(.system(size: size, weight: .black))
            if let alert = screen.alert {
                Text(alert)
                    .font(.title3.weight(.black))
                    // One line. A break after STOPPED would change what it seems to say.
                    .lineLimit(1)
                    .minimumScaleFactor(0.4)
                    .padding(8)
                    .frame(maxWidth: .infinity)
                    .foregroundStyle(fill)
                    .background(ink, in: .rect(cornerRadius: 8))
                    .accessibilityIdentifier("alert")
            }
            ForEach(screen.lines, id: \.self) { line in
                Text(line)
                    .font(.title3.weight(.bold))
                    .multilineTextAlignment(.center)
                    .minimumScaleFactor(0.7)
                    .opacity(screen.look == .noLink && screen.isOld ? 0.75 : 1)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity)
        .fixedSize(horizontal: false, vertical: true)
        .foregroundStyle(ink)
        .background(fill, in: .rect(cornerRadius: 16))
        .overlay {
            RoundedRectangle(cornerRadius: 16)
                .strokeBorder(edge, style: StrokeStyle(lineWidth: border, dash: dash))
        }
    }

    /// "STOP IS ON" gets one line on each phone, and "STOP SENT, NOT CONFIRMED" two.
    private var size: CGFloat {
        switch screen.title.count {
        case ..<10: 54
        case 10: 42
        default: 34
        }
    }

    private var symbol: String {
        switch screen.look {
        case .stopped: "octagon.fill"
        case .armed: "pause.fill"
        case .go: "arrow.up"
        case .noLink: "antenna.radiowaves.left.and.right.slash"
        case .unconfirmed, .stopping: "exclamationmark.triangle.fill"
        }
    }

    /// The panel is filled only if this phone has control, or if something is wrong.
    private var fill: Color {
        switch screen.look {
        case .stopped: Theme.paper
        case .armed: screen.holdsCar ? Theme.orange : Theme.paper
        case .go: screen.holdsCar ? Theme.green : Theme.paper
        case .noLink: Theme.ink
        case .unconfirmed, .stopping: Color(uiColor: Theme.stopRed)
        }
    }

    private var ink: Color {
        switch screen.look {
        case .stopped: Theme.ink
        case .armed, .go: screen.holdsCar ? .black : Theme.ink
        case .noLink: Theme.paper
        case .unconfirmed, .stopping: .white
        }
    }

    private var edge: Color {
        switch screen.look {
        case .armed: Theme.orange
        case .go: Theme.green
        default: Theme.ink
        }
    }

    private var border: CGFloat {
        [.stopped, .stopping, .unconfirmed].contains(screen.look) ? 5 : 9
    }
    private var dash: [CGFloat] { screen.look == .unconfirmed ? [14, 8] : [] }
}

private struct ValueGrid: View {
    let values: [Screen.Value]
    let hasLinkRow: Bool

    var body: some View {
        // The car in the first row, the link in the second.
        VStack(spacing: 6) {
            row(values.prefix(3))
            if hasLinkRow { row(values.dropFirst(3)) }
        }
    }

    private func row(_ values: ArraySlice<Screen.Value>) -> some View {
        HStack(alignment: .top, spacing: 8) {
            ForEach(values) { value in
                VStack(spacing: 0) {
                    HStack(spacing: 4) {
                        if value.isBad { Image(systemName: "exclamationmark.triangle.fill") }
                        Text(value.name).lineLimit(1)
                    }
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(value.isBad ? Theme.paper : Theme.dim)
                    // A long name such as PERCEPTION_STALE gets two lines. iOS would
                    // add a hyphen, which looks like a part of the name.
                    Text(value.text.replacing("_", with: "_\n", maxReplacements: 1))
                        .font(.title3.weight(.heavy))
                        .foregroundStyle(value.isBad ? Theme.paper : Theme.ink)
                        .lineLimit(value.text.contains("_") ? 2 : 1)
                        .multilineTextAlignment(.center)
                }
                .minimumScaleFactor(0.5)
                .padding(.vertical, 3)
                .padding(.horizontal, value.isBad ? 5 : 0)
                .frame(maxWidth: .infinity)
                .background(value.isBad ? Theme.ink : .clear, in: .rect(cornerRadius: 8))
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(value.name)
                .accessibilityValue(value.text)
                .accessibilityIdentifier(value.name)
            }
        }
    }
}

private struct MessageView: View {
    let message: Screen.Message

    var body: some View {
        VStack(spacing: 0) {
            Text(message.title).font((message.isLoud ? Font.title : .title3).weight(.black))
                .accessibilityIdentifier("message")
            Text(message.detail).font((message.isLoud ? Font.title3 : .body).weight(.bold))
        }
        .lineLimit(message.isLoud ? 1 : nil)
        .minimumScaleFactor(0.4)
        .multilineTextAlignment(.center)
        .foregroundStyle(message.isLoud ? Theme.paper : Theme.ink)
        .padding(8)
        .frame(maxWidth: .infinity)
        .fixedSize(horizontal: false, vertical: true)
        .background(message.isLoud ? Theme.ink : .clear, in: .rect(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.ink, lineWidth: 2))
    }
}
