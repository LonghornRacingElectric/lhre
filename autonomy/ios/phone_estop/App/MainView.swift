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
                MainView(screen: controller.screen, conditions: controller.conditions,
                         openSetup: controller.canOpenSetup ? { isInSetup = true } : nil,
                         arm: controller.slideArm, go: controller.pressGo)
            }
        }
        .foregroundStyle(Theme.ink)
        // After a Stop, the operator must see if BEVO confirms it.
        .onChange(of: controller.stopPresses) { isInSetup = false }
        .onChange(of: controller.canOpenSetup) { _, canOpen in if !canOpen { isInSetup = false } }
        .onChange(of: controller.screen.look) { _, look in if look == .stopping { isInSetup = false } }
    }
}

/// The screen for a run: the state of the car, then the one thing to do next.
/// Stop is not here. It has its own window (see `SceneDelegate`).
///
/// Each part has a fixed place. Only the colors, the words and the control change. The
/// view draws plain values, so a preview needs no link.
struct MainView: View {
    let screen: Screen
    let conditions: Conditions
    let openSetup: (() -> Void)?
    let arm: (UInt32) -> Void
    let go: (UInt32) -> Void

    var body: some View {
        GeometryReader { proxy in
            let size = proxy.size, k = Theme.scale(size), field = Field(screen)
            ZStack(alignment: .topLeading) {
                // An overlay, because the car is wider than the screen. The card would leave
                // only pieces of it.
                FieldView(field: field)
                    .overlay(alignment: .topLeading) {
                        if screen.banner == nil, screen.fault == nil { CarImage(isGhost: field == .noLink) }
                    }
                Header(conditions: conditions, openSetup: openSetup)
                Headline(text: screen.title, width: size.width / k - 44)
                Facts(screen: screen)
                    .frame(width: size.width - 44 * k, alignment: .leading)
                    .offset(x: Theme.margin * k, y: Theme.lineTop * k)
                Card(banner: screen.banner, fault: screen.fault)
                    .frame(width: size.width - 2 * Theme.card.x * k)
                    .offset(x: Theme.card.x * k, y: Theme.card.y * k)
                sheet(size, k)
            }
            .frame(width: size.width, height: size.height, alignment: .topLeading)
            .foregroundStyle(field.ink)
            .environment(\.scale, k)
        }
        .ignoresSafeArea()
    }

    /// It goes on below STOP, so that it also fills the round corners of STOP.
    private func sheet(_ size: CGSize, _ k: CGFloat) -> some View {
        ZStack(alignment: .topLeading) {
            UnevenRoundedRectangle(topLeadingRadius: Theme.corner * k,
                                   topTrailingRadius: Theme.corner * k, style: .circular)
                .fill(Theme.paper)
                .shadow(color: .black.opacity(0.09), radius: 13 * k, y: -6 * k)
            ActionView(action: screen.action, arm: arm, go: go)
                .padding(.leading, Theme.margin * k)
                .padding(.top, Theme.controlTop * k)
            if let hint = screen.hint {
                let top = Theme.controlTop + Theme.controlHeight
                Text(hint)
                    .font(Face.text.fixed(19.5 * k))
                    .accessibilityIdentifier("hint")
                    // In the middle of the space between the control and STOP.
                    .frame(width: size.width,
                           height: size.height - (Theme.sheetTop + top + Theme.stopHeight) * k)
                    .offset(y: top * k)
            }
        }
        .foregroundStyle(Theme.ink)
        .frame(width: size.width, height: size.height - Theme.sheetTop * k)
        .offset(y: Theme.sheetTop * k)
    }
}

private struct FieldView: View {
    let field: Field
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { proxy in
            let size = proxy.size, colors = field.colors
            ZStack {
                LinearGradient(stops: [.init(color: colors[0], location: 0),
                                       .init(color: colors[1], location: 0.38),
                                       .init(color: colors[2], location: 0.7)],
                               startPoint: .top, endPoint: .bottom)
                EllipticalGradient(colors: [field.glow, field.glow.opacity(0)])
                    .frame(width: 2.4 * size.width, height: 0.54 * size.height)
                    .position(x: 0.58 * size.width, y: 0.21 * size.height)
            }
        }
        // A Stop shows at once. In each case, the words do not wait for the color.
        .animation(reduceMotion || field == .stopped || field == .stopping
                   ? nil : .easeOut(duration: 0.2), value: field)
        .accessibilityHidden(true)
    }
}

