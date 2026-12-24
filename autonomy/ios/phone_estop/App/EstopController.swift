import CallKit
import EstopCore
import Observation
import UIKit

/// Joins the logic to the phone: the timer, the socket, the display and the app's
/// life. Everything here runs on the main thread, the thread that also handles Stop.
/// If the screen freezes, no heartbeat leaves, and BEVO stops the car.
@MainActor @Observable
final class EstopController {
    static let shared = EstopController()

    enum Phase { case inFront, notInFront, background }

    private(set) var screen: Screen
    private(set) var conditions = Conditions()
    private(set) var stopPresses = 0
    private(set) var settings = Settings.load()
    let signer: any PacketSigner

    @ObservationIgnored var phase = Phase.background { didSet { phaseChanged(from: oldValue) } }
    @ObservationIgnored weak var display: UIScreen?

    @ObservationIgnored private var link: PhoneLink
    @ObservationIgnored private var transport: UDPTransport?
    @ObservationIgnored private var timer: (any DispatchSourceTimer)?
    @ObservationIgnored private var log: LogFile?
    @ObservationIgnored private var calls: CallWatcher?
    @ObservationIgnored private var conditionsRead: Nanoseconds = 0
    @ObservationIgnored private var userBrightness: CGFloat?
    @ObservationIgnored private var background = UIBackgroundTaskIdentifier.invalid

    private init() {
        signer = KeyStore.signer()
        link = PhoneLink(signer: signer, session: 0, transport: NoTransport())
        screen = link.screen()
    }

    var isLight: Bool { settings.isLight }
    /// While a phone has the car armed, each phone shows the car and keeps its address.
    /// Setup opens while a Stop is not confirmed, because a wrong address can be the
    /// reason.
    var canOpenSetup: Bool { !screen.isArmed || screen.look == .unconfirmed }
    var lateness: [Nanoseconds] { link.lateness }

    func start() {
        UIDevice.current.isBatteryMonitoringEnabled = true
        calls = CallWatcher { [weak self] in self?.updateBlock() }
        connect()
    }

    // MARK: - The operator

    func pressStop() {
        stopPresses += 1
        UIImpactFeedbackGenerator(style: .heavy).impactOccurred()
        link.pressStop()
        run()
    }

    func slideArm(shownEpoch: UInt32) {
        link.slideArm(shownEpoch: shownEpoch)
        run()
    }

    func pressGo(shownEpoch: UInt32) {
        link.pressGo(shownEpoch: shownEpoch)
        run()
    }

    /// The Action Button. Return whether BEVO confirmed the Stop in this time. After
    /// it, the app still repeats the Stop for as long as iOS lets it run.
    func stopFromIntent(limit: Duration = .seconds(5)) async -> Bool {
        pressStop()
        let end = ContinuousClock.now + limit
        while link.logic.mode == .stopping, ContinuousClock.now < end {
            try? await Task.sleep(for: .milliseconds(20))
        }
        return link.logic.mode != .stopping
    }

    func save(_ new: Settings) {
        let isSameBevo = new.address == settings.address && new.port == settings.port
        settings = new
        new.save()
        showTheme()
        if !isSameBevo { connect() }
    }

