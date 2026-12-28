import CoreText
import EstopCore
import SwiftUI

/// Every place, color and size of the design.
///
/// The numbers are points on a screen of 402 x 874. All tall iPhones have almost the
/// same shape, so one scale fits the whole design to each of them, and nothing moves
/// between two states. The main screen does not follow the text size of iOS, because
/// larger text would push it apart.
enum Theme {
    static func scale(_ size: CGSize) -> CGFloat { min(size.width / 402, size.height / 874) }

    // MARK: - Places on the main screen

    static let margin: CGFloat = 24
    static let logo = CGRect(x: 24, y: 68, width: 109.7, height: 40)
    static let headerTop: CGFloat = 64, headerHeight: CGFloat = 48
    /// From the right edge. The warning about the phone leaves space for the setup button.
    static let phoneRight: CGFloat = 82
    static let car = CGRect(x: -2, y: 119.5, width: 426, height: 216)
    static let card = CGPoint(x: 16, y: 124)
    static let headlineTop: CGFloat = 312, headlineHeight: CGFloat = 80
    static let headlineSize: CGFloat = 82, headlineBaseline: CGFloat = 378.4
    static let lineTop: CGFloat = 401
    static let sheetTop: CGFloat = 500, corner: CGFloat = 34
    /// From the top of the sheet. 52 points stay free between the control and STOP, which
    /// is more than 48 points on the smallest tall phone. A finger that misses STOP must
    /// not land on Go.
    static let controlTop: CGFloat = 18, controlHeight: CGFloat = 72
    static let thumb = CGSize(width: 84, height: 60), thumbInset: CGFloat = 6

    // MARK: - STOP

    static let stopHeight: CGFloat = 232, stopSize: CGFloat = 98, stopBaseline: CGFloat = 126
    static let stopNoteTop: CGFloat = 147, stopNoteHeight: CGFloat = 26, stopNoteSize: CGFloat = 20
    static let stopRed = [0xD8173A, 0xC8102E, 0xAE0A25, 0xA80822].map { UIColor(hex: $0) }
    static let stopPressed = [0xFFFFFF, 0xFBFCFD, 0xF6F8FA, 0xF3F5F7].map { UIColor(hex: $0) }
    static let stopSteps: [NSNumber] = [0, 0.34, 0.74, 1]
    static let stopPressedInk = UIColor(hex: 0xC8102E)

    // MARK: - Colors

    static let ink = Color(hex: 0x10212B)
    /// For text that is less important. At least 7:1 on white and on `mist`.
    static let soft = Color(hex: 0x3B4C57)
    static let paper = Color.white
    static let mist = Color(hex: 0xE9EDF1)
    static let line = Color(hex: 0xD5DCE2)
    /// Around the track of the slider: 4.0:1 on white, 3.4:1 on `mist`.
    static let outline = Color(hex: 0x6E818D)
    static let keys = Color(hex: 0xC9D3DB)
    static let blue = Color(hex: 0x005F86)
    static let paleBlue = Color(hex: 0xD9E8EF), deepBlue = Color(hex: 0x004A69)
    static let trail = Color(hex: 0xBCD6E2)
    /// For a warning on white. STOP has its own red.
    static let warning = Color(hex: 0xA30A23)
    static let blueShade = shade(0x0A6F99, 0x005F86)
    static let inkShade = shade(0x1A313E, 0x10212B)
    static let greenShade = shade(0x007655, 0x00664A)

    private static func shade(_ top: UInt32, _ bottom: UInt32) -> LinearGradient {
        LinearGradient(colors: [Color(hex: top), Color(hex: bottom)], startPoint: .top, endPoint: .bottom)
    }
}

/// The background of a state. Each state also has its own words and its own symbol, for
/// a person who cannot tell the colors apart. Orange and green are only for the phone
/// that has control.
enum Field {
    case stopped, armed, go, otherPhone, stopping, noLink