private struct CarImage: View {
    /// Nobody can see the car now.
    let isGhost: Bool
    @Environment(\.scale) private var k

    var body: some View {
        Image("Car")
            .resizable()
            .frame(width: Theme.car.width * k, height: Theme.car.height * k)
            .grayscale(isGhost ? 1 : 0)
            .brightness(isGhost ? 0.12 : 0)
            .opacity(isGhost ? 0.34 : 1)
            .offset(x: Theme.car.minX * k, y: Theme.car.minY * k)
            .accessibilityHidden(true)
    }
}

private struct Header: View {
    let conditions: Conditions
    let openSetup: (() -> Void)?
    @Environment(\.scale) private var k

    var body: some View {
        ZStack(alignment: .topLeading) {
            Image("Logo")
                .resizable()
                .frame(width: Theme.logo.width * k, height: Theme.logo.height * k)
                .offset(x: Theme.logo.minX * k, y: Theme.logo.minY * k)
                .accessibilityHidden(true)
            atRight(Theme.phoneRight) { PhoneWarning(lines: conditions.warning) }
            if let openSetup {
                atRight(Theme.margin) {
                    Button(action: openSetup) {
                        Sliders()
                            .stroke(style: StrokeStyle(lineWidth: 2 * k, lineCap: .round))
                            .frame(width: 22 * k, height: 22 * k)
                            .frame(width: Theme.headerHeight * k, height: Theme.headerHeight * k)
                            .background(.white.opacity(0.16), in: .circle)
                            .contentShape(.circle)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Setup")
                    .accessibilityIdentifier("setup")
                }
            }
        }
    }

    private func atRight(_ space: CGFloat, @ViewBuilder _ view: () -> some View) -> some View {
        view()
            .frame(maxWidth: .infinity, alignment: .trailing)
            .padding(.trailing, space * k)
            .padding(.top, Theme.headerTop * k)
    }
}

/// The symbol of the setup button.
private struct Sliders: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        for (y, knob) in [(6.5, 14.0), (15.5, 8.0)] {
            path.move(to: CGPoint(x: 2, y: y))
            path.addLine(to: CGPoint(x: knob - 3, y: y))
            path.move(to: CGPoint(x: knob + 3, y: y))
            path.addLine(to: CGPoint(x: 20, y: y))
            path.addEllipse(in: CGRect(x: knob - 2.8, y: y - 2.8, width: 5.6, height: 5.6))
        }
        return path.applying(CGAffineTransform(scaleX: rect.width / 22, y: rect.height / 22))
    }
}

/// What can end the control of this phone soon. It shows only if something is wrong.
private struct PhoneWarning: View {
    let lines: [String]
    @Environment(\.scale) private var k

    var body: some View {
        if !lines.isEmpty {
            HStack(spacing: 8 * k) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 17 * k))
                    .foregroundStyle(Theme.warning)
                    .accessibilityHidden(true)
                Text(lines.joined(separator: "\n"))
                    .font(Face.text.fixed(18 * k))
                    .lineSpacing(-1.6 * k)
                    .fixedSize()
                    .accessibilityIdentifier("phone")
            }
            .padding(.leading, 10 * k)
            .padding(.trailing, 12 * k)
            // The font has more empty space above its letters than below them.
            .padding(.top, 4 * k)
            .padding(.bottom, 7 * k)
            .frame(minHeight: Theme.headerHeight * k)
            .fixedSize()
            .foregroundStyle(Theme.ink)
            .background(Theme.paper, in: .rect(cornerRadius: 15 * k))
            // Two lines are higher than the setup button. The middle of both is the same.
            .frame(height: Theme.headerHeight * k)
        }
    }
}

private struct Headline: View {
    let text: String
    /// Without the scale.
    let width: CGFloat
    @Environment(\.scale) private var k

