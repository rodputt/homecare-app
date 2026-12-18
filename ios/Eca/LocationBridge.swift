import CoreLocation
import WebKit

/// `navigator.geolocation` das páginas, atendido pelo iPhone. Assim a pessoa responde um aviso só (o do app)
/// e o check-in leva a posição. Em primeiro plano apenas; o segundo plano é do `ShiftTracker`.
final class LocationBridge: NSObject, CLLocationManagerDelegate {
    weak var webView: WKWebView?

    private let manager = CLLocationManager()
    private var pending: [Int] = []          // pedidos de uma leitura
    private var watches: Set<Int> = []       // watchPosition em andamento

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        manager.distanceFilter = 25
    }

    func handle(_ message: [String: Any]) {
        guard let id = message["id"] as? Int else { return }
        if message["clear"] as? Bool == true {
            watches.remove(id)
            if watches.isEmpty { manager.stopUpdatingLocation() }
            return
        }
        if message["watch"] as? Bool == true { watches.insert(id) } else { pending.append(id) }
        switch manager.authorizationStatus {
        case .notDetermined: manager.requestWhenInUseAuthorization()
        case .denied, .restricted: fail(code: 1, "Localização desligada para a Eça. Ligue em Ajustes.")
        default: begin()
        }
    }

    private func begin() {
        if !pending.isEmpty { manager.requestLocation() }
        if !watches.isEmpty { manager.startUpdatingLocation() }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard !pending.isEmpty || !watches.isEmpty else { return }
        switch manager.authorizationStatus {
        case .authorizedWhenInUse, .authorizedAlways: begin()
        case .denied, .restricted: fail(code: 1, "Localização desligada para a Eça. Ligue em Ajustes.")
        default: break
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let place = locations.last else { return }
        let value: [String: Any] = ["lat": place.coordinate.latitude, "lng": place.coordinate.longitude,
                                    "accuracy": place.horizontalAccuracy]
        let ids = pending + Array(watches)
        pending.removeAll()
        ids.forEach { send($0, position: value, error: nil) }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        if (error as? CLError)?.code == .locationUnknown { return }   // o iPhone ainda está procurando
        fail(code: 2, "Não foi possível achar sua posição.")
    }

    private func fail(code: Int, _ text: String) {
        let ids = pending + Array(watches)
        pending.removeAll()
        ids.forEach { send($0, position: nil, error: ["code": code, "message": text]) }
    }

    private func send(_ id: Int, position: [String: Any]?, error: [String: Any]?) {
        let args = [id, position ?? NSNull(), error ?? NSNull()] as [Any]
        guard let data = try? JSONSerialization.data(withJSONObject: args),
              let json = String(data: data, encoding: .utf8) else { return }
        webView?.evaluateJavaScript("window.__ecaGeo && window.__ecaGeo(...\(json))")
    }

    /// Troca o navigator.geolocation da página por este, antes de qualquer script do site rodar.
    static let script = """
    (() => {
      const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.ecaGeo;
      if (!h) return;
      let next = 1;
      const calls = {};
      const asPosition = (p) => ({ coords: { latitude: p.lat, longitude: p.lng, accuracy: p.accuracy,
        altitude: null, altitudeAccuracy: null, heading: null, speed: null }, timestamp: Date.now() });
      window.__ecaGeo = (id, pos, err) => {
        const c = calls[id];
        if (!c) return;
        if (!c.watch) { clearTimeout(c.timer); delete calls[id]; }
        if (pos) c.ok(asPosition(pos));
        else if (c.fail) c.fail({ code: err.code, message: err.message, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
      };
      const geo = {
        getCurrentPosition(ok, fail, opts) {
          const id = next++;
          calls[id] = { ok, fail, watch: false };
          if (opts && opts.timeout && opts.timeout !== Infinity) {
            calls[id].timer = setTimeout(() => window.__ecaGeo(id, null, { code: 3, message: "timeout" }), Math.max(opts.timeout, 15000));
          }
          h.postMessage({ id, watch: false });
        },
        watchPosition(ok, fail) {
          const id = next++;
          calls[id] = { ok, fail, watch: true };
          h.postMessage({ id, watch: true });
          return id;
        },
        clearWatch(id) { delete calls[id]; h.postMessage({ id, clear: true }); },
      };
      Object.defineProperty(navigator, "geolocation", { value: geo, configurable: true });
    })();
    """
}
