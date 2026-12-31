//! The files of the page. They are part of the program, so nothing is loaded from
//! anywhere else and no file can be missing.

use std::sync::LazyLock;

use axum::extract::Path;
use axum::http::header::{CACHE_CONTROL, CONTENT_TYPE, ETAG, IF_NONE_MATCH};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use sha2::{Digest, Sha256};

use crate::store::hex;

const HTML: &str = "text/html; charset=utf-8";
const CSS: &str = "text/css; charset=utf-8";
const JS: &str = "text/javascript; charset=utf-8";

struct File {
    name: &'static str,
    kind: &'static str,
    content: &'static [u8],
}

macro_rules! file {
    ($name:literal, $kind:expr, $path:literal) => {
        File {
            name: $name,
            kind: $kind,
            content: include_bytes!($path),
        }
    };
}

static FILES: &[File] = &[
    file!("index.html", HTML, "../page/index.html"),
    file!("page.css", CSS, "../page/page.css"),
    file!("app.js", JS, "../page/app.js"),
    file!("chat.js", JS, "../page/chat.js"),
    file!("dialogs.js", JS, "../page/dialogs.js"),
    file!("dom.js", JS, "../page/dom.js"),
    file!("read-aloud.js", JS, "../page/read-aloud.js"),
    file!("server.js", JS, "../page/server.js"),
    file!("words.js", JS, "../page/words.js"),
    file!("pictures.svg", "image/svg+xml", "../page/pictures.svg"),
    file!(
        "sunflower.png",
        "image/png",
        "../../api/static/dashboard/icon.png"
    ),
    file!(
        "roboto.ttf",
        "font/ttf",
        "../../api/static/fonts/Roboto-Variable.ttf"
    ),
];

/// Changes with every file, so a browser never mixes two versions of the page.
static VERSION: LazyLock<String> = LazyLock::new(|| {
    let mut all = Sha256::new();
    for file in FILES {
        all.update(file.content);
    }
    format!("\"{}\"", hex(&all.finalize()[..8]))
});

pub async fn page(headers: HeaderMap) -> Response {
    give("index.html", &headers)
}

pub async fn file(Path(name): Path<String>, headers: HeaderMap) -> Response {
    give(&name, &headers)
}

fn give(name: &str, headers: &HeaderMap) -> Response {
    let Some(file) = FILES.iter().find(|file| file.name == name) else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let kept = [(ETAG, VERSION.as_str()), (CACHE_CONTROL, "no-cache")];
    if headers
        .get(IF_NONE_MATCH)
        .is_some_and(|known| known.as_bytes() == VERSION.as_bytes())
    {
        return (StatusCode::NOT_MODIFIED, kept).into_response();
    }
    (kept, [(CONTENT_TYPE, file.kind)], file.content).into_response()
}