    /// Black or white, for each window and also for the share sheet.
    func showTheme() {
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            for window in scene.windows {
                window.overrideUserInterfaceStyle = isLight ? .light : .dark
            }
        }
    }

    // MARK: - The link

    /// Start a new session with the BEVO of the settings. A Stop that BEVO did not
    /// confirm goes on in the new session.
    private func connect() {
        let mustStop = link.logic.mode == .stopping
        transport = try? UDPTransport(address: settings.address, port: settings.port) {
            MainActor.assumeIsolated { EstopController.shared.run() }
        }
        let session = UInt32.random(in: 0...UInt32.max)
        link = PhoneLink(signer: signer, session: session, transport: transport ?? NoTransport())
        let name = Date.now.formatted(.verbatim(
            "\(year: .defaultDigits)-\(month: .twoDigits)-\(day: .twoDigits)_\(hour: .twoDigits(clock: .twentyFourHour, hourCycle: .zeroBased))-\(minute: .twoDigits)-\(second: .twoDigits)",
            timeZone: .current, calendar: Calendar(identifier: .gregorian)))
        log = try? LogFile(folder: LogFile.folder, name: "\(name)_\(session)")
        var record = LogRecord(.start, at: link.now, text: "\(name), \(BuildInfo.version)")
        record.session = session
        log?.append([record])
        if mustStop { link.pressStop() }
        updateBlock()
        run()
    }

    /// Send and receive what is due, show it, and set the timer for the next packet.
    private func run() {
        guard phase != .background || link.logic.mode == .stopping else { return pause() }
        if phase == .background { stayInBackground() }
        TestHooks.freeze(while: screen.holdsCar)
        link.tick()
        readConditions()
        log?.append(link.takeRecords())
        let new = link.screen()
        if new != screen { screen = new }
        updateDisplay()

        let timer = timer ?? makeTimer()
        let wait = max(0, link.due - link.now)
        timer.schedule(deadline: .now() + .nanoseconds(Int(wait)), leeway: .nanoseconds(0))
    }

    private func makeTimer() -> any DispatchSourceTimer {
        let timer = DispatchSource.makeTimerSource(flags: .strict, queue: .main)
        timer.setEventHandler { MainActor.assumeIsolated { EstopController.shared.run() } }
        timer.activate()
        self.timer = timer
        return timer
    }

    private func pause() {
        timer?.cancel()
        timer = nil
        log?.append(link.takeRecords())
        screen = link.screen()
        UIApplication.shared.endBackgroundTask(background)
        background = .invalid
    }

    // MARK: - The life of the app

    private func phaseChanged(from old: Phase) {
        updateBlock()
        // iOS can take the socket of an app that it suspended.
        if old == .background { transport?.reopen() }
        run()
    }

    /// A phone that nobody looks at, or that somebody talks on, must not hold the car.
    private func updateBlock() {
        link.setBlock(phase != .inFront ? .notInFront : calls?.isOnCall == true ? .onCall : nil)
    }

    /// Ask iOS for time to repeat a Stop that BEVO did not confirm yet.
    private func stayInBackground() {
        guard background == .invalid else { return }
        background = UIApplication.shared.beginBackgroundTask(withName: "Stop") {
            MainActor.assumeIsolated { EstopController.shared.pause() }
        }
    }

    private func readConditions() {
        guard link.now - conditionsRead >= .ms(1000) else { return }
        conditionsRead = link.now
        let new = TestHooks.conditions ?? Conditions.read(isOnCall: calls?.isOnCall ?? false)
        if new.summary != conditions.summary {
            log?.append([LogRecord(.conditions, at: link.now, text: new.summary)])
        }
        if new != conditions { conditions = new }
    }

    /// Full brightness while the car depends on this phone, then the old value again.
    private func updateDisplay() {
        let isInFront = phase == .inFront
        UIApplication.shared.isIdleTimerDisabled = isInFront && screen.keepsAwake
        guard let display else { return }
        if isInFront, screen.holdsCar || [.unconfirmed, .stopping].contains(screen.look) {
            if userBrightness == nil { userBrightness = display.brightness }
            if display.brightness < 1 { display.brightness = 1 }
        } else if let old = userBrightness {
            display.brightness = old
            userBrightness = nil
        }
    }

    /// Wait until the log on the disk is complete, before a person shares it.
    func flushLog() { log?.flush() }
}

/// Tells when a phone call begins or ends.
private final class CallWatcher: NSObject, CXCallObserverDelegate {
    private let observer = CXCallObserver()
    private let changed: @MainActor @Sendable () -> Void

    init(changed: @escaping @MainActor @Sendable () -> Void) {
        self.changed = changed
        super.init()
        observer.setDelegate(self, queue: .main)
    }

    /// A phone that rings is not on a call yet. The operator can still press Stop.
    var isOnCall: Bool { observer.calls.contains { $0.hasConnected && !$0.hasEnded } }

    func callObserver(_ observer: CXCallObserver, callChanged call: CXCall) {
        MainActor.assumeIsolated { [changed] in changed() }
    }
}
