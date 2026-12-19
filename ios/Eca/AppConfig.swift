import UIKit

/// Para onde o app aponta e como ele se apresenta ao site.
enum AppConfig {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0"
    }

    /// O site procura `EcaApp-iOS` no User-Agent para esconder a própria barra de abas (homecare/nativo.py).
    static var agent: String { "EcaApp-iOS/\(version)" }

    /// Ajuste `ECA_BASE_URL` no projeto (hoje https://somoseca.com). Trocar o endereço pede um build novo.
    static let baseURL: URL = {
        let text = Bundle.main.object(forInfoDictionaryKey: "EcaBaseURL") as? String ?? ""
        if let url = URL(string: text), url.host != nil { return url }
        return URL(string: "https://somoseca.com")!
    }()

    static func url(_ path: String) -> URL {
        URL(string: path, relativeTo: baseURL)?.absoluteURL ?? baseURL
    }

    /// O site e o mesmo endereço com ou sem "www." (o domínio pode redirecionar de um para o outro).
    static func isOurs(_ url: URL) -> Bool {
        func bare(_ host: String?) -> String? { host.map { $0.hasPrefix("www.") ? String($0.dropFirst(4)) : $0 } }
        return bare(url.host) == bare(baseURL.host) && url.port == baseURL.port
    }
}

enum Screen {
    static var window: UIWindow? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        return scene?.keyWindow ?? scene?.windows.first
    }

    static var top: UIViewController? {
        var controller = window?.rootViewController
        while let presented = controller?.presentedViewController { controller = presented }
        return controller
    }
}
