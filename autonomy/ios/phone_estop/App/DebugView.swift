import EstopCore
import SwiftUI

/// The numbers of the link, which the main screen leaves out. Then the numbers that only
/// a real phone can give: how long its Secure Enclave needs for a signature, and how late
/// the main thread sends.
struct DebugView: View {
    let controller: EstopController
    @State private var signing = "Not measured"

    var body: some View {
        Panel("Link") {
            if controller.screen.link.isEmpty { Hint("No link") }
            ForEach(controller.screen.link) { Row(name: $0.name, value: $0.text) }
        }
        Panel("Signing") {
            Hint("Each packet needs one signature. A packet leaves every 50 ms.")
            Button("Measure 200 signatures", action: measure)
                .buttonStyle(PillStyle())
                .accessibilityIdentifier("measure")
                .disabled(controller.screen.look == .unconfirmed)
            Hint(signing).accessibilityIdentifier("signing")
            Hint("Key: \(PhoneSigner.keyPlace)")
        }
        TimelineView(.periodic(from: .now, by: 1)) { _ in
            let late = controller.lateness
            Panel("Packets") {
                Hint("How late the last \(late.count) packets left:")
                Row(name: "Median", value: text(late, 0.5))
                Row(name: "95%", value: text(late, 0.95))
                Row(name: "Largest", value: text(late, 1))
            }
        }
    }

    /// On the main thread, like the real packets. The phone sends nothing in this
    /// time. So the button is off during a Stop, and Setup does not open during a hold.
    private func measure() {
        let data = Data(count: 48)
        var times: [Nanoseconds] = []
        do {
            for _ in 0..<200 {
                let start = PhoneLink.clock()
                _ = try controller.signer.sign(data)
                times.append(PhoneLink.clock() - start)
            }
            signing = "Median \(text(times, 0.5)), 95% \(text(times, 0.95)), "
                + "largest \(text(times, 1))"
        } catch {
            signing = "Cannot sign: \(error)"
        }
    }

    private func text(_ times: [Nanoseconds], _ part: Double) -> String {
        guard !times.isEmpty else { return "-" }
        let index = Int((Double(times.count - 1) * part).rounded())
        return String(format: "%.2f ms", Double(times.sorted()[index]) / 1e6)
    }
}
