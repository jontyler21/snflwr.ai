//! The page on which a student talks with the snflwr.ai tutor.
//!
//! This program shows the page, signs students in and keeps their chats. It answers nothing
//! itself: every message goes to snflwr-api, which checks it, asks the tutor, checks the
//! answer and decides who is told. README.md says how the parts fit together.

mod answers;
mod assets;
mod attempts;
mod config;
mod passwords;
mod sealed;
mod store;
mod tutor;
mod web;

use std::io::Read;
use std::process::ExitCode;

use clap::{Parser, Subcommand};
use tokio::net::TcpListener;
use tokio_util::task::TaskTracker;

use config::Config;
use store::{Layout, NewStudent, Store};

type Failure = Box<dyn std::error::Error + Send + Sync>;

#[derive(Parser)]
#[command(name = "snflwr-student-page", version, about)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Show the page to students, until stopped.
    Serve,
    /// Add a student. The password is read from the standard input.
    AddStudent {
        /// What the student types to sign in.
        #[arg(long)]
        name: String,
        /// The id under which snflwr-api knows them (child_profiles.owui_user_id).
        #[arg(long)]
        snflwr_user: String,
        /// How the page looks.
        #[arg(long, value_enum)]
        layout: Layout,
    },
    /// Give a student a new password, read from the standard input, and sign them out.
    SetPassword {
        #[arg(long)]
        name: String,
    },
    /// Delete a student with all their chats.
    RemoveStudent {
        #[arg(long)]
        name: String,
    },
}

/// Threads for passwords and the database. Checking a password takes 19 MB, and each thread
/// keeps that memory for the next one, so their number decides how much the program needs.
const THREADS_THAT_BLOCK: usize = web::PASSWORDS_AT_ONCE + 2;

fn main() -> ExitCode {
    tracing_subscriber::fmt().with_target(false).init();
    let command = Cli::parse().command;
    let done = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .max_blocking_threads(THREADS_THAT_BLOCK)
        .build()
        .map_err(Failure::from)
        .and_then(|runtime| runtime.block_on(run(command)));
    match done {
        Ok(()) => ExitCode::SUCCESS,
        Err(problem) => {
            eprintln!("snflwr-student-page: {problem}");
            ExitCode::FAILURE
        }
    }
}

async fn run(command: Command) -> Result<(), Failure> {
    let store = Store::open(&config::data_file()?, &config::key()?)?;
    match command {
        Command::Serve => serve(Config::from_environment()?, store).await,
        Command::AddStudent {
            name,
            snflwr_user,
            layout,
        } => {
            let password_hash = passwords::hash(&password_from_input()?)?;
            store
                .add_student(NewStudent {
                    name,
                    snflwr_user,
                    layout,
                    password_hash,
                })
                .await?;
            Ok(())
        }
        Command::SetPassword { name } => {
            let hash = passwords::hash(&password_from_input()?)?;
            found(store.set_password(name, hash).await?)
        }
        Command::RemoveStudent { name } => found(store.remove_student(name).await?),
    }
}

fn found(student_was_there: bool) -> Result<(), Failure> {
    if student_was_there {
        Ok(())
    } else {
        Err("there is no student with this name".into())
    }
}

fn password_from_input() -> Result<String, Failure> {
    let mut typed = String::new();
    std::io::stdin().read_to_string(&mut typed)?;
    let password = typed.trim_end_matches(['\r', '\n']);
    if password.chars().count() < passwords::SHORTEST {
        return Err(format!(
            "the password needs {} characters or more",
            passwords::SHORTEST
        )
        .into());
    }
    Ok(password.to_owned())
}

async fn serve(config: Config, store: Store) -> Result<(), Failure> {
    let listener = TcpListener::bind(config.listen).await?;
    tracing::info!("listening on http://{}", listener.local_addr()?);
    let turns = TaskTracker::new();
    let app = web::app(&config, store, turns.clone())?;
    axum::serve(listener, app)
        .with_graceful_shutdown(asked_to_stop())
        .await?;
    // A message that was sent is still checked, answered and saved.
    turns.close();
    turns.wait().await;
    Ok(())
}

/// Ctrl+C, and what Docker and systemd send to stop a program.
async fn asked_to_stop() {
    let interrupted = async {
        if let Err(problem) = tokio::signal::ctrl_c().await {
            tracing::error!("can't listen for Ctrl+C: {problem}");
            std::future::pending::<()>().await;
        }
    };
    #[cfg(unix)]
    let terminated = async {
        use tokio::signal::unix::{SignalKind, signal};
        match signal(SignalKind::terminate()) {
            Ok(mut stream) => {
                stream.recv().await;
            }
            Err(problem) => {
                tracing::error!("can't listen for the signal to stop: {problem}");
                std::future::pending::<()>().await;
            }
        }
    };
    #[cfg(not(unix))]
    let terminated = std::future::pending::<()>();
    tokio::select! {
        () = interrupted => {}
        () = terminated => {}
    }
    tracing::info!("stopping after the answers that are being written");
}
