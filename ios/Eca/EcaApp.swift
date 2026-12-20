import QuickLook
import SwiftUI

@main
struct EcaApp: App {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .tint(Look.ink)
                .preferredColorScheme(.light)   // o site é preto no branco
                .onChange(of: phase) { _, now in if now == .active { model.becameActive() } }
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        ZStack {
            VStack(spacing: 0) {
                WebPageView(page: model.page)
                if !model.tabs.isEmpty { TabBar() }
            }
            .ignoresSafeArea(.keyboard)   // o teclado cobre as abas; a web view cuida do próprio espaço
            if !model.started && model.page.failure == nil {
                StartingView().transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.2), value: model.started)
        .animation(.easeOut(duration: 0.2), value: model.tabs.map(\.id))
        .quickLookPreview(Binding(get: { model.page.previewFile }, set: { model.page.previewFile = $0 }))
    }
}

/// A barra de abas nativa: as seções de quem está logado (cuidador ou família).
struct TabBar: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        HStack(spacing: 0) {
            ForEach(model.tabs) { tab in
                let on = model.selected == tab.id
                Button { model.choose(tab) } label: {
                    VStack(spacing: 3) {
                        Image(systemName: on ? tab.symbolOn : tab.symbol)
                            .symbolRenderingMode(.monochrome)
                            .font(.system(size: 20, weight: on ? .semibold : .regular))
                            .frame(height: 24)
                        Text(tab.title).font(.system(size: 10, weight: on ? .semibold : .medium)).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, minHeight: 49)
                    .foregroundStyle(on ? Look.ink : Look.muted)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(tab.title)
                .accessibilityAddTraits(on ? [.isSelected, .isButton] : .isButton)
            }
        }
        .padding(.horizontal, 8)
        .padding(.top, 4)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
    }
}

/// Enquanto a primeira página carrega.
struct StartingView: View {
    var body: some View {
        VStack(spacing: 24) {
            Image("Mark").resizable().frame(width: 72, height: 72).accessibilityLabel("Eça")
            ProgressView()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.white)
    }
}