    var body: some View {
        // A long word gets smaller, and its letters stay on the same line.
        let font = Face.title.uiFont(Theme.headlineSize)
        let full = NSAttributedString(string: text, attributes: [
            .font: font, .kern: Theme.headlineSize * Face.tightest]).size().width
        let part = min(1, width / full)
        Text(title: text, Theme.headlineSize * part * k, Face.tightest)
            .fixedSize()
            .offset(y: (Theme.headlineBaseline - Theme.headlineTop - font.ascender * part) * k)
            // The font has a lot of empty space above and below its letters.
            .frame(height: Theme.headlineHeight * k, alignment: .top)
            .contentShape(.accessibility, .rect)
            .accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier("state")
            .offset(x: (Theme.margin - inset * part) * k, y: Theme.headlineTop * k)
    }

    /// The first letter has some space on its left. Without this number, the headline
    /// does not begin exactly above the text below it.
    private var inset: CGFloat {
        switch text.first {
        case "A": 1
        case "S": 4
        default: 6
        }
    }
}

/// Who or what caused the state, and what the car reports.
private struct Facts: View {
    let screen: Screen
    @Environment(\.scale) private var k

    var body: some View {
        VStack(alignment: .leading, spacing: 12 * k) {
            HStack(alignment: .top, spacing: 9 * k) {
                Image(systemName: symbol)
                    .font(.system(size: 18 * k, weight: .semibold))
                    .frame(width: 21 * k, height: 26 * k)
                    .accessibilityHidden(true)
                Text(screen.line)
                    .font(Face.text.fixed(21 * k))
                    .lineSpacing(0.8 * k)
                    .lineLimit(2)
                    .minimumScaleFactor(0.85)
                    .accessibilityIdentifier("line")
            }
            HStack(spacing: 22 * k) {
                ForEach(screen.values) { value in
                    HStack(spacing: 6 * k) {
                        if value.isBad {
                            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 17 * k))
                        }
                        Text(value.name).font(Face.text.fixed(19.5 * k))
                        Text(value.text).font(Face.strong.fixed(19.5 * k))
                    }
                    .fixedSize()
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(value.name)
                    .accessibilityValue(value.isBad ? "\(value.text), warning" : value.text)
                    .accessibilityIdentifier(value.name)
                }
            }
        }
    }

    private var symbol: String {
        switch screen.look {
        case .stopped: "octagon.fill"
        case .armed: "pause.fill"
        case .go: "play.fill"
        case .finished: "flag.pattern.checkered"
        case .noLink: "wifi.slash"
        case .unconfirmed, .stopping, .emergency: "exclamationmark.triangle.fill"
        }
    }
}

/// The result of a press and the fault of the car. It lies over the picture of the car.
private struct Card: View {
    let banner: Screen.Message?
    let fault: Screen.Fault?
    @Environment(\.scale) private var k

    var body: some View {
        if banner != nil || fault != nil {
            HStack(alignment: .top, spacing: 12 * k) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 20 * k))
                    .foregroundStyle(Theme.warning)
                    .frame(width: 24 * k, height: 24 * k)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2 * k) {
                    if let banner {
                        Text(title: banner.title, 20 * k, -0.03).accessibilityIdentifier("banner")
                        Text(banner.detail).font(detail).foregroundStyle(Theme.soft)
                        if let fault {
                            Theme.line.frame(height: 1.5 * k).padding(.vertical, 6 * k)
                            Text(fault.sentence).font(detail).accessibilityIdentifier("fault")
                        }
                    } else if let fault {
                        Text(title: fault.words + ".", 20 * k, -0.03).accessibilityIdentifier("fault")
                        Text(fault.code).font(detail).foregroundStyle(Theme.soft)
                    }
                }
                .lineSpacing(0.6 * k)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.top, 13 * k)
            .padding(.bottom, 14 * k)
            .padding(.leading, 16 * k)
            .padding(.trailing, 18 * k)
            .foregroundStyle(Theme.ink)
            .background {
                RoundedRectangle(cornerRadius: 20 * k)
                    .fill(Theme.paper)
                    .shadow(color: Theme.ink.opacity(0.28), radius: 14 * k, y: 10 * k)
            }
        }
    }

    private var detail: Font { Face.text.fixed(19.5 * k) }
}
