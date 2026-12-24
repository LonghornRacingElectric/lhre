import UIKit

/// The Stop control: the full width of the screen, always in the same place.
///
/// It acts when the finger lands, not when it lifts. A glove that slides off, or a
/// hand that stays on the glass, still stops the car.
final class StopControl: UIControl {
    private let controller = EstopController.shared
    private let title = UILabel()
    private let note = UILabel()
    private let edge = UIView()

    static func height(in size: CGSize) -> CGFloat {
        min(230, max(150, size.height * 0.24))
    }

    override init(frame: CGRect) {
        super.init(frame: frame)
        edge.isUserInteractionEnabled = false
        for label in [title, note] {
            label.textAlignment = .center
            label.adjustsFontSizeToFitWidth = true
            label.minimumScaleFactor = 0.5
        }
        [edge, title, note].forEach(addSubview)
        addAction(UIAction { [controller] _ in controller.pressStop() }, for: .touchDown)
        isAccessibilityElement = true
        accessibilityIdentifier = "stop"
        accessibilityLabel = "Stop the car"
        accessibilityTraits = .button
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    override func accessibilityActivate() -> Bool {
        controller.pressStop()
        return true
    }

    override var isHighlighted: Bool { didSet { setNeedsUpdateProperties() } }

    /// UIKit runs this again when a value that it reads from the controller changes.
    override func updateProperties() {
        super.updateProperties()
        let screen = controller.screen
        // The colors change under the finger, away from those of the screen. A glove
        // feels no click.
        let contrast: UIColor = controller.isLight ? .black : .white
        let ink = isHighlighted && !controller.isLight ? Theme.stopRed : .white
        backgroundColor = isHighlighted ? contrast : Theme.stopRed
        edge.backgroundColor = contrast
        title.attributedText = NSAttributedString(string: "STOP", attributes: [
            .font: UIFont.systemFont(ofSize: 92, weight: .black), .foregroundColor: ink, .kern: 4])
        let symbol = screen.stopReady ? "checkmark.circle.fill" : "exclamationmark.triangle.fill"
        let text = NSMutableAttributedString()
        if let image = UIImage(systemName: symbol)?.withTintColor(ink) {
            text.append(NSAttributedString(attachment: NSTextAttachment(image: image)))
        }
        text.append(NSAttributedString(string: "  " + screen.stopNote))
        text.addAttributes([.font: UIFont.systemFont(ofSize: 24, weight: .heavy),
                            .foregroundColor: ink], range: NSRange(location: 0, length: text.length))
        note.attributedText = text
        accessibilityValue = screen.stopNote
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        edge.frame = CGRect(x: 0, y: 0, width: bounds.width, height: 5)
        let height = bounds.height - safeAreaInsets.bottom - 5
        title.frame = CGRect(x: 12, y: 5 + height * 0.06, width: bounds.width - 24,
                             height: height * 0.62)
        note.frame = CGRect(x: 12, y: 5 + height * 0.68, width: bounds.width - 24,
                            height: height * 0.24)
    }
}
