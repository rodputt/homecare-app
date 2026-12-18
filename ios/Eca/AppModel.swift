import Combine
import SwiftUI

/// Quem está usando o app (pela página que o site abriu) e qual aba está na frente.
final class AppModel: ObservableObject {
    /// Cada papel tem as suas abas. A equipe usa o painel, que já tem o próprio menu.
    enum Role { case signedOut, caregiver, family, staff }

    struct Tab: Identifiable, Equatable {
        let id: String          // seção do app do cuidador (#/hoje) ou caminho da página
        let title: String
        let symbol: String
        let symbolOn: String    // o símbolo da aba escolhida (nem todo símbolo tem versão .fill)
        let path: String        // onde abrir quando a página atual é outra
    }

    static let caregiverTabs = [
        Tab(id: "hoje", title: "Hoje", symbol: "sun.max", symbolOn: "sun.max.fill", path: "/app#/hoje"),
        Tab(id: "agenda", title: "Agenda", symbol: "calendar", symbolOn: "calendar", path: "/app#/agenda"),
        Tab(id: "extrato", title: "Ganhos", symbol: "brazilianrealsign.circle", symbolOn: "brazilianrealsign.circle.fill", path: "/app#/extrato"),
        Tab(id: "perfil", title: "Perfil", symbol: "person.crop.circle", symbolOn: "person.crop.circle.fill", path: "/app#/perfil"),
    ]
    static let familyTabs = [
        Tab(id: "familia", title: "Hoje", symbol: "house", symbolOn: "house.fill", path: "/familia"),
        Tab(id: "conta", title: "Conta", symbol: "person.crop.circle", symbolOn: "person.crop.circle.fill", path: "/conta"),
    ]

    @Published var role: Role = .signedOut
    @Published var selected: String = "hoje"
    @Published var started = false

    let page: WebPage
    let tracker = ShiftTracker()
    private var pageChanges: AnyCancellable?

    init() {
        page = WebPage()
        page.model = self
        // A tela raiz observa só o modelo: repassa as mudanças da página (falha de conexão, arquivo baixado).
        pageChanges = page.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        page.load("/")
    }

    var tabs: [Tab] {
        switch role {
        case .caregiver: return Self.caregiverTabs
        case .family: return Self.familyTabs
        case .staff, .signedOut: return []
        }
    }

    /// O site contou em que página está (static/js/nativo.js, mensagem "page").
    func pageDidChange(path: String, section: String) {
        started = true
        switch path {
        case "/app":
            role = .caregiver
            selected = Self.caregiverTabs.contains { $0.id == section } ? section : "hoje"
            tracker.refresh()
        case "/familia":
            role = .family
            selected = "familia"
        case "/painel":
            role = .staff
        case "/entrar", "/convite":
            role = .signedOut
            tracker.stop()
        default:
            if path.hasPrefix("/convite") { role = .signedOut }
            // /conta, /privacidade, /termos, /suporte: as abas continuam as de quem está logado.
            if path == "/conta" { selected = role == .family ? "conta" : "perfil" }
        }
    }

    func choose(_ tab: Tab) {
        selected = tab.id
        if role == .caregiver, page.currentPath == "/app" {
            page.run("window.ecaSection && window.ecaSection('\(tab.id)')")
        } else if page.currentPath == tab.path {
            page.scrollToTop()
        } else {
            page.load(tab.path)
        }
    }

    /// O app voltou para a frente: confere se ainda há plantão em andamento.
    func becameActive() {
        if role == .caregiver { tracker.refresh() }
    }
}
