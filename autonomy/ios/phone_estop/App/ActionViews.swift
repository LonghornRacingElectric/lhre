import EstopCore
import SwiftUI

/// The one thing that the operator can do now, apart from Stop. Arm is a slide and
/// Go is a hold, so that one gesture can never do both.
struct ActionView: View {
    let action: Screen.Action
    let controller: EstopController

    var body: some View {
        Group {
            switch action {
            // A new epoch makes a new control. A gesture that began on the old
            // screen ends there and cannot arm the new one.
            case .arm(let epoch):
                SlideToArm { controller.slideArm(shownEpoch: epoch) }.id(epoch)
            case .go(let epoch):
                HoldToGo { controller.pressGo(shownEpoch: epoch) }.id(epoch)
            case .wait(let text):
                Text(text)
                    .font(.title2.weight(.heavy))
                    .minimumScaleFactor(0.6)
                    .foregroundStyle(Theme.dim)
                    .padding(.horizontal, 12)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .overlay(RoundedRectangle(cornerRadius: 16)
                        .strokeBorder(Theme.line, lineWidth: 2))
                    .accessibilityIdentifier("wait")
            case .none:
                Color.clear
            }
        }
        .lineLimit(1)
        .frame(height: 76)
        .dynamicTypeSize(.xxxLarge)
    }
}

/// Drag the knob to the end, then lift the finger. To lift earlier does nothing.
private struct SlideToArm: View {
    let arm: () -> Void
    @GestureState private var distance: CGFloat = 0

    var body: some View {
        GeometryReader { proxy in
            let knob = proxy.size.height * 1.3
            let travel = proxy.size.width - knob
            let isAtEnd = distance >= travel * 0.95
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: 16).fill(isAtEnd ? Theme.orange : .clear)
                RoundedRectangle(cornerRadius: 16).strokeBorder(Theme.orange, lineWidth: 4)
                Text(isAtEnd ? "RELEASE TO ARM" : "SLIDE TO ARM")
                    .font(.title2.weight(.black))
                    .minimumScaleFactor(0.5)
                    .foregroundStyle(isAtEnd ? .black : Theme.ink)
                    .padding(.horizontal, 12)
                    .frame(width: travel)
                    .offset(x: isAtEnd ? 0 : knob)
                Image(systemName: "chevron.right.2")
                    .font(.system(size: 34, weight: .black))
                    .foregroundStyle(.black)
                    .frame(width: knob, height: proxy.size.height)
                    .background {
                        RoundedRectangle(cornerRadius: isAtEnd ? 11 : 16)
                            .fill(isAtEnd ? .white : Theme.orange)
                            .padding(isAtEnd ? 5 : 0)
                    }
                    .offset(x: min(max(0, distance), travel))
            }
            .contentShape(.rect)
            .gesture(DragGesture(minimumDistance: 0)
                .updating($distance) { value, distance, _ in
                    // The slide must begin on the knob.
                    if value.startLocation.x <= knob { distance = value.translation.width }
                }
                .onEnded { value in
                    if value.startLocation.x <= knob, value.translation.width >= travel * 0.95 {
                        arm()
                    }
                })
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Arm the car")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction(.default, arm)
        .accessibilityIdentifier("arm")
    }
}

/// Hold for one second. To lift earlier does nothing.
private struct HoldToGo: View {
    let go: () -> Void
    @GestureState private var isHeld = false
    @State private var progress: CGFloat = 0

    var body: some View {
        GeometryReader { proxy in
            ZStack(alignment: .leading) {
                Rectangle().fill(isHeld ? .white : Theme.green)
                Rectangle().fill(Theme.green).frame(width: proxy.size.width * progress)
                Label(isHeld ? "KEEP HOLDING" : "HOLD 1 s FOR GO", systemImage: "arrow.up")
                    .font(.title2.weight(.black))
                    .minimumScaleFactor(0.5)
                    .foregroundStyle(.black)
                    .padding(.horizontal, 12)
                    .frame(maxWidth: .infinity)
                RoundedRectangle(cornerRadius: 16)
                    .strokeBorder(Theme.green, lineWidth: 5)
            }
            .clipShape(.rect(cornerRadius: 16))
            .contentShape(.rect)
            .gesture(DragGesture(minimumDistance: 0)
                .updating($isHeld) { value, isHeld, _ in
                    isHeld = CGRect(origin: .zero, size: proxy.size).contains(value.location)
                })
        }
        .task(id: isHeld) {
            withAnimation(isHeld ? .linear(duration: 1) : nil) { progress = isHeld ? 1 : 0 }
            guard isHeld, (try? await Task.sleep(for: .seconds(1))) != nil else { return }
            go()
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Go. The car can move.")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction(.default, go)
        .accessibilityIdentifier("go")
    }
}
