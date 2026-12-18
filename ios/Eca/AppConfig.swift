import UIKit

/// Para onde o app aponta e como ele se apresenta ao site.
enum AppConfig {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0"
    }

    /// O site procura `EcaApp-iOS` no User-Agent para esconder a própria barra de abas (homecare/nativo.py).
    static var agent: String { "EcaApp-iOS/\(version)" }

    /// Ajuste `ECA_BASE_URL` no projeto. Hoje é o endereço do Heroku; quando houver domínio, troque aqui
    /// e gere um build novo (o endereço do Heroku continua funcionando para quem tem a versão anterior).
    static let baseURL: URL = {
        let text = Bundle.main.object(forInfoDictionaryKey: "EcaBaseURL") as? String ?? ""
        if let url = URL(string: text), url.host != nil { return url }
        return URL(string: "https://eca-homecare-24ce7dd6a7a4.herokuapp.com")!
    }()

    static func url(_ path: String) -> URL {
        URL(string: path, relativeTo: baseURL)?.absoluteURL ?? baseURL
    }

    static func isOurs(_ url: URL) -> Bool {
        url.host == baseURL.host && url.port == baseURL.port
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
