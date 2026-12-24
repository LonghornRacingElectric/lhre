import SwiftUI

/// The colors. Each state also has its own words and its own shape, for a person
/// who cannot tell the colors apart and for a screen in the sun.
enum Theme {
    /// Red is only for Stop.
    static let stopRed = UIColor(red: 0.784, green: 0, blue: 0.039, alpha: 1)
    /// The colors of Longhorn Racing.
    static let orange = Color(red: 1, green: 0.58, blue: 0.016)
    static let blue = Color(red: 0, green: 0.373, blue: 0.525)
    static let green = Color(red: 0.2, green: 0.86, blue: 0.35)

    static let ink = Color(uiColor: .label)
    static let paper = Color(uiColor: .systemBackground)
    /// For text that is old or less important. At least 7:1 on the background.
    static let dim = Color(uiColor: UIColor { traits in
        UIColor(white: traits.userInterfaceStyle == .dark ? 0.68 : 0.33, alpha: 1)
    })
    static let line = Color(uiColor: UIColor { traits in
        UIColor(white: traits.userInterfaceStyle == .dark ? 0.45 : 0.5, alpha: 1)
    })
}

/// A plain wide button for the setup screen.
struct BlockButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.title3.weight(.heavy))
            .multilineTextAlignment(.center)
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 54)
            .padding(.horizontal, 12)
            .background(Theme.blue.opacity(configuration.isPressed ? 0.6 : 1),
                        in: .rect(cornerRadius: 12))
            .contentShape(.rect)
    }
}
