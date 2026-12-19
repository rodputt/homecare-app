import CoreLocation
import UIKit
import WebKit

/// Localização em segundo plano, só durante um plantão em andamento (do check-in ao check-out).
///
/// Por que o app nativo existe: pelo navegador a posição só sai com a página aberta. Aqui, enquanto
/// `/api/v1/my/today` disser que o plantão está `in_progress`, o iPhone continua mandando a posição para
/// `/api/v1/my/location` com o app em segundo plano, com o indicador azul de localização visível.
/// Basta a permissão "Durante o uso": a sessão de atividade em segundo plano (iOS 17) a mantém valendo.
/// Fora do plantão o app não usa a localização em segundo plano.
final class ShiftTracker: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var backgroundSession: AnyObject?          // CLBackgroundActivitySession
    private var lastSent: CLLocation?
    private var lastSentAt = Date.distantPast
    private var lastChecked = Date.distantPast
    private(set) var tracking = false

    /// Manda a posição a cada 5 minutos ou quando a pessoa anda 300 m, o mesmo ritmo do site.
    private let minInterval: TimeInterval = 5 * 60
    private let minDistance: CLLocationDistance = 300
    /// Confere o plantão de novo a cada 20 minutos (o check-out pode ter sido feito pelo WhatsApp).
    private let recheck: TimeInterval = 20 * 60

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        manager.distanceFilter = 100
        manager.activityType = .otherNavigation
        manager.pausesLocationUpdatesAutomatically = false
        manager.showsBackgroundLocationIndicator = true
    }

    /// Pergunta ao site se há plantão em andamento e liga ou desliga o envio.
    func refresh() {
        lastChecked = Date()
        Self.request("GET", "/api/v1/my/today") { [weak self] status, json in
            guard let self else { return }
            if status == 401 { return self.stop() }
            guard status == 200 else { return }   // sem conexão: mantém como está
            let current = json?["current"] as? [String: Any]
            if current?["status"] as? String == "in_progress" { self.start() } else { self.stop() }
        }
    }

    func start() {
        guard !tracking else { return }
        switch manager.authorizationStatus {
        case .denied, .restricted: return
        case .notDetermined: manager.requestWhenInUseAuthorization()
        default: break
        }
        tracking = true
        manager.allowsBackgroundLocationUpdates = true
        if #available(iOS 17.0, *) { backgroundSession = CLBackgroundActivitySession() }
        manager.startUpdatingLocation()
    }

    func stop() {
        guard tracking else { return }
        tracking = false
        manager.stopUpdatingLocation()
        manager.allowsBackgroundLocationUpdates = false
        if #available(iOS 17.0, *) { (backgroundSession as? CLBackgroundActivitySession)?.invalidate() }
        backgroundSession = nil
        lastSent = nil
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        if tracking, [.denied, .restricted].contains(manager.authorizationStatus) { stop() }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard tracking, let here = locations.last, here.horizontalAccuracy >= 0, here.horizontalAccuracy < 1000 else { return }
        if Date().timeIntervalSince(lastChecked) > recheck { refresh() }
        let moved = lastSent.map { here.distance(from: $0) > minDistance } ?? true
        guard moved || Date().timeIntervalSince(lastSentAt) > minInterval else { return }
        lastSent = here
        lastSentAt = Date()
        let task = UIApplication.shared.beginBackgroundTask(withName: "eca.location")
        Self.request("POST", "/api/v1/my/location", body: [
            "lat": here.coordinate.latitude, "lng": here.coordinate.longitude,
            "accuracy": Int(here.horizontalAccuracy.rounded()),
            "shift": true,   // só o plantão: não liga o compartilhamento do Perfil
        ]) { [weak self] status, _ in
            if status == 401 || status == 403 { self?.stop() }
            UIApplication.shared.endBackgroundTask(task)
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}

    /// Uma chamada à API com a sessão da web view (o mesmo cookie de quem está logado).
    /// Sem cabeçalho Origin e com JSON, como o csrf_guard do site aceita.
    static func request(_ method: String, _ path: String, body: [String: Any]? = nil,
                        done: @escaping (Int, [String: Any]?) -> Void) {
        WKWebsiteDataStore.default().httpCookieStore.getAllCookies { cookies in
            var request = URLRequest(url: AppConfig.url(path))
            request.httpMethod = method
            request.timeoutInterval = 20
            request.httpShouldHandleCookies = false
            let ours = cookies.filter { AppConfig.baseURL.host?.hasSuffix($0.domain.trimmingCharacters(in: ["."])) ?? false }
            HTTPCookie.requestHeaderFields(with: ours).forEach { request.setValue($1, forHTTPHeaderField: $0) }
            request.setValue(AppConfig.agent, forHTTPHeaderField: "User-Agent")
            request.setValue("application/json", forHTTPHeaderField: "Accept")
            if let body {
                request.setValue("application/json", forHTTPHeaderField: "Content-Type")
                request.httpBody = try? JSONSerialization.data(withJSONObject: body)
            }
            URLSession.shared.dataTask(with: request) { data, response, _ in
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                let json = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
                DispatchQueue.main.async { done(status, json) }
            }.resume()
        }
    }
}
