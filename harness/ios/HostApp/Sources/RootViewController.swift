import UIKit

/// 宿主的最小界面。
///
/// 存在的理由不是"好看"，而是**给 UI 测试一个可读的面**：
///   · `ro.summary` —— 一行摘要（事件数 / adapter_init 数 / 同意态 / 首帧）；
///   · `ro.trace` —— 完整事件轨迹 JSON（UI 测试在同一次运行内直接读）；
///   · 五个按钮 —— 手动驱动同意 / 登录 / 登出 / 手动触发 / 空闲触发。
final class RootViewController: UIViewController {

    private let summaryLabel = UILabel()
    private let traceView = UITextView()
    private var refreshTimer: Timer?

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground

        summaryLabel.accessibilityIdentifier = "ro.summary"
        summaryLabel.numberOfLines = 0
        summaryLabel.font = .monospacedSystemFont(ofSize: 13, weight: .regular)

        traceView.accessibilityIdentifier = "ro.trace"
        traceView.isEditable = false
        traceView.font = .monospacedSystemFont(ofSize: 11, weight: .regular)

        let buttons = [
            makeButton("请求 ATT 授权", id: "ro.att", action: #selector(onAtt)),
            makeButton("登录", id: "ro.login", action: #selector(onLogin)),
            makeButton("登出", id: "ro.logout", action: #selector(onLogout)),
            makeButton("手动触发", id: "ro.manual", action: #selector(onManual)),
            makeButton("空闲触发", id: "ro.idle", action: #selector(onIdle)),
        ]

        let stack = UIStackView(arrangedSubviews: [summaryLabel] + buttons + [traceView])
        stack.axis = .vertical
        stack.spacing = 8
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 12),
            stack.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 12),
            stack.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -12),
            stack.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -12),
        ])

        refreshTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            self?.refresh()
        }
        refresh()
    }

    deinit {
        refreshTimer?.invalidate()
    }

    private func makeButton(_ title: String, id: String, action: Selector) -> UIButton {
        let button = UIButton(type: .system)
        button.setTitle(title, for: .normal)
        button.accessibilityIdentifier = id
        button.addTarget(self, action: action, for: .touchUpInside)
        return button
    }

    @objc private func onAtt() { RoHost.shared.requestTrackingAuthorization() }
    @objc private func onLogin() { RoHost.shared.setLoggedIn(true) }
    @objc private func onLogout() { RoHost.shared.setLoggedIn(false) }
    @objc private func onManual() { RoHost.shared.fireManual() }
    @objc private func onIdle() { RoHost.shared.fireIdle() }

    private func refresh() {
        summaryLabel.text = TraceLog.summary()
        traceView.text = TraceLog.json()
    }
}
