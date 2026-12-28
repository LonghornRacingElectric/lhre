import SwiftUI
import UIKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    /// iOS also starts the app here, with no scene, when somebody presses the
    /// Action Button. So the controller must work before there is a screen.
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?)
        -> Bool {
        EstopController.shared.start()
        return true
    }

    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: nil, sessionRole: session.role)
        configuration.delegateClass = SceneDelegate.self
        return configuration
    }
}

/// Two windows. The lower one has the screens. The upper one has only Stop, so
/// Stop stays in its place over every screen and over the share sheet of iOS.
final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    private var content: UIWindow?
    private var stop: UIWindow?
    private let controller = EstopController.shared

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let content = UIWindow(windowScene: scene)
        content.rootViewController = ContentController(rootView: RootView(controller: controller))
        content.makeKeyAndVisible()
        self.content = content

        let stop = StopWindow(windowScene: scene)
        stop.windowLevel = .alert + 1
        stop.rootViewController = StopController()
        stop.isHidden = false
        self.stop = stop
        controller.display = scene.screen
    }

    func sceneDidBecomeActive(_ scene: UIScene) { controller.phase = .inFront }
    func sceneWillResignActive(_ scene: UIScene) { controller.phase = .notInFront }
    func sceneDidEnterBackground(_ scene: UIScene) { controller.phase = .background }
    func sceneWillEnterForeground(_ scene: UIScene) { controller.phase = .notInFront }
}

/// Keeps every screen above the place of Stop.
private final class ContentController: UIHostingController<RootView> {
    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        guard let window = view.window else { return }
        let bottom = StopControl.height(in: window.bounds.size) - window.safeAreaInsets.bottom
        if additionalSafeAreaInsets.bottom != bottom { additionalSafeAreaInsets.bottom = bottom }
    }

    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .bottom }
    override var preferredStatusBarStyle: UIStatusBarStyle { statusBarStyle }

    /// UIKit runs this again when the state of the car changes.
    override func updateProperties() {
        super.updateProperties()
        _ = statusBarStyle
        setNeedsStatusBarAppearanceUpdate()
    }
}

/// Dark digits on orange and on the light field of another phone.
@MainActor private var statusBarStyle: UIStatusBarStyle {
    Field(EstopController.shared.screen).isLight ? .darkContent : .lightContent
}

private final class StopController: UIViewController {
    private let control = StopControl()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.addSubview(control)
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let height = StopControl.height(in: view.bounds.size)
        control.frame = CGRect(x: 0, y: view.bounds.height - height,
                               width: view.bounds.width, height: height)
    }

    /// Without this, iOS waits for a swipe from the edge before it gives the touch.
    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .bottom }
    override var preferredStatusBarStyle: UIStatusBarStyle { statusBarStyle }

    override func updateProperties() {
        super.updateProperties()
        _ = statusBarStyle
        setNeedsStatusBarAppearanceUpdate()
    }
}

/// Lets every touch outside Stop fall through to the window below.
private final class StopWindow: UIWindow {
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
        let view = super.hitTest(point, with: event)
        return view is StopControl ? view : nil
    }
}
