import EstopCore
import SwiftUI

/// Numbers that only a real phone can give: how long its Secure Enclave needs for a
/// signature, and how late the main thread sends.
struct DebugView: View {
    let controller: EstopController
    @State private var signing = "Not measured"

    var body: some View {
        Panel("SIGNING") {
            Text("Each packet needs one signature. A packet leaves every 50 ms.")
            Button("MEASURE 200 SIGNATURES", action: measure)
                .buttonStyle(BlockButtonStyle())
                .accessibilityIdentifier("measure")
                .disabled(controller.screen.look == .unconfirmed)
            Text(signing).fontWeight(.bold).accessibilityIdentifier("signing")
            Text("Key: \(PhoneSigner.keyPlace)").foregroundStyle(Theme.dim)
        }
        TimelineView(.periodic(from: .now, by: 1)) { _ in
            let late = controller.lateness
            Panel("PACKETS") {
                Text("How late the last \(late.count) packets left:")
                Row(name: "Median", value: text(late, 0.5))
                Row(name: "95%", value: text(late, 0.95))
                Row(name: "Greatest", value: text(late, 1))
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
                + "greatest \(text(times, 1))"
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