    init(_ screen: Screen) {
        self = switch screen.look {
        case .stopped: .stopped
        case .armed: screen.holdsCar ? .armed : .otherPhone
        case .go, .finished: screen.holdsCar ? .go : .otherPhone
        case .noLink: .noLink
        case .unconfirmed, .stopping, .emergency: .stopping
        }
    }

    var isLight: Bool { self == .armed || self == .otherPhone }
    /// It has at least 7:1 on the part of the field below the headline.
    var ink: Color { isLight ? Theme.ink : .white }

    /// At the top, behind the headline and behind the facts.
    var colors: [Color] {
        let colors: [UInt32] = switch self {
        case .stopped: [0x0A6F99, 0x005F86, 0x004A69]
        case .armed: [0xFF9A10, 0xFF9404, 0xFA8D00]
        case .go: [0x007E5B, 0x006247, 0x004D38]
        case .otherPhone: [0xF1F4F7, 0xDCE3E9, 0xC6D0D8]
        case .stopping: [0xA00C25, 0x8E0A20, 0x6E0617]
        case .noLink: [0x66747E, 0x4C5963, 0x3D4852]
        }
        return colors.map { Color(hex: $0) }
    }

    /// The light behind the car.
    var glow: Color {
        switch self {
        case .stopped: Color(hex: 0x5ABEE8).opacity(0.30)
        case .armed: Color(hex: 0xFFCE6E).opacity(0.62)
        case .go: Color(hex: 0x3CD7A5).opacity(0.26)
        case .otherPhone: .white.opacity(0.8)
        case .stopping: Color(hex: 0xFF4650).opacity(0.30)
        case .noLink: .white.opacity(0.12)
        }
    }
}

/// The fonts of longhornracing.org. The files are in `Fonts`, with their licenses.
enum Face: String, CaseIterable {
    case title = "Montserrat-SemiBold"
    case stop = "Montserrat-Bold"
    case text = "Urbanist-SemiBold"
    case strong = "Urbanist-ExtraBold"

    /// Large text gets less space between its letters. In parts of the size.
    static let tightest: CGFloat = -0.047, tight: CGFloat = -0.035, close: CGFloat = -0.025

    /// In code, so that the project file needs no list of fonts.
    private static let register: Void = {
        for face in allCases {
            guard let url = Bundle.main.url(forResource: face.rawValue, withExtension: "ttf") else {
                assertionFailure("no font \(face.rawValue)")
                continue
            }
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }()

    /// Without its file, the text still shows, in the font of iOS.
    func uiFont(_ size: CGFloat) -> UIFont {
        Self.register
        return UIFont(name: rawValue, size: size) ?? .systemFont(ofSize: size, weight: .bold)
    }

    func fixed(_ size: CGFloat) -> Font {
        Self.register
        return .custom(rawValue, fixedSize: size)
    }

    /// Follows the text size of iOS, for the setup screen.
    func scaled(_ size: CGFloat, _ style: Font.TextStyle = .body) -> Font {
        Self.register
        return .custom(rawValue, size: size, relativeTo: style)
    }
}

extension Text {
    /// A title of the main screen, with less space between its letters. The space after the
    /// last letter stays. Without it, iOS cuts the edge of that letter off.
    init(title: String, _ size: CGFloat, _ spacing: CGFloat = Face.tight) {
        let start = Text(title.dropLast()).tracking(size * spacing), end = Text(title.suffix(1))
        self = Text("\(start)\(end)").font(Face.title.fixed(size))
    }
}

extension EnvironmentValues {
    /// `Theme.scale` of this screen.
    @Entry var scale: CGFloat = 1
}

extension UIColor {
    convenience init(hex: UInt32) {
        self.init(red: CGFloat(hex >> 16) / 255, green: CGFloat(hex >> 8 & 255) / 255,
                  blue: CGFloat(hex & 255) / 255, alpha: 1)
    }
}

extension Color {
    init(hex: UInt32) { self.init(uiColor: UIColor(hex: hex)) }
}
