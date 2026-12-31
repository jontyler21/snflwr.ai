//! The whole program over real connections, with a stand-in for snflwr-api.

use std::net::SocketAddr;
use std::sync::Mutex;
use std::time::Duration;

use serde_json::{Value, json};
use tokio::net::TcpListener;
use tokio::sync::Notify;

use super::*;
use crate::store::tests::{empty, with_student};

const KEY: &str = "an-internal-key";

/// Answers like snflwr-api, and remembers what it was asked.
#[derive(Default)]
struct StandIn {
    asked: Mutex<Vec<(HeaderMap, Value)>>,
    /// The second part of an answer waits for this when the message says "slowly".
    go_on: Notify,
    got_one: Notify,
    left: Notify,
}

/// Tells when the connection that holds it is closed.
struct TellWhenDropped(Arc<StandIn>);

impl Drop for TellWhenDropped {
    fn drop(&mut self) {
        self.0.left.notify_one();
    }
}

async fn stand_in(
    State(api): State<Arc<StandIn>>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Response {
    let last = body["messages"]
        .as_array()
        .and_then(|all| all.last())
        .and_then(|message| message["content"].as_str())
        .unwrap_or_default()
        .to_owned();
    api.asked
        .lock()
        .expect("not poisoned")
        .push((headers, body.clone()));
    api.got_one.notify_one();
    let line = |text: &str, done: bool| {
        json!({"message": {"role": "assistant", "content": text}, "done": done}).to_string() + "\n"
    };
    if last == "break" {
        return StatusCode::BAD_GATEWAY.into_response();
    }
    if body["stream"] == json!(false) {
        let text = match last.strip_prefix("[snflwr.ai] Name this chat:") {
            Some(message) => json!({ "title": format!("About {message}") }).to_string(),
            None => format!("You wrote: {last}"),
        };
        return line(&text, true).into_response();
    }
    let slowly = last.contains("slowly");
    let first = line("What do you ", false);
    let second = line("know already?", true);
    let guard = TellWhenDropped(Arc::clone(&api));
    let parts = futures_util::stream::unfold(0, move |part| {
        let text = [first.clone(), second.clone()].get(part).cloned();
        let api = Arc::clone(&guard.0);
        async move {
            if part == 1 && slowly {
                api.go_on.notified().await;
            }
            text.map(|text| (Ok::<_, std::convert::Infallible>(text), part + 1))
        }
    });
    Body::from_stream(parts).into_response()
}

struct Browser {
    http: reqwest::Client,
    url: String,
    cookie: Option<String>,
}

impl Browser {
    async fn get(&self, path: &str) -> reqwest::Response {
        self.send(self.http.get(format!("{}{path}", self.url)))
            .await
    }

    fn posting(&self, path: &str, body: &Value) -> reqwest::RequestBuilder {
        self.http
            .post(format!("{}{path}", self.url))
            .header("Content-Type", "application/json")
            .header("Sec-Fetch-Site", "same-origin")
            .body(body.to_string())
    }

    async fn post(&self, path: &str, body: Value) -> reqwest::Response {
        self.send(self.posting(path, &body)).await
    }

    async fn send(&self, request: reqwest::RequestBuilder) -> reqwest::Response {
        let request = match &self.cookie {
            Some(cookie) => request.header("Cookie", cookie),
            None => request,
        };
        request.send().await.expect("an answer")
    }

    async fn sign_in(&mut self, name: &str) -> String {
        let form = json!({"name": name, "password": "Tiger cloud piano"});
        let response = self.post("/student/sign-in", form).await;
        assert_eq!(response.status(), 200);
        let cookie = response.headers()["set-cookie"]
            .to_str()
            .expect("text")
            .to_owned();
        self.cookie = cookie.split(';').next().map(str::to_owned);
        cookie
    }

    async fn say(&self, chat: Option<&str>, text: &str) -> Vec<Value> {
        let response = self
            .post("/student/messages", json!({"chat": chat, "text": text}))
            .await;
        assert_eq!(response.status(), 200);
        lines(&response.text().await.expect("the answer"))
    }
}

fn lines(text: &str) -> Vec<Value> {
    text.lines()
        .map(|line| serde_json::from_str(line).expect("JSON"))
        .collect()
}

async fn json_of(response: reqwest::Response) -> Value {
    assert_eq!(response.status(), 200);
    serde_json::from_str(&response.text().await.expect("text")).expect("JSON")
}

async fn listen(app: Router) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.expect("a port");
    let address = listener.local_addr().expect("an address");
    tokio::spawn(async move { axum::serve(listener, app).await });
    address
}

