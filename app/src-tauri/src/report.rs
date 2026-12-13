//! The `report` window that prints the exported HTML report. It is a plain page: it can navigate nowhere but to the one
//! report file it was opened for, and it prints once, on that file's first load.

use std::sync::Mutex;

use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use url::Url;

/// The `file://` URL of an absolute report path.
pub fn report_url(path: &str) -> Result<Url, String> {
    Url::from_file_path(path).map_err(|_| "report path must be absolute".to_string())
}

fn without_fragment(u: &Url) -> Url {
    let mut u = u.clone();
    u.set_fragment(None);
    u
}

#[derive(Default)]
struct Guarded {
    allowed: Option<Url>,
    printed: bool,
}

/// What the report window may load and when it prints. Shared by the window's navigation and page-load handlers.
#[derive(Default)]
pub struct ReportGuard(Mutex<Guarded>);

impl ReportGuard {
    /// Allows exactly `url` from now on and re-arms the print.
    pub fn allow(&self, url: Url) {
        if let Ok(mut g) = self.0.lock() { *g = Guarded { allowed: Some(without_fragment(&url)), printed: false } }
    }

    /// Whether the window may navigate to `url`: only the report file itself (a fragment is the same page).
    pub fn permits(&self, url: &Url) -> bool {
        self.0.lock().ok().and_then(|g| g.allowed.clone()).is_some_and(|a| a == without_fragment(url))
    }

    /// True once per allowed report: when that report has loaded and has not been printed yet.
    pub fn take_print(&self, loaded: &Url) -> bool {
        let Ok(mut g) = self.0.lock() else { return false };
        if g.printed || g.allowed.as_ref() != Some(&without_fragment(loaded)) { return false }
        g.printed = true;
        true
    }
}

/// Opens the exported HTML report in its own `report` window and prints it: the print dialog's "Save as PDF" printer
/// gives the PDF. The window has no capabilities.
#[tauri::command]
pub async fn print_report(app: AppHandle, guard: tauri::State<'_, std::sync::Arc<ReportGuard>>, path: String) -> Result<(), String> {
    let url = report_url(&path)?;
    guard.allow(url.clone());
    if let Some(w) = app.get_webview_window("report") {
        w.navigate(url).map_err(|e| e.to_string())?;
        return w.set_focus().map_err(|e| e.to_string());
    }
    let (nav, load) = (guard.inner().clone(), guard.inner().clone());
    WebviewWindowBuilder::new(&app, "report", WebviewUrl::External(url))
        .title("CopperEM report")
        .inner_size(960.0, 1100.0)
        .on_navigation(move |u| nav.permits(u))
        .on_page_load(move |w, payload| {
            if payload.event() == PageLoadEvent::Finished && load.take_print(payload.url()) {
                let _ = w.eval("window.print()");
            }
        })
        .build()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use url::Url;

    fn u(s: &str) -> Url { Url::parse(s).unwrap() }

    #[test]
    fn only_the_one_report_url_may_be_navigated_to() {
        let g = ReportGuard::default();
        assert!(!g.permits(&u("file:///o/r.html")), "nothing is allowed before a report is set");
        g.allow(u("file:///o/r.html"));
        assert!(g.permits(&u("file:///o/r.html")));
        assert!(g.permits(&u("file:///o/r.html#section")), "a fragment is the same page");
        assert!(!g.permits(&u("file:///etc/passwd")));
        assert!(!g.permits(&u("file:///o/other.html")));
        assert!(!g.permits(&u("https://example.com/")));
        assert!(!g.permits(&u("about:blank")));
    }

    #[test]
    fn the_report_is_printed_on_its_first_load_only() {
        let g = ReportGuard::default();
        g.allow(u("file:///o/r.html"));
        assert!(!g.take_print(&u("about:blank")), "only the report page prints");
        assert!(g.take_print(&u("file:///o/r.html")));
        assert!(!g.take_print(&u("file:///o/r.html")), "a reload or an in-page load does not print again");
        // a new export of the same file, or another one, prints once more
        g.allow(u("file:///o/r2.html"));
        assert!(g.take_print(&u("file:///o/r2.html")));
        assert!(!g.take_print(&u("file:///o/r2.html")));
    }

    #[test]
    fn urls_come_from_absolute_paths_only() {
        assert!(report_url("relative/r.html").is_err());
        assert!(report_url("").is_err());
        #[cfg(unix)]
        assert_eq!(report_url("/o/r.html").unwrap(), u("file:///o/r.html"));
    }
}
