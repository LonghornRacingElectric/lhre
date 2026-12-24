import UIKit

/// The Stop control: the full width of the screen, always in the same place.
///
/// It acts when the finger lands, not when it lifts. A glove that slides off, or a
/// hand that stays on the glass, still stops the car. The whole rectangle takes the
/// touch, also outside the round corners that `StopFace` draws.
final class StopControl: UIControl {
    private let controller = EstopController.shared
    private let face = StopFace()

    static func height(in size: CGSize) -> CGFloat { Theme.stopHeight * Theme.scale(size) }

    override init(frame: CGRect) {
        super.init(frame: frame)
        face.isUserInteractionEnabled = false
        addSubview(face)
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
        face.show(note: screen.stopNote, isBad: screen.stopNoteIsBad, isPressed: isHighlighted)
        accessibilityValue = screen.stopNote
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        face.frame = bounds
    }
}

/// What STOP looks like. It needs no controller, so the previews can also show it.
final class StopFace: UIView {
    private let title = UILabel()
    private let note = UILabel()
    private var text = ""
    private var isBad = false
    private var isPressed = false

    override class var layerClass: AnyClass { CAGradientLayer.self }

    override init(frame: CGRect) {
        super.init(frame: frame)
        for label in [title, note] {
            label.textAlignment = .center
            label.adjustsFontSizeToFitWidth = true
            label.minimumScaleFactor = 0.7
            addSubview(label)
        }
        layer.maskedCorners = [.layerMinXMinYCorner, .layerMaxXMinYCorner]
        layer.shadowColor = UIColor(hex: 0x3C000A).cgColor
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    /// The colors change under the finger. A glove feels no click.
    func show(note: String, isBad: Bool, isPressed: Bool) {
        (text, self.isBad, self.isPressed) = (note, isBad, isPressed)
        setNeedsLayout()
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        let k = bounds.height / Theme.stopHeight
        // Core Animation fades a new color. Under a finger it must come at once.
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        let slab = layer as! CAGradientLayer
        slab.colors = (isPressed ? Theme.stopPressed : Theme.stopRed).map(\.cgColor)
        slab.locations = Theme.stopSteps
        slab.cornerRadius = Theme.corner * k
        slab.cornerCurve = .circular
        slab.shadowOpacity = isPressed ? 0.24 : 0
        slab.shadowRadius = 17 * k
        slab.shadowOffset = CGSize(width: 0, height: -10 * k)
        drawTitle(k)
        drawNote(k)
        CATransaction.commit()
    }

    private var ink: UIColor { isPressed ? Theme.stopPressedInk : .white }

    private func drawTitle(_ k: CGFloat) {
        let font = Face.stop.uiFont(Theme.stopSize * k)
        let word = NSMutableAttributedString(string: "STOP", attributes: [
            .font: font, .foregroundColor: ink])
        // The eye sees too much space next to the O.
        word.addAttribute(.kern, value: -1 * k, range: NSRange(location: 1, length: 1))
        word.addAttribute(.kern, value: -3 * k, range: NSRange(location: 2, length: 1))
        title.attributedText = word
        title.frame = CGRect(x: 0, y: Theme.stopBaseline * k - font.ascender,
                             width: bounds.width, height: font.lineHeight)
    }

    private func drawNote(_ k: CGFloat) {
        let size = Theme.stopNoteSize * k, words = NSMutableAttributedString()
        let symbol = UIImage(
            systemName: isBad ? "exclamationmark.triangle.fill" : "checkmark.circle.fill",
            withConfiguration: UIImage.SymbolConfiguration(pointSize: size * 0.92, weight: .bold))
        if let symbol = symbol?.withTintColor(ink) {
            let image = NSTextAttachment(image: symbol)
            image.bounds = CGRect(origin: CGPoint(x: 0, y: -0.14 * size), size: symbol.size)
            words.append(NSAttributedString(attachment: image))
            words.append(NSAttributedString(string: " ", attributes: [.kern: 2 * k]))
        }
        words.append(NSAttributedString(string: text))
        words.addAttributes([.font: Face.text.uiFont(size), .foregroundColor: ink],
                            range: NSRange(location: 0, length: words.length))
        note.attributedText = words
        note.frame = CGRect(x: 12 * k, y: Theme.stopNoteTop * k,
                            width: bounds.width - 24 * k, height: Theme.stopNoteHeight * k)
    }
}