/// The program with two students, and the snflwr-api it talks to.
async fn running() -> (Browser, Arc<StandIn>) {
    let api = Arc::new(StandIn::default());
    let api_address = listen(
        Router::new()
            .route("/api/chat", post(stand_in))
            .with_state(Arc::clone(&api)),
    )
    .await;
    (page_for(&format!("http://{api_address}")).await, api)
}

async fn page_for(api_url: &str) -> Browser {
    let store = empty();
    with_student(&store, "maya", Layout::Young).await;
    with_student(&store, "leo", Layout::Teen).await;
    let config = Config {
        listen: ([127, 0, 0, 1], 0).into(),
        api_url: api_url.to_owned(),
        api_key: KEY.into(),
        secure_cookies: true,
    };
    let address = listen(app(&config, store, TaskTracker::new()).expect("the program")).await;
    Browser {
        http: reqwest::Client::new(),
        url: format!("http://{address}"),
        cookie: None,
    }
}

async fn soon<T>(what: impl Future<Output = T>) -> T {
    tokio::time::timeout(Duration::from_secs(10), what)
        .await
        .expect("it took too long")
}

#[tokio::test]
async fn a_student_asks_and_the_chat_is_kept() {
    let (mut browser, api) = running().await;
    let cookie = browser.sign_in("Maya ").await;
    assert!(cookie.starts_with("__Host-snflwr-student="));
    assert!(cookie.ends_with("; HttpOnly; SameSite=Strict; Secure"));

    let answer = browser.say(None, " Why is the sky blue? ").await;
    let chat = answer[0]["chat"].as_str().expect("an id").to_owned();
    assert_eq!(
        answer[1..],
        [
            json!({"text": "What do you "}),
            json!({"text": "know already?"}),
            json!({"title": "About Why is the sky blue?"}),
            json!({"done": true}),
        ]
    );
    let again = browser.say(Some(&chat), "It scatters light").await;
    assert_eq!(again.last(), Some(&json!({"done": true})));
    assert!(again.iter().all(|line| line.get("title").is_none()));

    let messages = json_of(browser.get(&format!("/student/chats/{chat}")).await).await;
    assert_eq!(messages.as_array().map(Vec::len), Some(4));
    assert_eq!(
        messages[1],
        json!({"role": "assistant", "text": "What do you know already?", "whole": true})
    );
    let list = json_of(browser.get("/student/chats").await).await;
    assert_eq!(list[0]["title"], "About Why is the sky blue?");

    let asked = api.asked.lock().expect("not poisoned");
    let (headers, body) = asked.last().expect("a question");
    assert_eq!(headers["authorization"], format!("Bearer {KEY}"));
    assert_eq!(headers["x-openwebui-user-id"], "snflwr-maya");
    assert_eq!(headers["x-openwebui-user-role"], "user");
    assert_eq!(headers["x-openwebui-chat-id"], chat);
    assert_eq!(
        body["messages"],
        json!([
            {"role": "user", "content": "Why is the sky blue?"},
            {"role": "assistant", "content": "What do you know already?"},
            {"role": "user", "content": "It scatters light"},
        ])
    );
}

