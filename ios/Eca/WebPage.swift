import SafariServices
import SwiftUI
import WebKit

/// O site inteiro numa web view, mais o que uma página não faz sozinha dentro de um app: localização pelo
/// iPhone, diálogos, arquivos, links que saem do site, tela sem conexão e puxar para atualizar.
final class WebPage: NSObject, ObservableObject {
    let webView: WKWebView
    weak var model: AppModel?

    @Published var isLoading = false
    @Published var progress: Double = 0
    @Published var failure: String?
    @Published var previewFile: URL?

    private var observers: [NSKeyValueObservation] = []
    private var downloads: [WKDownload: URL] = [:]
    private let geo = LocationBridge()

    var currentPath: String? { webView.url?.path }

    override init() {
        let configuration = WKWebViewConfiguration()
        configuration.applicationNameForUserAgent = "Mobile/15E148 " + AppConfig.agent
        configuration.websiteDataStore = .default()   // a sessão fica guardada entre aberturas do app
        configuration.allowsInlineMediaPlayback = true
        // A página pede a localização pelo app (sem o segundo aviso "o site quer sua localização").
        configuration.userContentController.addUserScript(
            WKUserScript(source: LocationBridge.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        webView = WKWebView(frame: .zero, configuration: configuration)
        super.init()

        let bridge = Bridge(self)
        webView.configuration.userContentController.add(bridge, name: "eca")
        webView.configuration.userContentController.add(bridge, name: "ecaGeo")
        geo.webView = webView
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.isOpaque = false
        webView.backgroundColor = UIColor(Look.ground)
        webView.scrollView.backgroundColor = UIColor(Look.ground)
        #if DEBUG
        if #available(iOS 16.4, *) { webView.isInspectable = true }
        #endif

        let refresh = UIRefreshControl()
        refresh.addTarget(self, action: #selector(pulledToRefresh), for: .valueChanged)
        webView.scrollView.refreshControl = refresh

        observers = [
            webView.observe(\.estimatedProgress, options: [.new]) { [weak self] view, _ in
                DispatchQueue.main.async { self?.progress = view.estimatedProgress }
            },
            webView.observe(\.isLoading, options: [.new]) { [weak self] view, _ in
                DispatchQueue.main.async { self?.isLoading = view.isLoading }
            },
        ]
    }

    func load(_ path: String) {
        failure = nil
        webView.load(URLRequest(url: AppConfig.url(path)))
    }

    func run(_ script: String) {
        webView.evaluateJavaScript(script)
    }

    func scrollToTop() {
        webView.scrollView.setContentOffset(CGPoint(x: 0, y: -webView.scrollView.adjustedContentInset.top), animated: true)
    }

    func retry() {
        failure = nil
        if let url = webView.url, AppConfig.isOurs(url) { webView.reload() } else { load("/") }
    }

    @objc private func pulledToRefresh() { retry() }

    fileprivate func handle(_ message: [String: Any]) {
        switch message["action"] as? String {
        case "page":
            model?.pageDidChange(path: message["path"] as? String ?? "", section: message["section"] as? String ?? "")
        case "plantao":
            model?.tracker.refresh()
        default:
            break
        }
    }

    fileprivate func handleGeo(_ message: [String: Any]) {
        geo.handle(message)
    }

    private func openOutside(_ url: URL) {
        if url.scheme == "http" || url.scheme == "https", let top = Screen.top {
            top.present(SFSafariViewController(url: url), animated: true)
        } else {
            UIApplication.shared.open(url)   // tel:, mailto:, whatsapp:
        }
    }

    private func present(_ alert: UIAlertController, otherwise: () -> Void) {
        // Sem tela para mostrar, responde já: o WebKit exige a resposta.
        if let top = Screen.top, !top.isBeingDismissed { top.present(alert, animated: true) } else { otherwise() }
    }
}

extension WebPage: WKNavigationDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if let frame = action.targetFrame, !frame.isMainFrame { return decisionHandler(.allow) }
        if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { return decisionHandler(.allow) }
        guard AppConfig.isOurs(url) else {
            decisionHandler(.cancel)
            openOutside(url)
            return
        }
        if action.targetFrame == nil {          // link que pede janela nova abre aqui mesmo
            decisionHandler(.cancel)
            webView.load(action.request)
            return
        }
        if action.shouldPerformDownload { return decisionHandler(.download) }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let attachment = (response.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") ?? false
        decisionHandler(response.canShowMIMEType && !attachment ? .allow : .download)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        webView.scrollView.refreshControl?.endRefreshing()
        failure = nil
        // Páginas sem a ponte (um erro do servidor, por exemplo) também contam como "começou".
        if let url = webView.url, AppConfig.isOurs(url) { model?.started = true }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed(error) }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }

    private func failed(_ error: Error) {
        webView.scrollView.refreshControl?.endRefreshing()
        let code = (error as NSError).code
        if code == NSURLErrorCancelled || code == 102 { return }   // cancelado de propósito ou virou download
        failure = "Não foi possível falar com a Eça. Confira sua conexão e tente de novo."
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }
}

/// Arquivos que o site entrega (a planilha da folha, por exemplo) abrem numa pré-visualização com Compartilhar.
extension WebPage: WKDownloadDelegate {
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent(suggestedFilename.isEmpty ? "arquivo" : suggestedFilename)
        downloads[download] = file
        completionHandler(file)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        previewFile = file
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads[download] = nil
    }
}

/// Os alert, confirm e prompt do site (o check-out pergunta antes, a contestação pede o motivo).
extension WebPage: WKUIDelegate {
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
        present(alert, otherwise: completionHandler)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Cancelar", style: .cancel) { _ in completionHandler(false) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
        present(alert) { completionHandler(false) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
        alert.addTextField { $0.text = defaultText }
        alert.addAction(UIAlertAction(title: "Cancelar", style: .cancel) { _ in completionHandler(nil) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { [weak alert] _ in
            completionHandler(alert?.textFields?.first?.text)
        })
        present(alert) { completionHandler(nil) }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if AppConfig.isOurs(url) { webView.load(navigationAction.request) } else { openOutside(url) }
        }
        return nil
    }
}

/// Mensagens das páginas do próprio site. O resto é ignorado.
private final class Bridge: NSObject, WKScriptMessageHandler {
    weak var page: WebPage?

    init(_ page: WebPage) { self.page = page }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame,
              let url = message.frameInfo.request.url, AppConfig.isOurs(url),
              let body = message.body as? [String: Any] else { return }
        if message.name == "ecaGeo" { page?.handleGeo(body) } else { page?.handle(body) }
    }
}

struct WebPageView: View {
    @ObservedObject var page: WebPage

    var body: some View {
        ZStack(alignment: .top) {
            WebContainer(webView: page.webView)
            if page.isLoading {
                ProgressView(value: page.progress).progressViewStyle(.linear).tint(Look.ink)
            }
            if let failure = page.failure {
                ProblemScreen(message: failure) { page.retry() }
            }
        }
        .background(Look.ground)
    }
}

private struct WebContainer: UIViewRepresentable {
    let webView: WKWebView

    func makeUIView(context: Context) -> WKWebView { webView }
    func updateUIView(_ view: WKWebView, context: Context) {}
}
