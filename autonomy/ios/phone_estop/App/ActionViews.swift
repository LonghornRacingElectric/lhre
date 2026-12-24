import EstopCore
import SwiftUI

/// The one thing that the operator can do now, apart from Stop. Arm is a slide and
/// Go is a hold, so that one gesture can never do both.
struct ActionView: View {
    let action: Screen.Action
    let arm: (UInt32) -> Void
    let go: (UInt32) -> Void
    @Environment(\.scale) private var k

    var body: some View {
        switch action {
        // A new epoch makes a new control. A gesture that began on the old
        // screen ends there and cannot arm the new one.
        case .arm(let epoch):
            place(SlideToArm { arm(epoch) }.id(epoch))
        case .go(let epoch):
            place(HoldToGo { go(epoch) }.id(epoch))
        case .goIn(let seconds):
            place(GoIn(seconds: seconds))
        case .note(let message):
            NoteView(message: message)
        }
    }

    private func place(_ control: some View) -> some View {
        control
            .lineLimit(1)
            .frame(height: Theme.controlHeight * k)
            .padding(.trailing, Theme.margin * k)
    }
}

/// What to do when there is nothing to slide or to hold.
private struct NoteView: View {
    let message: Screen.Message
    @Environment(\.scale) private var k

    var body: some View {
        VStack(alignment: .leading, spacing: 5 * k) {
            Text(title: message.title, 23 * k)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .foregroundStyle(message.isLoud ? Theme.warning : Theme.ink)
                .accessibilityIdentifier("note")
            if !message.detail.isEmpty {
                Text(message.detail)
                    .font(Face.text.fixed(19.5 * k))
                    .lineSpacing(0.6 * k)
                    .fixedSize(horizontal: false, vertical: true)
                    .foregroundStyle(Theme.soft)
                    .accessibilityIdentifier("note_detail")
            }
        }
        .padding(.top, 4 * k)
        .padding(.trailing, 20 * k)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Drag the thumb to the end, then lift the finger. To lift earlier does nothing.
private struct SlideToArm: View {
    let arm: () -> Void
    @GestureState private var distance: CGFloat = 0
    @Environment(\.scale) private var k
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { proxy in
            let inset = Theme.thumbInset * k
            let thumb = Theme.thumb.width * k
            let knob = inset + thumb
            let travel = proxy.size.width - knob - inset
            let isAtEnd = distance >= travel * 0.95
            let offset = min(max(0, distance), travel)
            ZStack(alignment: .leading) {
                Capsule(style: .circular).fill(isAtEnd ? Theme.blue : Theme.mist)
                if offset > 0, !isAtEnd {
                    Capsule(style: .circular).fill(Theme.trail).frame(width: knob + inset + offset)
                }
                if !isAtEnd {
                    Capsule(style: .circular).strokeBorder(Theme.outline, lineWidth: 2 * k)
                }
                label(isAtEnd: isAtEnd, left: inset + offset, right: proxy.size.width - knob - offset)
                Image(systemName: "arrow.right")
                    .font(.system(size: 29 * k, weight: .medium))
                    .foregroundStyle(isAtEnd ? Theme.blue : .white)
                    .frame(width: thumb, height: Theme.thumb.height * k)
                    .background {
                        Capsule(style: .circular)
                            .fill(isAtEnd ? AnyShapeStyle(.white) : AnyShapeStyle(Theme.blueShade))
                            .shadow(color: Theme.ink.opacity(0.32), radius: 4 * k, y: 3 * k)
                    }
                    .offset(x: inset + offset)
                    // The thumb goes back by itself, but it follows the finger at once.
                    .animation(offset == 0 && !reduceMotion ? .spring(duration: 0.25) : nil, value: offset)
            }
            .contentShape(.rect)
            .gesture(DragGesture(minimumDistance: 0)
                .updating($distance) { value, distance, _ in
                    // The slide must begin on the thumb.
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

    /// The words are in the larger free part of the track, so the thumb never covers them.
    private func label(isAtEnd: Bool, left: CGFloat, right: CGFloat) -> some View {
        let isMoving = left > Theme.thumbInset * k
        let isLeft = left > right
        let isTight = isMoving && !isAtEnd
        return Text(title: isAtEnd ? "Release to arm" : isMoving ? "Keep sliding" : "Slide to arm",
                    (isTight ? 20 : 21) * k, isTight ? Face.tight : Face.close)
            .fixedSize()
            .foregroundStyle(isAtEnd ? .white : Theme.ink)
            .frame(width: isLeft ? left : right)
            .frame(maxWidth: .infinity, alignment: isLeft ? .leading : .trailing)
    }
}

/// The place of the Go before its time. A finger on it does nothing, and the finger must
/// lift before it can hold the Go.
private struct GoIn: View {
    let seconds: Int
    @Environment(\.scale) private var k

    var body: some View {
        Text(title: "Go in \(seconds)\u{A0}s", 21 * k, Face.close)
            .monospacedDigit()
            .foregroundStyle(Theme.ink)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background {
                Capsule(style: .circular).fill(Theme.mist)
                Capsule(style: .circular).strokeBorder(Theme.outline, lineWidth: 2 * k)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Go in \(seconds) s")
            .accessibilityAddTraits(.isStaticText)
            .accessibilityIdentifier("go_in")
    }
}

/// Hold for one second. To lift earlier does nothing.
private struct HoldToGo: View {
    let go: () -> Void
    @GestureState private var isHeld = false
    @State private var progress: CGFloat = 0
    @Environment(\.scale) private var k

    var body: some View {
        GeometryReader { proxy in
            ZStack(alignment: .leading) {
                Theme.inkShade
                Capsule(style: .circular).fill(Theme.greenShade).frame(width: proxy.size.width * progress)
                Text(title: isHeld ? "Keep holding" : "Hold 1 s to start", 21 * k, Face.close)
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
            }
            .clipShape(.capsule(style: .circular))
            .background(Capsule(style: .circular).shadow(color: Theme.ink.opacity(0.26), radius: 6 * k, y: 4 * k))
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
