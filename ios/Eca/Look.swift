import SwiftUI

/// As cores das telas próprias do app, as mesmas do site (homecare/static/brand/tokens.json):
/// padrão do I'm AFK (19/12/2026), página branca e cápsula preta; azul só na marca.
enum Look {
    static let ink = Color(red: 0x1A / 255, green: 0x1A / 255, blue: 0x1A / 255)
    static let muted = Color(red: 0x5C / 255, green: 0x5C / 255, blue: 0x5C / 255)
    static let ground = Color.white
    static let accent = Color(red: 0x1F / 255, green: 0x4F / 255, blue: 0xC8 / 255)
}

/// A tela inteira quando a página não carrega: o que houve e como tentar de novo.
struct ProblemScreen: View {
    let message: String
    let retry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            Image("Mark").resizable().frame(width: 44, height: 44).accessibilityHidden(true)
            Text(message)
                .font(.system(.title3, weight: .medium))
                .fixedSize(horizontal: false, vertical: true)
            Button(action: retry) {
                Text("Tentar de novo")
                    .font(.system(.body, weight: .semibold))
                    .frame(maxWidth: .infinity, minHeight: 54)
                    .foregroundStyle(.white)
                    .background(Look.ink, in: Capsule())
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .foregroundStyle(Look.ink)
        .background(Color.white)
    }
}
