import Combine
import SwiftUI
import UIKit

/// Quem está usando o app (pela página que o site abriu) e qual aba está na frente.
final class AppModel: ObservableObject {
    /// Cada papel tem as suas abas. A equipe usa o painel, que já tem o próprio menu.
    enum Role: String { case signedOut, caregiver, family, staff }

    struct Tab: Identifiable, Equatable, Codable {
        let id: String
        let title: String
        let symbol: String
        let symbolOn: String    // o símbolo da aba escolhida (nem todo símbolo tem versão .fill)
        let path: String        // "/pagina#/secao"
        let also: [String]      // outras páginas em que a aba fica marcada

        var page: String { path.components(separatedBy: "#/")[0] }
        var section: String? { path.contains("#/") ? path.components(separatedBy: "#/")[1] : nil }

        init(id: String, title: String, symbol: String, symbolOn: String, path: String, also: [String] = []) {
            (self.id, self.title, self.symbol, self.symbolOn, self.path, self.also) = (id, title, symbol, symbolOn, path, also)
        }

        /// Uma aba como o site manda (tabs_for em homecare/nativo.py). Só aceita caminhos do próprio site.
        init?(_ json: [String: Any]) {
            guard let id = json["id"] as? String, let title = json["title"] as? String, !title.isEmpty,
                  let path = json["path"] as? String,
                  path.range(of: "^/([A-Za-z0-9_-][A-Za-z0-9/_-]*)?(#/[A-Za-z0-9/_-]+)?$", options: .regularExpression) != nil
            else { return nil }
            let symbol = Self.known(json["sf"] as? String) ?? "circle"
            self.init(id: id, title: title, symbol: symbol, symbolOn: Self.known(json["sf_on"] as? String) ?? symbol,
                      path: path, also: json["also"] as? [String] ?? [])
        }

        /// Um símbolo que este iPhone não tem deixaria a aba sem ícone.
        private static func known(_ name: String?) -> String? { name.flatMap { UIImage(systemName: $0) == nil ? nil : $0 } }
    }

    /// Reserva para a primeira abertura e para quando o site não responde. As abas de verdade vêm de GET /app/abas.
    static let builtIn: [Role: [Tab]] = [
        .caregiver: [
            Tab(id: "hoje", title: "Hoje", symbol: "sun.max", symbolOn: "sun.max.fill", path: "/app#/hoje"),
            Tab(id: "agenda", title: "Agenda", symbol: "calendar", symbolOn: "calendar", path: "/app#/agenda"),
            Tab(id: "extrato", title: "Ganhos", symbol: "brazilianrealsign.circle", symbolOn: "brazilianrealsign.circle.fill", path: "/app#/extrato"),
            Tab(id: "perfil", title: "Perfil", symbol: "person.crop.circle", symbolOn: "person.crop.circle.fill", path: "/app#/perfil", also: ["/conta"]),
        ],
        .family: [
            Tab(id: "hoje", title: "Hoje", symbol: "house", symbolOn: "house.fill", path: "/familia#/hoje"),
            Tab(id: "idoso", title: "Perfil", symbol: "heart", symbolOn: "heart.fill", path: "/familia#/idoso"),
            Tab(id: "equipe", title: "Equipe", symbol: "person.2", symbolOn: "person.2.fill", path: "/familia#/equipe"),
            Tab(id: "pagamentos", title: "Pagar", symbol: "creditcard", symbolOn: "creditcard.fill", path: "/familia#/pagamentos"),
        ],
    ]
    private static let cacheKey = "abas"

    @Published var role: Role = .signedOut
    @Published var tabs: [Tab] = []
    @Published var selected: String = ""
    @Published var started = false

    let page: WebPage
    let tracker = ShiftTracker()
    private var pageChanges: AnyCancellable?
    private var place = (path: "", section: "")
    private var asked = 0

    init() {
        page = WebPage()
        page.model = self
        // A tela raiz observa só o modelo: repassa as mudanças da página (falha de conexão, arquivo baixado).
        pageChanges = page.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        page.load("/")
    }

    /// Troca de conta: guarda o papel, mostra a última lista conhecida e pede a atual ao site.
    private func enter(_ new: Role) {
        if new == .signedOut { UserDefaults.standard.removeObject(forKey: Self.cacheKey) }   // traz o nome do idoso
        guard new != role else { return }
        role = new
        asked += 1                       // uma resposta da conta anterior não vale mais
        tabs = cached(new) ?? Self.builtIn[new] ?? []
        loadTabs()
    }

    private func cached(_ role: Role) -> [Tab]? {
        guard let data = UserDefaults.standard.data(forKey: Self.cacheKey),
              let saved = try? JSONDecoder().decode([String: [Tab]].self, from: data) else { return nil }
        return saved[role.rawValue]
    }

    private func loadTabs() {
        guard role == .caregiver || role == .family else { return }
        asked += 1
        let (ticket, wanted) = (asked, role)
        ShiftTracker.request("GET", "/app/abas") { [weak self] status, json in
            guard let self, self.asked == ticket, status == 200, json?["role"] as? String == wanted.rawValue,
                  let list = json?["tabs"] as? [[String: Any]] else { return }
            let new = list.prefix(5).compactMap(Tab.init)
            guard !new.isEmpty, Set(new.map(\.id)).count == new.count else { return }
            if let data = try? JSONEncoder().encode([wanted.rawValue: new]) { UserDefaults.standard.set(data, forKey: Self.cacheKey) }
            guard new != self.tabs else { return }
            self.tabs = new
            self.mark(self.place.path, self.place.section)
        }
    }

    /// Marca a aba da página atual. Uma seção sem aba (a entrevista) conta como a primeira aba da página.
    private func mark(_ path: String, _ section: String) {
        place = (path, section)
        let tab = tabs.first { $0.page == path && $0.section == (section.isEmpty ? nil : section) }
            ?? tabs.first { $0.page == path } ?? tabs.first { $0.also.contains(path) }
        selected = tab?.id ?? ""
    }

    /// O site contou em que página está (static/js/nativo.js, mensagem "page").
    func pageDidChange(path: String, section: String) {
        started = true
        switch path {
        case "/app":
            enter(.caregiver)
            tracker.refresh()
        case "/familia":
            enter(.family)
        case "/painel":
            enter(.staff)
        case "/entrar":
            enter(.signedOut)
            tracker.stop()
        default:
            if path.hasPrefix("/convite") { enter(.signedOut); tracker.stop() }
            // /conta, /privacidade, /termos, /suporte: as abas continuam as de quem está logado.
        }
        mark(path, section)
    }

    func choose(_ tab: Tab) {
        selected = tab.id
        if page.currentPath != tab.page {
            page.load(tab.path)
        } else if let section = tab.section {
            page.run("window.ecaSection && window.ecaSection('\(section)')")
        } else {
            page.scrollToTop()
        }
    }

    /// O app voltou para a frente: confere se ainda há plantão em andamento.
    func becameActive() {
        if role == .caregiver { tracker.refresh() }
        loadTabs()
    }
}