#[tokio::test]
async fn a_message_is_heard_when_the_page_is_closed_at_once() {
    let (mut browser, api) = running().await;
    browser.sign_in("maya").await;
    let text = "slowly, my dad scares me";
    let request = browser
        .posting("/student/messages", &json!({"chat": null, "text": text}))
        .header("Cookie", browser.cookie.clone().expect("a cookie"));
    // The page has gone before any answer came.
    let sent = tokio::time::timeout(Duration::from_millis(1), request.send()).await;
    drop(sent);
    // Where the page was so quick that nothing was sent, there is nothing to hear.
    let list = json_of(browser.get("/student/chats").await).await;
    if list.as_array().is_some_and(Vec::is_empty) {
        drop(
            browser
                .posting("/student/messages", &json!({"chat": null, "text": text}))
                .header("Cookie", browser.cookie.clone().expect("a cookie"))
                .send()
                .await,
        );
    }
    soon(api.got_one.notified()).await;
    assert_eq!(
        api.asked.lock().expect("not poisoned")[0].1["messages"][0]["content"],
        text
    );
    // snflwr-api learns that nobody waits, and what was shown until then is kept.
    soon(api.left.notified()).await;
    let list = soon(async {
        loop {
            let list = json_of(browser.get("/student/chats").await).await;
            if list[0]["title"] != "New chat" {
                return list;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    })
    .await;
    let id = list[0]["id"].as_str().expect("an id");
    let messages = json_of(browser.get(&format!("/student/chats/{id}")).await).await;
    assert_eq!(
        messages[1],
        json!({"role": "assistant", "text": "What do you ", "whole": false})
    );
}

#[tokio::test]
async fn a_second_message_waits_for_the_answer() {
    let (mut browser, api) = running().await;
    browser.sign_in("maya").await;
    let chat = browser.say(None, "hi").await[0]["chat"].clone();
    let slow = browser
        .post("/student/messages", json!({"chat": chat, "text": "slowly"}))
        .await;
    let second = json!({"chat": chat, "text": "and?"});
    let refused = browser.post("/student/messages", second.clone()).await;
    assert_eq!(refused.status(), 409);
    api.go_on.notify_one();
    let answer = lines(&soon(slow.text()).await.expect("the answer"));
    assert_eq!(answer.last(), Some(&json!({"done": true})));
    // The chat is free once the program has let go of it, right after the last line.
    soon(async {
        while browser
            .post("/student/messages", second.clone())
            .await
            .status()
            == 409
        {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await;
}

#[tokio::test]
async fn without_an_answer_the_student_reads_where_help_is() {
    let nobody = TcpListener::bind("127.0.0.1:0").await.expect("a port");
    let address = nobody.local_addr().expect("an address");
    drop(nobody);
    let mut unreachable = page_for(&format!("http://{address}")).await;
    unreachable.sign_in("maya").await;
    let (mut failing, _api) = running().await;
    failing.sign_in("maya").await;
    for browser in [unreachable, failing] {
        let answer = browser.say(None, "break").await;
        assert_eq!(answer[1], json!({"failed": NO_ANSWER}));
        assert_eq!(answer.last(), Some(&json!({"done": true})));
        // The question stays, and no made-up answer is kept.
        let chat = answer[0]["chat"].as_str().expect("an id");
        let kept = json_of(browser.get(&format!("/student/chats/{chat}")).await).await;
        assert_eq!(
            kept,
            json!([{"role": "user", "text": "break", "whole": true}])
        );
    }
}

#[tokio::test]
async fn only_the_student_gets_in() {
    let (mut browser, _api) = running().await;
    for path in ["/student/me", "/student/chats", "/student/chats/x"] {
        assert_eq!(browser.get(path).await.status(), 401, "{path}");
    }
    let message = json!({"chat": null, "text": "hi"});
    for (path, body) in [
        ("/student/messages", message.clone()),
        ("/student/settings", json!({"set": "show"})),
    ] {
        assert_eq!(browser.post(path, body).await.status(), 401, "{path}");
    }

    browser.sign_in("maya").await;
    let chat = browser.say(None, "hi").await[0]["chat"].clone();
    let mayas = browser.cookie.clone();
    browser.cookie = None;
    browser.sign_in("leo").await;
    let path = format!("/student/chats/{}", chat.as_str().expect("an id"));
    assert_eq!(browser.get(&path).await.status(), 404);
    let into_hers = json!({"chat": chat, "text": "hi"});
    let refused = browser.post("/student/messages", into_hers).await;
    assert_eq!(refused.status(), 404);

    browser.cookie = mayas;
    assert_eq!(browser.get(&path).await.status(), 200);
    let out = browser.post("/student/sign-out", json!({})).await;
    assert_eq!(out.status(), 204);
    assert_eq!(browser.get(&path).await.status(), 401);
}

#[tokio::test]
async fn another_website_cannot_write() {
    let (mut browser, api) = running().await;
    browser.sign_in("maya").await;
    let body = json!({"chat": null, "text": "hi"}).to_string();
    let post = || {
        browser
            .http
            .post(format!("{}/student/messages", browser.url))
            .header("Content-Type", "application/json")
            .body(body.clone())
    };
    let host = browser.url.trim_start_matches("http://").to_owned();
    for (request, allowed) in [
        (post(), false),
        (post().header("Sec-Fetch-Site", "cross-site"), false),
        (post().header("Sec-Fetch-Site", "same-site"), false),
        (post().header("Origin", "https://evil.example"), false),
        (post().header("Origin", "null"), false),
        (post().header("Origin", format!("http://{host}")), true),
    ] {
        let status = browser.send(request).await.status();
        assert_eq!(status == 200, allowed, "{status}");
    }
    // Only the last one, from the page itself, came through.
    soon(api.got_one.notified()).await;
}

#[tokio::test]
async fn passwords_cannot_be_guessed_without_end() {
    let (browser, _api) = running().await;
    let form = |name: &str| json!({"name": name, "password": "wrong password"});
    let mut answers = Vec::new();
    for _ in 0..16 {
        answers.push(
            browser
                .post("/student/sign-in", form("maya"))
                .await
                .status()
                .as_u16(),
        );
    }
    assert_eq!(answers[..15], [403; 15]);
    assert_eq!(answers[15], 429);
    // The answer doesn't tell whether there is such a student.
    assert_eq!(
        browser
            .post("/student/sign-in", form("nobody"))
            .await
            .status(),
        403
    );
}

#[tokio::test]
async fn settings_are_only_ever_our_own_words() {
    let (mut browser, api) = running().await;
    browser.sign_in("maya").await;
    for (setting, words) in [
        (json!({"set": "show"}), "my settings"),
        (json!({"set": "limit", "minutes": 30}), "my limit 30"),
        (json!({"set": "limit", "minutes": null}), "my limit off"),
        (json!({"set": "breaks", "minutes": 20}), "my breaks 20"),
        (json!({"set": "memory", "on": false}), "my memory off"),
        (json!({"set": "fresh"}), "start fresh"),
    ] {
        let said = json_of(browser.post("/student/settings", setting).await).await;
        assert_eq!(said, json!({"text": format!("You wrote: {words}")}));
    }
    let before = api.asked.lock().expect("not poisoned").len();
    for setting in [
        json!({"set": "limit", "minutes": 0}),
        json!({"set": "limit", "minutes": "30 and my dad hits me"}),
        json!({"set": "my dad hits me"}),
        json!({"set": "limit", "minutes": 30, "text": "my dad hits me"}),
    ] {
        let status = browser.post("/student/settings", setting).await.status();
        assert!(status.is_client_error());
    }
    assert_eq!(api.asked.lock().expect("not poisoned").len(), before);
    assert!(json_of(browser.get("/student/chats").await).await == json!([]));
}

#[tokio::test]
async fn the_page_loads_only_from_here() {
    let (browser, _api) = running().await;
    let page = browser.get("/").await;
    let policy = page.headers()["content-security-policy"]
        .to_str()
        .expect("text");
    assert!(policy.starts_with("default-src 'none'; script-src 'self';"));
    assert!(!policy.contains("unsafe") && !policy.contains("http"));
    let html = page.text().await.expect("the page");
    let mut files: Vec<String> = html
        .split('"')
        .filter(|part| part.starts_with("/page/"))
        .map(str::to_owned)
        .collect();
    assert!(!html.contains("://"));
    // Every file that a file of the page names is there.
    while let Some(file) = files.pop() {
        let answer = browser.get(&file).await;
        assert_eq!(answer.status(), 200, "{file}");
        if file.ends_with(".js") {
            let script = answer.text().await.expect("a script");
            for other in script.split("from './").skip(1) {
                let name = other.split('\'').next().expect("a name");
                assert_eq!(browser.get(&format!("/page/{name}")).await.status(), 200);
            }
        }
    }
    assert_eq!(browser.get("/page/secrets").await.status(), 404);
    assert_eq!(browser.get("/health").await.status(), 200);
}

/// What the page and snflwr-api both say has to stay the same in both.
#[test]
fn the_words_are_those_of_snflwr_api() {
    let api = concat!(env!("CARGO_MANIFEST_DIR"), "/..");
    let read = |path: &str| std::fs::read_to_string(format!("{api}/{path}")).expect(path);
    // Python and JavaScript both write a long text as several joined ones.
    let joined = |source: String, quote: char| {
        let mut text = String::new();
        for (at, part) in source.split(quote).enumerate() {
            let glue = part.trim_matches(|c: char| c.is_whitespace() || c == '+');
            if at % 2 == 1 || !glue.is_empty() {
                text.push_str(part);
            }
        }
        text
    };
    let help = "If something is worrying you or you don't feel safe, tell a grown-up you \
                trust, or call or text 988 any time.";
    assert!(joined(read("core/proxy_messages.py"), '"').contains(help));
    assert!(NO_ANSWER.ends_with(help));
    let script = read("student-page/page/server.js");
    let (_, message) = script
        .split_once("const NOT_REACHED =")
        .expect("the message");
    let (message, _) = message.split_once(';').expect("its end");
    let script = joined(message.to_owned(), '\'').replace('’', "'");
    assert!(script.contains(help));

    let ideas = read("student-page/page/chat.js");
    let ours = read("scripts/owui_connect.py");
    let (young, _) = ideas.split_once("const IDEAS_TEEN").expect("two lists");
    let first_questions: Vec<&str> = young
        .lines()
        .filter_map(|line| line.trim().strip_prefix("text: '"))
        .filter_map(|line| line.strip_suffix("',"))
        .collect();
    assert_eq!(first_questions.len(), 6);
    for question in first_questions {
        assert!(ours.contains(question), "{question}");
    }

    let replies = read("safety/disclosure_response.py");
    let window = read("student-page/page/dialogs.js");
    for line in [
        "988 (the Suicide & Crisis Lifeline",
        "1-800-422-4453 (Childhelp), or text GO to that number",
        "HOME to 741741 (Crisis Text Line)",
        "The help is free, and someone is there day and night.",
    ] {
        assert!(replies.contains(line) && window.contains(line), "{line}");
    }
    assert!(read("api/routes/ollama_proxy/chat_title.py").contains("[snflwr.ai] Name this chat:"));
}
